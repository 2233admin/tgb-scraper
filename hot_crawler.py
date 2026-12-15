"""A hot crawler: opencli commands defined in a file, reloaded while it runs.

Every job is one opencli invocation plus a field map that turns its JSON
records into corpus rows. The definitions live in `crawlers.json`; saving that
file reloads them without restarting the process, so a new site, a new keyword
or a changed field map takes effect on the next run. Rows land in a local
Parquet store that keeps one copy per document.

opencli already carries 175 site adapters with their own login and
anti-bot handling, so this file never needs to know how a site works.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from crawler_jobs import CONFIG, DEFAULT_TIMEOUT, Job, load_jobs, write_jobs
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pyarrow as pa
import pyarrow.parquet as pq

import acquisition_cache
from cn_news_status import news_status
from opencli_run import run as opencli_run
from scrape import SCHEMA
from news_temporal import TIME_FIELDS, publication, record_observations

ROOT = Path(__file__).parent
STORE = ROOT / "data" / "hot"
OPENCLI = Path.home() / "AppData/Roaming/npm/opencli.cmd"
# The corpus schema plus the engagement counters the heat index needs.
HOT_SCHEMA = pa.schema(
    list(SCHEMA)
    + [
        ("likes", pa.int64()),
        ("comments", pa.int64()),
        ("shares", pa.int64()),
        ("plays", pa.int64()),
        ("close", pa.float64()),
        ("volume", pa.float64()),
        ("amount", pa.float64()),
        ("hold_num", pa.int64()),
        ("ratio", pa.float64()),
        ("change", pa.string()),
    ]
    + [(name, pa.string()) for name in TIME_FIELDS]
)



def run_opencli(argv: list[str], timeout: int = DEFAULT_TIMEOUT) -> dict:
    """Run one opencli command and return its JSON payload."""
    process = opencli_run([*argv, "-f", "json"], timeout=timeout)
    if process.returncode != 0:
        detail = (process.stderr or process.stdout).decode("utf-8", "replace").strip()
        raise RuntimeError(f"opencli exited {process.returncode}: {detail[:300]}")
    payload = json.loads(process.stdout.decode("utf-8", "replace"))
    if isinstance(payload, dict) and payload.get("ok") is False:
        raise RuntimeError(f"opencli reported failure: {str(payload.get('error'))[:200]}")
    return payload


def extract_records(payload, path: str = "data", *, strict: bool = False) -> list[dict]:
    """Extract records in source order; strict mode distinguishes malformed from empty."""
    if strict and path != "data" and not isinstance(payload, dict):
        raise ValueError("opencli response has no configured record field")
    if isinstance(payload, dict):
        aliases = ("items", "result", "list")
        if strict and (path in payload or path != "data"):
            payload = payload.get(path)
        else:
            keys = [k for k in (path, "data", *aliases) if isinstance(payload.get(k), list)]
            if strict and len(keys) > 1:
                raise ValueError("opencli response has ambiguous record lists")
            payload = payload[keys[0]] if keys else None
    if isinstance(payload, list):
        records = [item for item in payload if isinstance(item, dict)]
        if records or not payload:
            return records
    if strict:
        raise ValueError("opencli response has no usable record list")
    return []


def pick(record: dict, source: str | None) -> str:
    """Read one field from a record, supporting dotted paths."""
    if not source:
        return ""
    value: object = record
    for part in source.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        else:
            return ""
    if value is None:
        return ""
    return str(value).strip()


def pick_count(record: dict, source: str | None) -> int:
    """Read an engagement counter that may be a number or a written count."""
    text = pick(record, source).replace(",", "")
    if not text:
        return 0
    match = re.match(r"([0-9.]+)\s*([万亿]?)", text)
    if not match:
        return 0
    number = float(match.group(1))
    if match.group(2) == "万":
        number *= 10_000
    elif match.group(2) == "亿":
        number *= 100_000_000
    return int(number)


def pick_number(record: dict, source: str | None) -> float:
    """Read a numeric field that may arrive as a number or as text."""
    text = pick(record, source)
    if not text:
        return 0.0
    match = re.search(r"-?[0-9]+(\.[0-9]+)?", text.replace(",", ""))
    return float(match.group(0)) if match else 0.0


def normalize_date(value: str) -> str:
    """A date we can sort and bucket by month, empty when the text is not a date."""
    text = (value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:19], fmt).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue
    return ""


def _origin_key_for(job: Job, record: dict) -> str | None:
    """Qualified journal identity from the raw upstream record.

    Only ``id:<upstream id>`` (read from the record before any keyword UID
    assignment) or ``url:<single article URL>`` qualify. Anything else —
    digest codes, titles, scopes, keyword UIDs — must not become a key.
    """
    raw_id = pick(record, job.fields.get("uid"))
    if raw_id:
        return "id:" + raw_id
    url = pick(record, job.fields.get("url"))
    if url.startswith(("http://", "https://")):
        return "url:" + url
    return None


def _existing_codes(board: str, store: Path = STORE) -> set[str]:
    """Codes already in this board's parquet shard, if any."""
    target = store_path(board, store)
    if not target.exists():
        return set()
    return {row["code"] for row in pq.ParquetFile(target).read().to_pylist()}


def build_rows(records: list[dict], job: Job, scope: str = "") -> list[dict]:
    """Turn opencli records into corpus rows."""
    captured = datetime.now().strftime("%Y-%m-%d %H:%M")
    observed = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    temporal = bool(job.timezone) and job.date == "source"
    rows = []
    for record in records:
        title = pick(record, job.fields.get("title"))
        text = pick(record, job.fields.get("text"))
        url = pick(record, job.fields.get("url"))
        stamp = pick(record, job.fields.get("date"))
        if job.date == "now":
            created = captured
        else:
            created = normalize_date(stamp)
            if not created and job.date_in_url:
                match = re.search(r"/(20\d\d)-(\d\d)-(\d\d)/", url)
                if match:
                    created = "-".join(match.groups())
        if not title and not text:
            continue
        key = pick(record, job.key) or title or text
        digest = hashlib.sha1(f"{job.board}|{scope}|{key}".encode("utf-8")).hexdigest()[:12]
        row = {
                "code": digest,
                "url": url,
                "board": job.board,
                "title": title or text[:80],
                "floor": 1,
                "uid": pick(record, job.fields.get("uid")),
                "author": pick(record, job.fields.get("author")),
                "created_at": created,
                "text": text,
                "n_img": 0,
                "source": job.argv[0] if job.argv else "opencli",
                "likes": pick_count(record, job.fields.get("likes")),
                "comments": pick_count(record, job.fields.get("comments")),
                "shares": pick_count(record, job.fields.get("shares")),
                "plays": pick_count(record, job.fields.get("plays")),
                "close": pick_number(record, job.fields.get("close")),
                "volume": pick_number(record, job.fields.get("volume")),
                "amount": pick_number(record, job.fields.get("amount")),
                "hold_num": pick_count(record, job.fields.get("hold_num")),
                "ratio": pick_number(record, job.fields.get("ratio")),
                "change": pick(record, job.fields.get("change")),
            }
        if temporal:
            for name in TIME_FIELDS:
                row[name] = None
            if stamp:
                row.update(
                    publication(
                        stamp,
                        field=job.fields.get("date", ""),
                        kind=job.id,
                        offset=job.timezone or None,
                    )
                )
            row["_origin_key"] = _origin_key_for(job, record)
            row["_observed_at"] = observed
        rows.append(row)
    return rows


def store_path(board: str, store: Path = STORE) -> Path:
    """Where one board's rows live."""
    return store / board / "rows.parquet"


def observations_db(store: Path = STORE) -> Path:
    """SQLite file holding this store's observation log."""
    return store / "observations.sqlite3"


def observe_rows(job: Job, rows: list[dict], store: Path = STORE) -> None:
    """Record this run's sightings before the parquet overwrite.

    Only the flash jobs that opt in via a configured UTC offset are journaled.
    Only rows with a qualified ``_origin_key`` are sent; the rest keep their
    (null) clocks and are never journaled. ``_legacy_known`` is true solely
    for rows already in this board's shard — the first record of a preexisting
    key is a re-verification, not the historical first discovery.
    ``_observed_at`` was captured per opencli call in ``build_rows``, before
    keyword lists merge. ``_body_at`` stays None: hot rows only hold list
    text, never a proven fetched body. Transients are popped before returning
    so the parquet schema stays clean.
    """
    transients = ("_origin_key", "_observed_at", "_body_at", "_legacy_known")
    if not job.timezone or not rows:
        for row in rows:
            for name in transients:
                row.pop(name, None)
        return
    journaled = [row for row in rows if row.get("_origin_key")]
    if not journaled:
        for row in rows:
            for name in transients:
                row.pop(name, None)
        return
    known = _existing_codes(job.board, store)
    for row in journaled:
        row["_legacy_known"] = row["code"] in known
        row.setdefault("_observed_at",
                       datetime.now(timezone.utc).isoformat(timespec="microseconds"))
        row["_body_at"] = None
    db_path = observations_db(store)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path, timeout=30)
    try:
        with connection:
            record_observations(connection, "hot:" + job.id, journaled)
    finally:
        connection.close()
    for row in rows:
        for name in transients:
            row.pop(name, None)


def save_rows(rows: list[dict], board: str, store: Path = STORE) -> Path:
    """Merge rows into the local store, one copy per document."""
    target = store_path(board, store)
    target.parent.mkdir(parents=True, exist_ok=True)
    merged: dict[str, dict] = {}
    if target.exists():
        for row in pq.ParquetFile(target).read().to_pylist():
            merged[row["code"]] = row
    for row in rows:
        merged[row["code"]] = row
    for row in merged.values():
        for name in TIME_FIELDS:
            row.setdefault(name, None)
    ordered = [merged[key] for key in sorted(merged)]
    temporary = target.with_suffix(".tmp")
    pq.write_table(pa.Table.from_pylist(ordered, schema=HOT_SCHEMA), temporary, compression="snappy")
    temporary.replace(target)
    return target


def load_rows(board: str = "", store: Path = STORE) -> list[dict]:
    """Stored rows, optionally for one board."""
    rows = []
    if store.exists():
        for path in sorted(store.rglob("rows.parquet")):
            rows.extend(pq.ParquetFile(path).read().to_pylist())
    if board:
        rows = [row for row in rows if row["board"] == board]
    return sorted(rows, key=lambda row: row["created_at"])


def last_trading_day() -> str:
    """The most recent day the market traded, from the price cache."""
    from market_data import load_prices

    days = {day for dates, _ in load_prices().values() for day in dates}
    return max(days) if days else datetime.now().strftime("%Y-%m-%d")


def render_argv(job: Job, keyword: str = "") -> list[str]:
    """Fill the placeholders in a job's argument list.

    {keyword} becomes the word being searched, {today} the current day as
    2026-11-29, {today8} as 20261129 and {last_trading_day} the last day the
    market traded.
    """
    today = datetime.now().strftime("%Y-%m-%d")
    compact = today.replace("-", "")
    trading = last_trading_day()
    return [
        part.replace("{keyword}", keyword)
        .replace("{today8}", compact)
        .replace("{today}", today)
        .replace("{last_trading_day}", trading)
        for part in job.argv
    ]


def _run_one(job: Job, store: Path, keyword_workers: int = 1) -> dict:
    try:
        return run_job(job, store, keyword_workers)
    except Exception as exc:  # noqa: BLE001 - one broken job must not stop the rest
        return {"id": job.id, "error": f"{type(exc).__name__}: {exc}"}


def run_all_jobs(jobs: list[Job], workers: int = 1, store: Path = STORE, keyword_workers: int = 1) -> list[dict]:
    """Run every job.

    Boards are unique per job so parallel runs never write the same file.
    Results keep input order in both modes.
    """
    if workers <= 1:
        return [_run_one(job, store, keyword_workers) for job in jobs]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(lambda job: _run_one(job, store, keyword_workers), jobs))


_SEATS = threading.Semaphore(4)  # 守护进程总并发上限：job 池 × 关键词池再大，同时只跑 4 个 opencli 子进程


def _acquire_records(job: Job, store: Path, keyword: str = "") -> list[dict]:
    """Capture the OpenCLI outcome before mapping or merging can discard observations."""
    argv = render_argv(job, keyword)
    db_path = (STORE.parent if store == STORE else store) / "acquisition-cache.sqlite3"
    source = "hot:" + job.id
    try:
        with _SEATS:
            payload = run_opencli(argv, job.timeout)
        records = extract_records(payload, job.records, strict=True)
    except Exception as exc:
        acquisition_cache.capture(db_path, source, None, stage="opencli_records", scope=keyword,
                                  error=type(exc).__name__)
        raise
    extra = {}
    if job.id == 'eastmoney-us-kline':
        from openalice_hot_bars import capture_contract
        extra = capture_contract(argv, keyword, job.records)
    acquisition_cache.capture(db_path, source, records, stage="opencli_records", scope=keyword, **extra)
    return records


def _run_keyword(job: Job, keyword: str, store: Path = STORE) -> tuple:
    try:
        records = _acquire_records(job, store, keyword)
        keyword_rows = build_rows(records, job, scope=keyword)
    except Exception as exc:  # one bad keyword must not discard the others' observations
        return keyword, [], f"{type(exc).__name__}: {exc}"
    if not job.fields.get("uid"):
        for row in keyword_rows:
            row["uid"] = keyword
    return keyword, keyword_rows, ""


def run_job(job: Job, store: Path = STORE, keyword_workers: int = 1) -> dict:
    """Run one job and store its rows.

    A job with a word list runs once per word, with the word substituted into
    the argument list and recorded on every row. One word failing does not stop
    the others. keyword_workers > 1 fans out words; _SEATS caps daemon load.
    """
    if not job.keywords:
        records = _acquire_records(job, store)
        rows = build_rows(records, job)
        observe_rows(job, rows, store)
        save_rows(rows, job.board, store)
        return {
            "id": job.id,
            "records": len(records),
            "rows": len(rows),
            "board": job.board,
            "errors": {},
        }
    per_keyword: dict[str, int] = {}
    errors: dict[str, str] = {}
    rows = []
    if keyword_workers <= 1:
        outcomes = [_run_keyword(job, keyword, store) for keyword in job.keywords]
    else:
        with ThreadPoolExecutor(max_workers=keyword_workers) as ex:
            outcomes = list(ex.map(lambda kw: _run_keyword(job, kw, store), job.keywords))
    for keyword, keyword_rows, error in outcomes:
        if error:
            errors[keyword] = error
            continue
        rows.extend(keyword_rows)
        per_keyword[keyword] = len(keyword_rows)
    observe_rows(job, rows, store)
    save_rows(rows, job.board, store)
    return {
        "id": job.id,
        "keywords": job.keywords,
        "rows": len(rows),
        "board": job.board,
        "rows_per_keyword": per_keyword,
        "errors": errors,
    }


class Registry:
    """The job definitions, reloaded from disk when the file changes."""

    def __init__(self, path: Path = CONFIG):
        self.path = path
        self._jobs: list[Job] = []
        self._mtime = 0.0
        self._lock = threading.Lock()
        self.reload()

    def reload(self) -> bool:
        """Re-read the definitions when the file changed on disk."""
        mtime = self.path.stat().st_mtime if self.path.exists() else 0.0
        if mtime == self._mtime:
            return False
        with self._lock:
            self._jobs = load_jobs(self.path)
            self._mtime = mtime
        return True

    def jobs(self) -> list[Job]:
        self.reload()
        with self._lock:
            return list(self._jobs)

    def get(self, job_id: str) -> Job | None:
        return next((job for job in self.jobs() if job.id == job_id), None)


def make_handler(registry: Registry, store: Path = STORE):
    """Build the HTTP handler bound to a registry and a store."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # keep the console quiet
            return

        def _send(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 - http.server naming
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            if parsed.path == "/api/v1/cn-news/status":
                try:
                    payload = news_status()
                except sqlite3.Error:
                    self._send({"error": "national news status database unavailable"}, status=503)
                    return
                self._send(payload)
                return
            if parsed.path == "/api/v1/jobs":
                self._send(
                    {
                        "jobs": [
                            {
                                "id": job.id,
                                "market": job.market,
                                "argv": job.argv,
                                "board": job.board,
                                "fields": job.fields,
                                "key": job.key,
                                "date": job.date,
                                "timezone": job.timezone,
                            }
                            for job in registry.jobs()
                        ],
                        "config": str(registry.path),
                    }
                )
                return
            if parsed.path == "/api/v1/rows":
                board = (query.get("board") or [""])[0]
                limit = int((query.get("limit") or ["50"])[0])
                rows = load_rows(board, store)[-limit:]
                self._send({"rows": rows, "count": len(rows)})
                return
            if parsed.path == "/api/v1/health":
                self._send({"ok": True, "jobs": len(registry.jobs())})
                return
            self._send({"error": "not found"}, status=404)

        def do_POST(self) -> None:  # noqa: N802 - http.server naming
            parsed = urlparse(self.path)
            if parsed.path == "/api/v1/cn-news/status":
                self._send({"error": "use GET for national news status"}, status=405)
                return
            job_id = parse_qs(parsed.query).get("id", [""])[0]
            job = registry.get(job_id)
            if job is None:
                self._send({"error": f"unknown job: {job_id}"}, status=404)
                return
            try:
                result = run_job(job, store)
            except Exception as exc:  # noqa: BLE001 - report the failure, keep serving
                self._send({"error": f"{type(exc).__name__}: {exc}"}, status=502)
                return
            self._send(result)

    return Handler


def serve(config: Path = CONFIG, store: Path = STORE, port: int = 8787) -> None:
    """Run the local crawler API until interrupted."""
    registry = Registry(config)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(registry, store))
    print(f"hot crawler on http://127.0.0.1:{port} config={config}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    import argparse

    import openalice_feeds
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(CONFIG))
    parser.add_argument("--port", type=int, default=8787)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", default="", help="run one job and exit")
    mode.add_argument("--run-all", action="store_true", help="run every job and exit")
    mode.add_argument("--list", action="store_true")
    mode.add_argument("--oa-feed", choices=sorted(openalice_feeds.BLOBS), help="call the original OpenAlice feed via Stdio JSON v1")
    mode.add_argument("--sec-8k", metavar="CIK", help="capture one recent EDGAR 8-K and its exhibits")
    parser.add_argument("--market", default="", help="只跑/只列某市场：china、global、unscoped")
    parser.add_argument("--workers", type=int, default=1, help="并行跑几个 job，默认 1 保持串行")
    parser.add_argument("--keyword-workers", type=int, default=1, dest="keyword_workers",
                        help="一个 job 内并行跑几个关键词，默认 1 保持串行")
    arguments = parser.parse_args()
    config_path = Path(arguments.config)

    def wanted(job) -> bool:
        return not arguments.market or job.market == arguments.market

    if arguments.sec_8k is not None:
        import httpx
        import sec_filing
        try:
            print(sec_filing.run(arguments.sec_8k) / 'manifest.json')
        except (ValueError, OSError, httpx.HTTPError, KeyError) as exc:
            parser.exit(1, f"SEC capture failed: {exc}\n")
        raise SystemExit(0)
    if arguments.oa_feed:
        try:
            raise SystemExit(openalice_feeds.run(arguments.oa_feed))
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            parser.exit(1, f"{exc}\n")
    if arguments.list:
        print(json.dumps([job.__dict__ for job in load_jobs(config_path) if wanted(job)], ensure_ascii=False, indent=2))
    elif arguments.run:
        job = next((j for j in load_jobs(config_path) if j.id == arguments.run), None)
        if job is None:
            raise SystemExit(f"unknown job: {arguments.run}")
        print(json.dumps(run_job(job, keyword_workers=arguments.keyword_workers), ensure_ascii=False))
    elif arguments.run_all:
        jobs = [job for job in load_jobs(config_path) if wanted(job)]
        results = run_all_jobs(jobs, workers=arguments.workers, keyword_workers=arguments.keyword_workers)
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        serve(config_path, port=arguments.port)

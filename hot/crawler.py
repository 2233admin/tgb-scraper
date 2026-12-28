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
import os
import re
import subprocess
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from math import isfinite
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pyarrow as pa
import pyarrow.parquet as pq

from nmd_runtime.opencli_run import run as opencli_run
from nmd_runtime.scrape import SCHEMA

ROOT = Path(__file__).parent.parent
CONFIG = ROOT / "crawlers.json"
STORE = ROOT / "data" / "hot"
OPENCLI = Path.home() / "AppData/Roaming/npm/opencli.cmd"
DEFAULT_TIMEOUT = 180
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
        ("kind", pa.string()),
        ("source_at", pa.string()),
        # Public-dataset boards (aligned with hot-crawler); OpenCLI jobs leave these null.
        ("total_tokens", pa.int64()),
        ("input_price", pa.float64()),
        ("output_price", pa.float64()),
        ("cached_price", pa.float64()),
        ("context_window", pa.int64()),
        # True when created_at fell back to date_hint or date_in_url.
        ("timestamp_inferred", pa.bool_()),
    ]
)
_SCHEMA_FIELDS: tuple[str, ...] = tuple(HOT_SCHEMA.names)
_TZ_OFFSET = re.compile(r"^[+-](?:[01]\d|2[0-3]):[0-5]\d$")
META_FILENAME = "meta.json"
PROJECTION_SCHEMA_VERSION = "hot-board/1"


@dataclass(frozen=True)
class Job:
    """One opencli command and how its records become corpus rows."""

    id: str
    argv: list[str]
    board: str
    records: str = "data"
    fields: dict = field(default_factory=dict)
    key: str | list[str] = "title"
    date: str = "now"
    timeout: int = DEFAULT_TIMEOUT
    keywords: list[str] = field(default_factory=list)
    date_in_url: bool = False
    kind: str = "snapshot"
    market: str = "unscoped"
    timezone: str = ""

    def __post_init__(self) -> None:
        if self.kind not in {"market", "post", "snapshot"}:
            raise ValueError(f"{self.id}: unknown job kind {self.kind!r}")
        if self.timezone and self.timezone not in {"Z", "UTC"}:
            if not _TZ_OFFSET.fullmatch(self.timezone) or self.timezone == "-00:00":
                raise ValueError(f"{self.id}: invalid timezone {self.timezone!r}")


def load_jobs(path: Path = CONFIG) -> list[Job]:
    """Read the job definitions."""
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    jobs = []
    for item in payload.get("jobs", []):
        raw_key = item.get("key", "title")
        key = list(raw_key) if isinstance(raw_key, list) else raw_key
        jobs.append(
            Job(
                id=item["id"],
                argv=list(item["argv"]),
                board=item["board"],
                records=item.get("records", "data"),
                fields=item.get("fields", {}),
                key=key,
                date=item.get("date", "now"),
                timeout=int(item.get("timeout", DEFAULT_TIMEOUT)),
                keywords=list(item.get("keywords", [])),
                date_in_url=bool(item.get("date_in_url", False)),
                kind=item.get("kind", "snapshot"),
                market=item.get("market", "unscoped"),
                timezone=str(item.get("timezone", "")),
            )
        )
    return jobs


def load_job_layers(*paths: Path) -> list[Job]:
    """Compose ordered job layers (public + private), rejecting duplicate id or board."""
    combined: list[Job] = []
    seen_ids: set[str] = set()
    seen_boards: set[str] = set()
    for path in paths:
        for job in load_jobs(Path(path)):
            if job.id in seen_ids:
                raise ValueError(f"duplicate job id across layers: {job.id}")
            if job.board in seen_boards:
                raise ValueError(f"duplicate board across layers: {job.board}")
            seen_ids.add(job.id)
            seen_boards.add(job.board)
            combined.append(job)
    return combined


def write_jobs(jobs: list[Job], path: Path = CONFIG) -> None:
    """Write the job definitions back."""
    payload = {
        "jobs": [
            {
                "id": job.id,
                "argv": job.argv,
                "board": job.board,
                "records": job.records,
                "fields": job.fields,
                "key": job.key,
                "date": job.date,
                "timeout": job.timeout,
                "keywords": job.keywords,
                "date_in_url": job.date_in_url,
                "kind": job.kind,
                "market": job.market,
                **({"timezone": job.timezone} if job.timezone else {}),
            }
            for job in jobs
        ]
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def run_opencli(argv: list[str], timeout: int = DEFAULT_TIMEOUT) -> dict:
    """Run one opencli command and return its JSON payload."""
    process = opencli_run([*argv, "-f", "json"], timeout=timeout)
    if process.returncode != 0:
        detail = (process.stderr or process.stdout).decode("utf-8", "replace").strip()
        raise RuntimeError(f"opencli exited {process.returncode}: {detail[:300]}")
    payload = json.loads(process.stdout.decode("utf-8"))
    if isinstance(payload, dict) and payload.get("ok") is False:
        raise RuntimeError(f"opencli reported failure: {str(payload.get('error'))[:200]}")
    return payload


def extract_records(payload, path: str = "data") -> list[dict]:
    """Accept a bare list or the job's configured list, never a malformed empty."""
    records = pick_value(payload, path) if isinstance(payload, dict) else payload
    if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
        raise ValueError(f"opencli expected a list of objects at {path!r}")
    return records


def pick_value(record: dict, source: str | None) -> object:
    """Read a field without converting null or zero to text."""
    if not source:
        return None
    value: object = record
    for part in source.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        else:
            return None
    return value


def pick(record: dict, source: str | None) -> str:
    value = pick_value(record, source)
    return "" if value is None else str(value).strip()


NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
GROUPED = re.compile(r"[+-]?[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?")


def parse_number(text: str) -> float | None:
    if GROUPED.fullmatch(text):
        text = text.replace(",", "")
    if not NUMBER.fullmatch(text):
        return None
    number = float(text)
    return number if isfinite(number) else None


def pick_count(record: dict, source: str | None) -> int | None:
    """Read a nonnegative counter, including the adapter's 万 and 亿 forms."""
    text = pick(record, source)
    multiplier = {"万": 10_000, "亿": 100_000_000}.get(text[-1:], 1)
    number = parse_number(text if multiplier == 1 else text[:-1].rstrip())
    if number is None or not 0 <= number * multiplier < 2**63:
        return None
    return int(number * multiplier)


def pick_number(record: dict, source: str | None) -> float | None:
    return parse_number(pick(record, source))


def normalize_date(value: str) -> str:
    """Normalize a complete timestamp, never a valid-looking prefix."""
    text = value.strip().replace("/", "-")
    if not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2}"
        r"(?::[0-9]{2}(?:\.[0-9]+)?)?(?:Z|[+-][0-9]{2}:[0-9]{2})?)?",
        text,
    ):
        return ""
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return ""


def build_rows(records: list[dict], job: Job, scope: str = "") -> list[dict]:
    """Turn opencli records into corpus rows."""
    captured = datetime.now().strftime("%Y-%m-%d %H:%M")
    rows = []
    for record in records:
        title = pick(record, job.fields.get("title"))
        text = pick(record, job.fields.get("text"))
        url = pick(record, job.fields.get("url"))
        stamp = pick(record, job.fields.get("date"))
        source_at = normalize_date(stamp)
        created = captured if job.date == "now" else source_at
        timestamp_inferred = False
        if not created:
            hinted = normalize_date(pick(record, job.fields.get("date_hint")))
            if hinted:
                created = hinted
                timestamp_inferred = True
        close = pick_number(record, job.fields.get("close"))
        raw_volume = pick(record, job.fields.get("volume"))
        volume = parse_number(raw_volume)
        prefix = f"{job.board}|{scope}|"
        legacy = {}
        if job.kind == "market":
            if (not source_at or close is None or close <= 0
                    or (raw_volume and (volume is None or volume < 0))):
                continue
            key = source_at[:10]
            created = source_at
            timestamp_inferred = False
            title = title or key
        else:
            if job.date != "now" and not created and job.date_in_url:
                match = re.search(r"/(20\d\d)-(\d\d)-(\d\d)/", url)
                if match:
                    inferred_date = normalize_date("-".join(match.groups()))[:10]
                    if inferred_date:
                        created = inferred_date
                        timestamp_inferred = True
            if not title and not text:
                continue
            if isinstance(job.key, list):
                parts = [pick(record, path) for path in job.key]
                if not source_at or not parts or not all(parts):
                    continue
                key = json.dumps([source_at[:10], *parts], ensure_ascii=False)
                detail = job.key[1:]
                # Only retire an exact legacy identity; not every old row can be matched.
                if not detail or detail == [job.fields.get("text")]:
                    legacy["_legacy_code"] = hashlib.sha1((prefix + parts[0]).encode("utf-8")).hexdigest()[:12]
                    if detail:
                        legacy["_legacy_text"] = text
            else:
                key = pick(record, job.key) or title or text
        digest = hashlib.sha1((prefix + key).encode("utf-8")).hexdigest()[:12]
        rows.append(
            {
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
                "close": close,
                "volume": volume,
                "amount": pick_number(record, job.fields.get("amount")),
                "hold_num": pick_count(record, job.fields.get("hold_num")),
                "ratio": pick_number(record, job.fields.get("ratio")),
                "change": pick(record, job.fields.get("change")),
                "kind": job.kind,
                "source_at": source_at or None,
                "timestamp_inferred": timestamp_inferred,
                **legacy,
            }
        )
    return rows


def store_path(board: str, store: Path = STORE) -> Path:
    """Where one board's rows live."""
    return store / board / "rows.parquet"


@contextmanager
def board_lock(path: Path):
    """Use a stable sidecar: the Parquet inode changes at publication."""
    with path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        yield  # Closing the descriptor releases the OS lock even on failure.


def _read_parquet_rows(path: Path) -> list[dict]:
    """Read one Parquet file, normalizing legacy 23/28-col schemas onto HOT_SCHEMA."""
    with pq.ParquetFile(path) as reader:
        table = reader.read()
    present = set(table.schema.names)
    missing = [name for name in _SCHEMA_FIELDS if name not in present]
    rows = table.to_pylist()
    if missing:
        defaults = {
            name: (False if name == "timestamp_inferred" else None)
            for name in missing
        }
        rows = [{**defaults, **row} for row in rows]
    return rows


def _merged_row(row: dict, old: dict | None) -> dict:
    """Merge one new row into an existing row under the same code."""
    merged = dict(row)
    if merged.get("source_at"):
        merged["timestamp_inferred"] = False
    if old is None:
        return merged
    if merged.get("kind") == "market" and merged.get("volume") is None:
        volume = old.get("volume")
        if (
            volume is not None
            and isfinite(volume)
            and (volume > 0 or (volume == 0 and old.get("kind") == "market"))
        ):
            merged["volume"] = volume
        return merged
    if merged.get("kind") == "post":
        preserved = {
            field: old.get(field)
            for field in ("source_at", "likes", "comments", "shares", "plays")
            if merged.get(field) is None and old.get(field) is not None
        }
        if "source_at" in preserved and "timestamp_inferred" in old:
            preserved["timestamp_inferred"] = old.get("timestamp_inferred")
        if preserved:
            merged.update(preserved)
        return merged
    return merged


def _file_sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def project_board_meta(
    board_dir: Path,
    *,
    job: Job | None = None,
    rows: list[dict] | None = None,
    updated_at: str | None = None,
) -> dict:
    """Compute a read-only hot-board/1 projection descriptor for one board directory."""
    board_dir = Path(board_dir)
    parquet_path = board_dir / "rows.parquet"
    if rows is None:
        active_rows = _read_parquet_rows(parquet_path) if parquet_path.is_file() else []
    else:
        active_rows = list(rows)
    resolved_updated_at = updated_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    board = job.board if job is not None else board_dir.name
    job_id = job.id if job is not None else None
    market = job.market if job is not None else "unscoped"
    kind = (
        job.kind
        if job is not None
        else (next((r.get("kind") for r in active_rows if r.get("kind")), None) or "")
    )
    tz = job.timezone if job is not None else ""
    latest_created_at = max(
        (str(row["created_at"]) for row in active_rows if row.get("created_at")),
        default="",
    )
    if job is not None and job.date == "now" and latest_created_at:
        latest_captured_at = latest_created_at
    elif updated_at is not None:
        latest_captured_at = updated_at
    elif parquet_path.is_file():
        latest_captured_at = datetime.fromtimestamp(
            parquet_path.stat().st_mtime, tz=timezone.utc
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
    else:
        latest_captured_at = resolved_updated_at if active_rows else ""
    inferred_rows = sum(1 for row in active_rows if row.get("timestamp_inferred") is True)
    return {
        "schema_version": PROJECTION_SCHEMA_VERSION,
        "board": board,
        "job_id": job_id,
        "market": market,
        "kind": kind,
        "timezone": tz,
        "row_count": len(active_rows),
        "inferred_timestamp_rows": inferred_rows,
        "latest_created_at": latest_created_at,
        "latest_captured_at": latest_captured_at,
        "rows_parquet_sha256": _file_sha256(parquet_path),
        "updated_at": resolved_updated_at,
    }


def write_board_meta(
    board_dir: Path,
    *,
    job: Job | None = None,
    rows: list[dict] | None = None,
    updated_at: str | None = None,
) -> Path:
    """Atomically publish read-only meta.json descriptor alongside rows.parquet."""
    board_dir = Path(board_dir)
    meta = project_board_meta(board_dir, job=job, rows=rows, updated_at=updated_at)
    board_dir.mkdir(parents=True, exist_ok=True)
    target = board_dir / META_FILENAME
    temporary = target.with_suffix(".tmp")
    try:
        temporary.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return target


def list_projected_boards(store: Path = STORE) -> list[dict]:
    """Read all projected meta.json descriptors under store strictly read-only."""
    store = Path(store)
    if not store.exists():
        return []
    projected: list[tuple[str, str, dict]] = []
    for path in sorted(store.rglob(META_FILENAME)):
        if not path.is_file():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            projected.append((str(payload.get("board") or ""), str(path), payload))
    projected.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in projected]


def save_rows(rows: list[dict], board: str, store: Path = STORE) -> Path:
    """Merge and publish under one board's interprocess lock."""
    target = store_path(board, store)
    if not rows:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    with board_lock(target.with_suffix(".lock")):
        merged = {}
        if target.exists():
            merged.update((row["code"], row) for row in _read_parquet_rows(target))
        for row in rows:
            if legacy_code := row.get("_legacy_code"):
                old = merged.get(legacy_code)
                if (old and old.get("board") == board and old.get("uid") == row["uid"]
                        and normalize_date(old.get("created_at") or "")[:10] == row["source_at"][:10]
                        and ("_legacy_text" not in row or old.get("text") == row["_legacy_text"])):
                    del merged[legacy_code]
            code = row["code"]
            merged[code] = _merged_row(row, merged.get(code))
        ordered = [merged[key] for key in sorted(merged)]
        temporary = target.with_suffix(".tmp")
        try:
            pq.write_table(pa.Table.from_pylist(ordered, schema=HOT_SCHEMA), temporary, compression="snappy")
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    return target


def load_rows(board: str = "", store: Path = STORE) -> list[dict]:
    """Stored rows, optionally for one board."""
    rows = []
    if store.exists():
        for path in sorted(store.rglob("rows.parquet")):
            rows.extend(_read_parquet_rows(path))
    if board:
        rows = [row for row in rows if row["board"] == board]
    return sorted(rows, key=lambda row: row["created_at"])


def last_trading_day() -> str:
    """The most recent day the market traded, from the price cache."""
    from finance.market_data import load_prices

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
    token = "{last_trading_day}"
    trading = last_trading_day() if any(token in part for part in job.argv) else ""
    return [
        part.replace("{keyword}", keyword)
        .replace("{today8}", compact)
        .replace("{today}", today)
        .replace(token, trading)
        for part in job.argv
    ]


class MissingMarketData(ValueError):
    """The adapter returned a valid empty list where prices were expected."""


def _acquire_records(
    job: Job, store: Path, keyword: str = "", *, on_records=None
) -> list[dict]:
    """Capture the OpenCLI outcome before mapping or merging can discard observations."""
    import nmd_runtime.acquisition_cache as acquisition_cache

    from hot.rows import extract_records as strict_extract

    argv = render_argv(job, keyword)
    db_path = (Path(store).parent if store == STORE else store) / "acquisition-cache.sqlite3"
    source = "hot:" + job.id
    try:
        payload = run_opencli(argv, job.timeout)
        records = strict_extract(payload, job.records, strict=True)
    except Exception as exc:
        if on_records is not None:
            on_records(job, keyword, None, exc)
        acquisition_cache.capture(db_path, source, None, stage="opencli_records", scope=keyword,
                                  error=type(exc).__name__)
        raise
    extra = {}
    if job.id == 'eastmoney-us-kline':
        from openalice.hot_bars import capture_contract
        extra = capture_contract(argv, keyword, job.records)
    if on_records is not None:
        on_records(job, keyword, records, None)
    acquisition_cache.capture(db_path, source, records, stage="opencli_records", scope=keyword, **extra)
    return records


def run_job(job: Job, store: Path = STORE, *, on_records=None) -> dict:
    """Run all keywords independently; persist usable rows before reporting."""
    per_keyword: dict[str, int] = {}
    states: dict[str, str] = {}
    errors: dict[str, str] = {}
    rejected: dict[str, int] = {}
    rows = []
    record_count = 0
    for keyword in job.keywords or [""]:
        try:
            records = _acquire_records(job, store, keyword, on_records=on_records)
            record_count += len(records)
            if not records and job.kind == "market":
                raise MissingMarketData("no market observations")
            keyword_rows = build_rows(records, job, scope=keyword)
            if len(keyword_rows) < len(records):
                rejected[keyword] = len(records) - len(keyword_rows)
            if records and not keyword_rows:
                raise ValueError("no usable records")
        except (ValueError, RuntimeError, subprocess.SubprocessError, OSError) as exc:
            states[keyword] = "failed"
            errors[keyword] = f"{type(exc).__name__}: {exc}"
            continue
        if keyword and not job.fields.get("uid"):
            for row in keyword_rows:
                row["uid"] = keyword
        rows.extend(keyword_rows)
        per_keyword[keyword] = len(keyword_rows)
        states[keyword] = "success" if keyword_rows else "empty"
    target = save_rows(rows, job.board, store)
    if rows:
        write_board_meta(target.parent, job=job)
    if not per_keyword:
        status = "failed"
    elif errors or rejected:
        status = "partial"
    else:
        status = "success" if rows else "empty"
    result = {
        "id": job.id, "board": job.board, "rows": len(rows), "status": status,
        "errors": errors, "rejected": rejected,
    }
    if job.keywords:
        result.update(keywords=job.keywords, rows_per_keyword=per_keyword, status_per_keyword=states)
    else:
        result["records"] = record_count
    return result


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
            if parsed.path == "/api/v1/jobs":
                self._send(
                    {
                        "jobs": [
                            {
                                "id": job.id,
                                "argv": job.argv,
                                "board": job.board,
                                "fields": job.fields,
                                "key": job.key,
                                "date": job.date,
                                "kind": job.kind,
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
            if parsed.path == "/api/v1/projected":
                boards = list_projected_boards(store)
                self._send({"boards": boards, "count": len(boards)})
                return
            if parsed.path == "/api/v1/health":
                self._send({"ok": True, "jobs": len(registry.jobs())})
                return
            self._send({"error": "not found"}, status=404)

        def do_POST(self) -> None:  # noqa: N802 - http.server naming
            parsed = urlparse(self.path)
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
            self._send(result, status=502 if result["status"] == "failed" else 200)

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

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(CONFIG))
    parser.add_argument("--store", type=Path, default=STORE)
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--run", default="", help="run one job and exit")
    parser.add_argument("--run-all", action="store_true", help="run every job and exit")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--projected", action="store_true", help="print read-only board meta.json projections")
    arguments = parser.parse_args()
    config_path = Path(arguments.config)
    if arguments.projected:
        print(json.dumps(list_projected_boards(arguments.store), ensure_ascii=False, indent=2))
    elif arguments.list:
        print(json.dumps([job.__dict__ for job in load_jobs(config_path)], ensure_ascii=False, indent=2))
    elif arguments.run:
        job = next((j for j in load_jobs(config_path) if j.id == arguments.run), None)
        if job is None:
            raise SystemExit(f"unknown job: {arguments.run}")
        result = run_job(job, arguments.store)
        print(json.dumps(result, ensure_ascii=False))
        raise SystemExit(int(result["status"] == "failed"))
    elif arguments.run_all:
        results = []
        for job in load_jobs(config_path):
            try:
                results.append(run_job(job, arguments.store))
            except Exception as exc:  # noqa: BLE001 - one broken job must not stop the rest
                results.append({"id": job.id, "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
        print(json.dumps(results, ensure_ascii=False, indent=2))
        raise SystemExit(int(not results or all(result["status"] == "failed" for result in results)))
    else:
        serve(config_path, arguments.store, port=arguments.port)

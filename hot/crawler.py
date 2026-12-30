"""Thin tgb-scraper host adapter over the public `hot_crawler` package.

All core schema, declarative job loading, record mapping, Parquet row merging,
content-addressed BodyStore, grant checks, and read-only projection tree logic
live in `hot_crawler` (SSoT). This module retains only tgb-scraper-specific host
concerns: local trading calendar lookup, acquisition-cache / OpenAlice receipt
capture, private session grant defaults, and the local HTTP control panel.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import pyarrow.parquet as pq
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).parent.parent
CONFIG = ROOT / "crawlers.json"
STORE = ROOT / "data" / "hot"
OPENCLI = Path.home() / "AppData/Roaming/npm/opencli.cmd"
DEFAULT_TIMEOUT = 180


def _ensure_hot_crawler() -> None:
    try:
        import hot_crawler  # noqa: F401
        return
    except ModuleNotFoundError:
        candidates = []
        if env_src := os.environ.get("HOT_CRAWLER_SRC"):
            candidates.append(Path(env_src))
        candidates.append(ROOT.parent / "hot-crawler" / "src")
        for cand in candidates:
            if (cand / "hot_crawler" / "__init__.py").exists():
                sys.path.insert(0, str(cand))
                return
        raise


_ensure_hot_crawler()

from hot_crawler.body_store import BodyCorruptError, BodyStore, OfflineMissError
from hot_crawler.grants import GrantDeniedError, GrantPolicy, JobNeeds, check_job_grants
from hot_crawler.jobs import (
    Job,
    JobConfigError,
    load_job_layers,
    load_jobs as _hc_load_jobs,
    write_jobs,
)
from hot_crawler.payload import extract_records
from hot_crawler.projection import (
    BY_DATE_DIR,
    BY_DATE_INDEX,
    LATEST_FILENAME,
    META_FILENAME,
    PROJECTION_SCHEMA_VERSION,
    EpochFence,
    OfflineReadView,
    ProjectionCorruptError,
    ProjectionTransition,
    StaleTransitionError,
    list_projected_boards,
    project_board_meta,
    write_board_meta,
)
from hot_crawler.records import (
    GROUPED,
    NUMBER,
    build_rows,
    normalize_date,
    parse_number,
    pick,
    pick_count,
    pick_number,
    pick_value,
)
from hot_crawler.schema import HOT_SCHEMA
from hot_crawler.store import (
    _merged_row,
    _read_parquet_rows,
    board_lock,
    load_rows as _hc_load_rows,
    save_rows as _hc_save_rows,
    store_path as _hc_store_path,
)
from hot_crawler.telemetry import JsonlTelemetrySink, MemoryTelemetrySink, TelemetrySink
from nmd_runtime.opencli_run import run as opencli_run


def load_jobs(path: Path = CONFIG) -> list[Job]:
    """Read the job definitions from `path` (default: tgb-scraper/crawlers.json)."""
    return _hc_load_jobs(path)


def store_path(board: str, store: Path = STORE) -> Path:
    """Where one board's rows live."""
    return _hc_store_path(board, store)


def save_rows(rows: list[dict], board: str, store: Path = STORE) -> Path:
    """Merge and publish under one board's interprocess lock."""
    return _hc_save_rows(rows, board, store)


def load_rows(board: str = "", store: Path = STORE) -> list[dict]:
    """Stored rows, optionally for one board."""
    return _hc_load_rows(board, store)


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

def last_trading_day() -> str:
    """The most recent day the market traded, from the price cache."""
    from finance.market_data import load_prices

    days = {day for dates, _ in load_prices().values() for day in dates}
    return max(days) if days else datetime.now().strftime("%Y-%m-%d")


def render_argv(job: Job, keyword: str = "") -> list[str]:
    """Fill {keyword}, {today}, {today8}, and {last_trading_day} placeholders."""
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
    job: Job,
    store: Path,
    keyword: str = "",
    *,
    on_records=None,
    body_store: BodyStore | None = None,
    body_hashes: list[str] | None = None,
) -> list[dict]:
    """Capture the OpenCLI outcome before mapping or merging can discard observations."""
    import nmd_runtime.acquisition_cache as acquisition_cache
    from hot.rows import extract_records as strict_extract

    argv = render_argv(job, keyword)
    db_path = (Path(store).parent if store == STORE else store) / "acquisition-cache.sqlite3"
    source = "hot:" + job.id
    try:
        payload = run_opencli(argv, job.timeout)
        if body_store is not None:
            digest = body_store.put_json(payload)
            if body_hashes is not None:
                body_hashes.append(digest)
        records = strict_extract(payload, job.records, strict=True)
    except Exception as exc:
        if on_records is not None:
            on_records(job, keyword, None, exc)
        acquisition_cache.capture(
            db_path, source, None, stage="opencli_records", scope=keyword, error=type(exc).__name__
        )
        raise
    extra = {}
    if job.id == "eastmoney-us-kline":
        from openalice.hot_bars import capture_contract

        extra = capture_contract(argv, keyword, job.records)
    if on_records is not None:
        on_records(job, keyword, records, None)
    acquisition_cache.capture(db_path, source, records, stage="opencli_records", scope=keyword, **extra)
    return records


def _emit(telemetry: TelemetrySink | None, event: str, **fields) -> None:
    if telemetry is not None:
        telemetry.emit(event, **fields)


def run_job(
    job: Job,
    store: Path = STORE,
    *,
    on_records=None,
    grant_policy: GrantPolicy | None = None,
    body_store: BodyStore | None = None,
    telemetry: TelemetrySink | None = None,
    cache_only: bool = False,
    epoch_fence: EpochFence | None = None,
) -> dict:
    """Run all keywords independently; persist usable rows and atomic projection tree."""
    t0 = time.perf_counter()
    _emit(telemetry, "run_start", job_id=job.id, board=job.board, cache_only=cache_only)
    if grant_policy is not None:
        try:
            check_job_grants(job, grant_policy)
        except GrantDeniedError as exc:
            _emit(telemetry, "grant_denied", job_id=job.id, reason=exc.reason)
            raise
        _emit(telemetry, "grant_ok", job_id=job.id)
    if cache_only:
        view = OfflineReadView(Path(store), body_store=body_store)
        meta = view.read_board_meta(job.board)
        _emit(telemetry, "cache_hit", job_id=job.id, board=job.board, rows=meta.get("row_count", 0))
        return {
            "id": job.id,
            "board": job.board,
            "rows": int(meta.get("row_count", 0)),
            "status": "cached",
            "errors": {},
            "rejected": {},
            "body_sha256": meta.get("body_sha256"),
        }

    per_keyword: dict[str, int] = {}
    states: dict[str, str] = {}
    errors: dict[str, str] = {}
    rejected: dict[str, int] = {}
    rows: list[dict] = []
    record_count = 0
    body_hashes: list[str] = []
    for keyword in job.keywords or [""]:
        try:
            records = _acquire_records(
                job, store, keyword, on_records=on_records, body_store=body_store, body_hashes=body_hashes
            )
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
            _emit(telemetry, "keyword_error", job_id=job.id, keyword=keyword, error=errors[keyword])
            continue
        if keyword and not job.fields.get("uid"):
            for row in keyword_rows:
                row["uid"] = keyword
        rows.extend(keyword_rows)
        per_keyword[keyword] = len(keyword_rows)
        states[keyword] = "success" if keyword_rows else "empty"

    target = save_rows(rows, job.board, store)
    body_sha = body_hashes[-1] if body_hashes else None
    if rows:
        write_board_meta(
            target.parent,
            job=job,
            body_sha256=body_sha,
            listing_mode=job.needs.listing_mode,
            fence=epoch_fence,
        )
    if not per_keyword:
        status = "failed"
    elif errors or rejected:
        status = "partial"
    else:
        status = "success" if rows else "empty"
    result = {
        "id": job.id,
        "board": job.board,
        "rows": len(rows),
        "status": status,
        "errors": errors,
        "rejected": rejected,
    }
    if body_sha:
        result["body_sha256"] = body_sha
    if job.keywords:
        result.update(keywords=job.keywords, rows_per_keyword=per_keyword, status_per_keyword=states)
    else:
        result["records"] = record_count
    _emit(
        telemetry,
        "run_end",
        job_id=job.id,
        board=job.board,
        status=status,
        rows=len(rows),
        elapsed_ms=round((time.perf_counter() - t0) * 1000, 3),
    )
    return result


def replay_from_body_store(
    job: Job,
    body_sha256: str,
    store: Path = STORE,
    *,
    keyword: str = "",
    body_store: BodyStore | None = None,
    on_records=None,
    telemetry: TelemetrySink | None = None,
    epoch_fence: EpochFence | None = None,
) -> dict:
    """Re-parse and re-project a previously captured raw payload with zero network calls."""
    bs = body_store or BodyStore(Path(store))
    payload = bs.get_json(body_sha256)
    records = extract_records(payload, job.records)
    if on_records is not None:
        on_records(job, keyword, records, None)
    rows = build_rows(records, job, scope=keyword)
    if keyword and not job.fields.get("uid"):
        for row in rows:
            row["uid"] = keyword
    target = save_rows(rows, job.board, store)
    if rows:
        write_board_meta(
            target.parent,
            job=job,
            body_sha256=body_sha256,
            listing_mode=job.needs.listing_mode,
            fence=epoch_fence,
        )
    _emit(telemetry, "replay_end", job_id=job.id, board=job.board, body_sha256=body_sha256, rows=len(rows))
    return {
        "id": job.id,
        "board": job.board,
        "rows": len(rows),
        "records": len(records),
        "body_sha256": body_sha256,
        "status": "success" if rows else "empty",
        "errors": {},
        "rejected": {},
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
    offline_view = OfflineReadView(Path(store))

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            return

        def _send(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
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
            if parsed.path.startswith("/api/v1/projected/"):
                parts = [unquote(p) for p in parsed.path.removeprefix("/api/v1/projected/").split("/") if p]
                if len(parts) == 2 and parts[1] in {"latest", "dates"}:
                    board_name, leaf = parts
                    try:
                        if leaf == "latest":
                            limit = int((query.get("limit") or ["50"])[0])
                            items = offline_view.read_latest_jsonl(board_name, limit=limit)
                            self._send({"board": board_name, "rows": items, "count": len(items)})
                        else:
                            self._send(offline_view.read_by_date(board_name))
                    except OfflineMissError as exc:
                        self._send({"error": str(exc)}, status=404)
                    except ProjectionCorruptError as exc:
                        self._send({"error": str(exc)}, status=500)
                    return
            if parsed.path == "/api/v1/health":
                self._send({"ok": True, "jobs": len(registry.jobs())})
                return
            self._send({"error": "not found"}, status=404)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            job_id = parse_qs(parsed.query).get("id", [""])[0]
            job = registry.get(job_id)
            if job is None:
                self._send({"error": f"unknown job: {job_id}"}, status=404)
                return
            try:
                result = run_job(job, store)
            except Exception as exc:  # noqa: BLE001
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
    parser.add_argument("--cache-only", action="store_true", help="read projections strictly offline without creating files")
    arguments = parser.parse_args()
    config_path = Path(arguments.config)
    if arguments.projected:
        boards = OfflineReadView(arguments.store).list_boards() if arguments.cache_only else list_projected_boards(arguments.store)
        print(json.dumps(boards, ensure_ascii=False, indent=2))
    elif arguments.list:
        print(json.dumps([job.__dict__ for job in load_jobs(config_path)], ensure_ascii=False, indent=2, default=str))
    elif arguments.run:
        job = next((j for j in load_jobs(config_path) if j.id == arguments.run), None)
        if job is None:
            raise SystemExit(f"unknown job: {arguments.run}")
        result = run_job(job, arguments.store, cache_only=arguments.cache_only)
        print(json.dumps(result, ensure_ascii=False))
        raise SystemExit(int(result["status"] == "failed"))
    elif arguments.run_all:
        results = []
        for job in load_jobs(config_path):
            try:
                results.append(run_job(job, arguments.store, cache_only=arguments.cache_only))
            except Exception as exc:  # noqa: BLE001
                results.append({"id": job.id, "status": "failed", "error": f"{type(exc).__name__}: {exc}"})
        print(json.dumps(results, ensure_ascii=False, indent=2))
        raise SystemExit(int(not results or all(result["status"] == "failed" for result in results)))
    else:
        serve(config_path, arguments.store, port=arguments.port)

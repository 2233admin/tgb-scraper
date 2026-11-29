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
import subprocess
import threading
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pyarrow as pa
import pyarrow.parquet as pq

from scrape import SCHEMA

ROOT = Path(__file__).parent
CONFIG = ROOT / "crawlers.json"
STORE = ROOT / "data" / "hot"
OPENCLI = Path.home() / "AppData/Roaming/npm/opencli.cmd"
DEFAULT_TIMEOUT = 180


@dataclass(frozen=True)
class Job:
    """One opencli command and how its records become corpus rows."""

    id: str
    argv: list[str]
    board: str
    records: str = "data"
    fields: dict = field(default_factory=dict)
    key: str = "title"
    date: str = "now"
    timeout: int = DEFAULT_TIMEOUT


def load_jobs(path: Path = CONFIG) -> list[Job]:
    """Read the job definitions."""
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    jobs = []
    for item in payload.get("jobs", []):
        jobs.append(
            Job(
                id=item["id"],
                argv=list(item["argv"]),
                board=item["board"],
                records=item.get("records", "data"),
                fields=item.get("fields", {}),
                key=item.get("key", "title"),
                date=item.get("date", "now"),
                timeout=int(item.get("timeout", DEFAULT_TIMEOUT)),
            )
        )
    return jobs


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
    command = [str(OPENCLI), *argv, "-f", "json"]
    process = subprocess.run(command, capture_output=True, timeout=timeout)
    if process.returncode != 0:
        detail = (process.stderr or process.stdout).decode("utf-8", "replace").strip()
        raise RuntimeError(f"opencli exited {process.returncode}: {detail[:300]}")
    payload = json.loads(process.stdout.decode("utf-8", "replace"))
    if isinstance(payload, dict) and payload.get("ok") is False:
        raise RuntimeError(f"opencli reported failure: {str(payload.get('error'))[:200]}")
    return payload


def extract_records(payload, path: str = "data") -> list[dict]:
    """The record list inside an opencli payload."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    for key in (path, "data", "items", "result", "list"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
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


def normalize_date(value: str) -> str:
    """A date we can sort and bucket by month, empty when the text is not a date."""
    text = (value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:19], fmt).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue
    return ""


def build_rows(records: list[dict], job: Job) -> list[dict]:
    """Turn opencli records into corpus rows."""
    captured = datetime.now().strftime("%Y-%m-%d %H:%M")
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
        if not title and not text:
            continue
        key = pick(record, job.key) or title or text
        digest = hashlib.sha1(f"{job.board}|{key}".encode("utf-8")).hexdigest()[:12]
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
            }
        )
    return rows


def store_path(board: str, store: Path = STORE) -> Path:
    """Where one board's rows live."""
    return store / board / "rows.parquet"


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
    ordered = [merged[key] for key in sorted(merged)]
    temporary = target.with_suffix(".tmp")
    pq.write_table(pa.Table.from_pylist(ordered, schema=SCHEMA), temporary, compression="snappy")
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


def run_job(job: Job, store: Path = STORE) -> dict:
    """Run one job and store its rows."""
    payload = run_opencli(job.argv, job.timeout)
    records = extract_records(payload, job.records)
    rows = build_rows(records, job)
    save_rows(rows, job.board, store)
    return {"id": job.id, "records": len(records), "rows": len(rows), "board": job.board}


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

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(CONFIG))
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--run", default="", help="run one job and exit")
    parser.add_argument("--run-all", action="store_true", help="run every job and exit")
    parser.add_argument("--list", action="store_true")
    arguments = parser.parse_args()
    config_path = Path(arguments.config)
    if arguments.list:
        print(json.dumps([job.__dict__ for job in load_jobs(config_path)], ensure_ascii=False, indent=2))
    elif arguments.run:
        job = next((j for j in load_jobs(config_path) if j.id == arguments.run), None)
        if job is None:
            raise SystemExit(f"unknown job: {arguments.run}")
        print(json.dumps(run_job(job), ensure_ascii=False))
    elif arguments.run_all:
        results = []
        for job in load_jobs(config_path):
            try:
                results.append(run_job(job))
            except Exception as exc:  # noqa: BLE001 - one broken job must not stop the rest
                results.append({"id": job.id, "error": f"{type(exc).__name__}: {exc}"})
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        serve(config_path, port=arguments.port)

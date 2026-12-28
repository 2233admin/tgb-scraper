"""Read-only, scope-aware hot crawler observation catalog (not a coverage proof)."""
from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read_projection(store: Path | None, board: str) -> dict | None:
    if store is None or not board:
        return None
    meta_path = Path(store) / board / "meta.json"
    if not meta_path.is_file():
        return None
    try:
        payload = json.loads(meta_path.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError):
        return None


def inventory(config, database, *, store: Path | None = None):
    jobs = json.loads(Path(config).read_text(encoding="utf-8"))["jobs"]
    result = []
    seen = set()
    for job in jobs:
        if job["id"] in seen:
            raise ValueError("duplicate job id: " + job["id"])
        seen.add(job["id"])
        projection = _read_projection(store, job.get("board", ""))
        for scope in dict.fromkeys(job.get("keywords") or [""]):
            entry = dict(
                source="hot:" + job["id"],
                scope=scope,
                market=job.get("market", "unscoped"),
                kind=job.get("kind", "snapshot"),
                fields=sorted(job.get("fields", {})),
                state="registered_unobserved",
                latest=None,
                last_nonempty=None,
                historical_coverage="unknown",
                access="unknown",
            )
            if store is not None:
                entry["projection"] = projection
            result.append(entry)
    if not Path(database).exists():
        return result
    uri = Path(database).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        for row in result:
            args = (row["source"], row["scope"])
            base = """SELECT id,captured_at,outcome,count,sha256 FROM batches
                      WHERE source=? AND scope=? AND stage='opencli_records'"""
            latest = db.execute(
                base + " ORDER BY captured_at DESC,rowid DESC LIMIT 1", args
            ).fetchone()
            nonempty = db.execute(
                base + " AND outcome='captured' AND count>0 ORDER BY captured_at DESC,rowid DESC LIMIT 1",
                args,
            ).fetchone()
            if latest is not None:
                row["latest"] = dict(latest)
                row["state"] = {
                    "captured": "receipt_present",
                    "empty": "observed_empty",
                    "error": "attempt_failed",
                }.get(latest["outcome"], "unknown")
            if nonempty is not None:
                row["last_nonempty"] = dict(nonempty)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "crawlers.json")
    parser.add_argument("--db", type=Path, default=ROOT / "data/acquisition-cache.sqlite3")
    parser.add_argument("--store", type=Path, default=None, help="optional hot store to attach read-only meta.json projections")
    parser.add_argument("--source")
    parser.add_argument("--scope")
    args = parser.parse_args()
    rows = inventory(args.config, args.db, store=args.store)
    rows = [
        r
        for r in rows
        if (args.source is None or r["source"] == args.source)
        and (args.scope is None or r["scope"] == args.scope)
    ]
    print(
        json.dumps(
            {"generated_at": datetime.now(timezone.utc).isoformat(), "rows": rows},
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

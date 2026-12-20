"""Per-source news freshness from the read-only pipeline evidence store."""

import sqlite3
from contextlib import closing
from datetime import datetime

from hot.series import EPOCH, US

from . import pipeline

BEIJING = pipeline.BEIJING


def _iso(us):
    return (EPOCH + us * US).astimezone(BEIJING).isoformat()


def _blank(source):
    return {"id": source["id"], "kind": source.get("kind"), "status": "no_receipt",
            "today": 0, "latest_published_at": None, "latest_attempt_at": None}


def _latest_batches(db):
    """Newest pipeline_batch outcome per source: {source: (observed_us, outcome, error)}."""
    try:
        rows = db.execute("SELECT source, observed_us, outcome, error FROM pipeline_batch"
                          " ORDER BY observed_us DESC, rowid DESC").fetchall()
    except sqlite3.Error:
        return {}
    latest = {}
    for source, observed_us, outcome, error in rows:
        latest.setdefault(source, (observed_us, outcome, error))
    return latest


def _counts(rows):
    total = {"total": len(rows), "today": 0, "current": 0,
             "no_published_today": 0, "failed": 0, "no_receipt": 0}
    for row in rows:
        total[row["status"]] += 1
        total["today"] += row["today"]
    return total


def report(root, sources, *, now=None):
    """JSON-safe freshness per registry source (read-only, no network).

    status is one of: no_receipt (no pipeline batch yet, including a
    missing database), failed (latest batch outcome is error),
    no_published_today (receipts exist but nothing published on the
    Beijing day), current. Publication times come only from verified
    published_us/published_at, never arrival or model times.
    """
    current = (now or datetime.now(BEIJING)).astimezone(BEIJING)
    day = current.date().isoformat()
    try:
        db = pipeline.reader(root)
    except sqlite3.Error:
        rows = [_blank(s) for s in sources]
        return {"day": day, "sources": rows, "counts": _counts(rows)}
    with closing(db):
        batches = _latest_batches(db)
        rows = []
        for s in sources:
            key = "news:" + s["id"]
            row = _blank(s)
            hit = batches.get(key)
            if hit is None:
                rows.append(row)
                continue
            observed_us, outcome, error = hit
            row["latest_attempt_at"] = _iso(observed_us)
            if outcome == "error":
                row["status"] = "failed"
                row["error"] = error
                rows.append(row)
                continue
            try:
                today = pipeline.published_today(db, source=key, now=now, limit=10000)
            except sqlite3.Error:
                today = []
            row["today"] = len(today)
            if not today:
                row["status"] = "no_published_today"
            else:
                latest = max(today, key=lambda r: r["published_us"])
                row["latest_published_at"] = latest.get("published_at") or _iso(latest["published_us"])
                row["status"] = "current"
            rows.append(row)
    return {"day": day, "sources": rows, "counts": _counts(rows)}

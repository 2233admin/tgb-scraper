import asyncio
import json
from contextlib import closing
from datetime import datetime, timezone

import nmd_runtime.acquisition_cache as acquisition_cache
from nmd_runtime import news_coverage, pipeline

NOW = datetime(2026, 12, 16, 1, tzinfo=timezone.utc)  # 09:00 Beijing
SOURCES = [dict(id="flash", kind="jin10_mcp"), dict(id="stale", kind="json_list"),
           dict(id="broken", kind="json_list"), dict(id="ghost", kind="rss")]


def _capture(root, sid, stamps):
    cache = root / "data/acquisition-cache.sqlite3"
    rows = [dict(id=i, title=f"{sid}-{i}", url=f"https://example.org/{sid}/{i}",
                  published_at=stamp) for i, stamp in enumerate(stamps)]
    acquisition_cache.capture(cache, "news:" + sid, rows, stage="parsed_rows")


def _workspace(tmp_path):
    _capture(tmp_path, "flash", ["2026-12-16T08:00:00+08:00"])
    _capture(tmp_path, "stale", ["2026-12-10T08:00:00+08:00"])
    for sid in ("flash", "stale"):
        assert asyncio.run(pipeline.sync(tmp_path, "news:" + sid))["local"] == 1
    observed = int(datetime(2026, 12, 16, tzinfo=timezone.utc).timestamp() * 1_000_000)
    with closing(pipeline.connect(tmp_path)) as db:
        db.execute("INSERT INTO pipeline_batch VALUES (?,?,?,?,?,?,?,?)",
                   ("broken-batch", "news:broken", observed, "error", "boom",
                    "complete", "local", "x" * 64))
        db.commit()
    return tmp_path


def test_statuses_and_counts(tmp_path):
    report = news_coverage.report(_workspace(tmp_path), SOURCES, now=NOW)
    assert report["day"] == "2026-12-16"
    assert json.dumps(report)  # JSON-safe
    by_id = {row["id"]: row for row in report["sources"]}
    assert [row["id"] for row in report["sources"]] == [s["id"] for s in SOURCES]
    flash = by_id["flash"]
    assert (flash["status"], flash["today"]) == ("current", 1)
    assert flash["latest_published_at"] == "2026-12-16T08:00:00+08:00"
    assert datetime.fromisoformat(flash["latest_attempt_at"]) is not None
    assert flash["kind"] == "jin10_mcp" and "error" not in flash
    stale = by_id["stale"]
    assert stale["status"] == "no_published_today" and stale["today"] == 0
    assert stale["latest_published_at"] is None
    broken = by_id["broken"]
    assert broken["status"] == "failed" and broken["error"] == "boom"
    assert broken["latest_attempt_at"] == "2026-12-16T08:00:00+08:00"
    ghost = by_id["ghost"]
    assert ghost["status"] == "no_receipt" and ghost["latest_attempt_at"] is None
    assert report["counts"] == {"total": 4, "today": 1, "current": 1,
                                "no_published_today": 1, "failed": 1, "no_receipt": 1}


def test_arrival_is_never_reported_as_publication(tmp_path):
    report = news_coverage.report(_workspace(tmp_path), SOURCES, now=NOW)
    stale = next(row for row in report["sources"] if row["id"] == "stale")
    # Receipts were captured today, but the verified publication is old.
    assert stale["latest_attempt_at"] is not None
    assert stale["latest_published_at"] is None
    assert stale["status"] == "no_published_today"


def test_missing_database_is_no_receipt(tmp_path):
    report = news_coverage.report(tmp_path / "empty", SOURCES, now=NOW)
    assert [row["status"] for row in report["sources"]] == ["no_receipt"] * 4
    assert report["counts"]["no_receipt"] == 4 and report["counts"]["today"] == 0

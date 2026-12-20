from dataclasses import replace
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
import sys

import pytest

import nmd_runtime.acquisition_cache as cache
from nmd_runtime.crawler_jobs import load_jobs
from hot.series import batch_info, export_batch, project_batch, read_attempts, read_window


JOBS = {j.id: j for j in load_jobs()}
XHS = JOBS["xiaohongshu-feed"]
START = datetime(2026, 12, 15, 23, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


@pytest.fixture
def writer():
    binary = Path(os.environ.get("TGB_SERIES_WRITER", "rust-data/target/debug/hot-series" +
                                  (".exe" if sys.platform == "win32" else "")))
    if not binary.is_file():
        if "TGB_SERIES_WRITER" in os.environ:
            pytest.fail(f"configured writer not found: {binary}")
        pytest.skip("build feed-core --bin hot-series to exercise the Rust writer")
    return binary.resolve()


def capture(db, job, rows, hour=0, scope=""):
    return cache.capture(db, "hot:" + job.id, rows, stage="opencli_records", scope=scope,
                         captured_at=(START + hour * HOUR).isoformat(),
                         error="TimeoutError" if rows is None else None)


def test_counter_plateau_survives_replay_and_late_arrival(tmp_path, writer):
    db, root = tmp_path / "source.sqlite", tmp_path / "series"
    ids = [capture(db, XHS, [{"id": "42", "title": "笔记", "likes": n}], i)
           for i, n in enumerate((100, 135, 135))]
    assert cache.replay(db, ids[1])["sha256"] == cache.replay(db, ids[2])["sha256"]
    paths = [export_batch(db, XHS, ids[i], root, writer=writer) for i in (2, 0, 1, 2)]
    assert paths[0] == paths[-1] and len(list(root.rglob("*.parquet"))) == 3
    data = read_window(root, XHS.id, START, START + 3 * HOUR, item="42")
    assert data["batch_id"].to_pylist() == ids
    assert data["likes"].to_pylist() == [100, 135, 135]
    assert data["observed_at"].to_pylist() == [START + i * HOUR for i in range(3)]
    assert data["published_at"].null_count == 3
    assert read_window(root, XHS.id, START + HOUR, START + 2 * HOUR)["batch_id"].to_pylist() == ids[1:2]
    altered = replace(XHS, fields={**XHS.fields, "likes": "other"})
    with pytest.raises(ValueError, match="conflict"):
        export_batch(db, altered, ids[2], root, writer=writer)
    assert batch_info(paths[0])["batch_id"] == ids[2]


def test_absent_invalid_zero_and_large_counter_are_distinct(tmp_path):
    db = tmp_path / "source.sqlite"
    raw = [{"id": "p", "likes": n} for n in (0, None, "--", "1.2万", "9007199254740993", "5junk")]
    batch = project_batch(db, XHS, capture(db, XHS, raw))
    assert batch["likes"].to_pylist() == [0, None, None, 12000, 9007199254740993, None]
    assert batch["invalid_fields"].to_pylist() == ["", "", "likes", "", "", "likes"]
    assert batch["ordinal"].to_pylist() == list(range(len(raw)))
    assert batch["hold_num"].null_count == len(raw)


def test_empty_and_failed_receipts_are_not_points(tmp_path, writer):
    db, root = tmp_path / "source.sqlite", tmp_path / "series"
    for i, (rows, status) in enumerate([([], "empty"), (None, "error")]):
        path = export_batch(db, XHS, capture(db, XHS, rows, hour=i), root, writer=writer)
        assert batch_info(path)["outcome"] == status
    assert read_window(root, XHS.id, START, START + 2 * HOUR).num_rows == 0
    attempts = read_attempts(root, XHS.id, START, START + 2 * HOUR)
    assert [(r["outcome"], r["error"]) for r in attempts] == [("empty", None), ("error", "TimeoutError")]


def test_market_day_is_not_publication_and_news_uses_proven_offset(tmp_path, writer):
    db, root = tmp_path / "source.sqlite", tmp_path / "series"
    job = JOBS["eastmoney-us-kline"]
    for symbol in ("IBM", "MSFT"):
        raw = [{"date": "2026-12-10", "close": "123.45", "volume": "2,000"}]
        export_batch(db, job, capture(db, job, raw, scope=symbol), root, writer=writer)
    point, = read_window(root, job.id, START, START + HOUR, scope="IBM").to_pylist()
    assert (point["item"], point["close"], point["volume"]) == ("2026-12-10", 123.45, 2000)
    assert point["published_at"] is None and point["source_time_raw"] == "2026-12-10"
    wire = JOBS["sinafinance-news"]
    raw = [{"id": "a1", "content": "消息", "time": "2026-12-16 06:55:00"}]
    export_batch(db, wire, capture(db, wire, raw), root, writer=writer)
    row, = read_window(root, wire.id, START, START + HOUR).to_pylist()
    assert row["published_at"] == "2026-12-15T22:55:00+00:00"
    assert row["text"] == "消息"


def test_reject_unverifiable_receipts(tmp_path):
    db = tmp_path / "source.sqlite"
    key = capture(db, XHS, [{"id": 1}])
    with pytest.raises(ValueError, match="source"):
        project_batch(db, JOBS["eastmoney-kuaixun"], key)
    with sqlite3.connect(db) as con:
        con.execute("UPDATE batches SET captured_at=?", ("2026-12-16T09:00:00",))
    with pytest.raises(ValueError, match="zone"):
        project_batch(db, XHS, key)
    with sqlite3.connect(db) as con:
        con.execute("UPDATE objects SET payload=?", (b"damaged",))
    with pytest.raises(ValueError, match="corrupt batch"):
        project_batch(db, XHS, key)


def test_actual_crawler_preserves_snapshot_and_three_receipts(tmp_path, writer, monkeypatch):
    import hot.crawler as hot

    likes = iter([100, 135, 135])
    monkeypatch.setattr(hot, "run_opencli", lambda *args: {
        "data": [{"id": "same", "title": "同一篇笔记", "likes": next(likes)}]})
    store, root = tmp_path / "hot", tmp_path / "series"
    before = datetime.now(timezone.utc)
    for _ in range(3):
        hot.run_job(XHS, store)
    after = datetime.now(timezone.utc) + timedelta(microseconds=1)
    latest, = hot.load_rows(XHS.board, store)
    assert latest["likes"] == 135
    db = store / "acquisition-cache.sqlite3"
    snapshots = cache.recent(db, "hot:" + XHS.id)
    for event in snapshots:
        export_batch(db, XHS, event["id"], root, writer=writer)
    data = read_window(root, XHS.id, before, after, item="same")
    assert data["likes"].to_pylist() == [100, 135, 135]
    assert cache.recent(db, "hot:" + XHS.id) == snapshots


def test_writer_refuses_mixed_batch_ids(tmp_path, writer):
    import pyarrow as pa
    import subprocess

    db = tmp_path / "source.sqlite"
    record = project_batch(db, XHS, capture(db, XHS, [{"id": "p", "likes": 1}]))
    mixed = record.set_column(0, "batch_id", pa.array(["different"]))
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, mixed.schema) as stream:
        stream.write_batch(mixed)
    target = tmp_path / "bad.parquet"
    run = subprocess.run([str(writer), str(target)], input=memoryview(sink.getvalue()), capture_output=True)
    assert run.returncode != 0 and b"identity mismatch" in run.stderr
    assert not target.exists()

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

import nmd_runtime.acquisition_cache as cache
from nmd_runtime.crawler_jobs import load_jobs
import hot.series as hot_series
from hot.series import batch_info, project_batch, read_attempts, read_window
from nmd_runtime.series_archive import compact, read_compact


JOBS = {j.id: j for j in load_jobs()}
XHS = JOBS["xiaohongshu-feed"]
START = datetime(2026, 12, 15, 23, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)


def capture(db, job, rows, hour=0, scope=""):
    return cache.capture(db, "hot:" + job.id, rows, stage="opencli_records", scope=scope,
                         captured_at=(START + hour * HOUR).isoformat(),
                         error="TimeoutError" if rows is None else None)


def export_direct(db, job, batch_id, root):
    batch = project_batch(db, job, batch_id)
    info = json.loads(batch.schema.metadata[hot_series.META])
    day = (hot_series.EPOCH + info["observed_us"] * hot_series.US).date().isoformat()
    path = Path(root) / job.id / day / (hashlib.sha256(batch_id.encode()).hexdigest() + ".parquet")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name("tmp.%d.parquet" % os.getpid())
        pq.write_table(pa.Table.from_batches([batch]), tmp)
        os.replace(tmp, path)
    assert batch_info(path)["batch_id"] == batch_id
    return path


def snapshot(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in Path(root).rglob("*.parquet")}


def test_compact_round_trip_with_empty_and_error(tmp_path):
    db, root = tmp_path / "source.sqlite", tmp_path / "series"
    bids = [capture(db, XHS, rows, hour=i)
            for i, rows in enumerate(( [{"id": "42", "title": "note", "likes": "135"}], [], None))]
    for bid in bids:
        export_direct(db, XHS, bid, root)
    before = snapshot(root)
    out = compact(root, XHS.id, START, START + 3 * HOUR)
    manifest = json.loads(out["manifest"].read_bytes())
    assert [r["outcome"] for r in manifest["inputs"]] == ["captured", "empty", "error"]
    assert [r["batch_id"] for r in manifest["inputs"]] == bids
    assert manifest["rows"] == out["rows"] == 1
    assert out["data"].relative_to(root).as_posix().startswith("_compact/")
    assert read_compact(root, XHS.id, START, START + 3 * HOUR).equals(
        read_window(root, XHS.id, START, START + 3 * HOUR))
    after = snapshot(root)
    assert all(after[k] == v for k, v in before.items())
    assert sorted(p for p in after if p not in before) == sorted([
        str(out["data"].relative_to(root))])
    assert len(list((Path(root) / XHS.id).rglob("*.parquet"))) == 3


def test_compact_intervals_are_independent(tmp_path):
    db, root = tmp_path / "source.sqlite", tmp_path / "series"
    bids = [capture(db, XHS, [{"id": "p", "likes": str(100 + i)}], hour=i) for i in range(4)]
    for bid in bids:
        export_direct(db, XHS, bid, root)
    first = compact(root, XHS.id, START, START + 2 * HOUR)
    second = compact(root, XHS.id, START + 2 * HOUR, START + 4 * HOUR)
    assert first["data"] != second["data"]
    head = read_compact(root, XHS.id, START, START + 2 * HOUR)
    tail = read_compact(root, XHS.id, START + 2 * HOUR, START + 4 * HOUR)
    assert head.equals(read_window(root, XHS.id, START, START + 2 * HOUR))
    assert tail.equals(read_window(root, XHS.id, START + 2 * HOUR, START + 4 * HOUR))
    assert head["batch_id"].to_pylist() == bids[:2]
    assert tail["batch_id"].to_pylist() == bids[2:]
    assert head.num_rows + tail.num_rows == read_window(root, XHS.id, START, START + 4 * HOUR).num_rows


def test_late_batch_falls_back_until_recompact(tmp_path):
    db, root = tmp_path / "source.sqlite", tmp_path / "series"
    export_direct(db, XHS, capture(db, XHS, [{"id": "p", "likes": "100"}], hour=0), root)
    compact(root, XHS.id, START, START + 2 * HOUR)
    assert read_compact(root, XHS.id, START, START + 2 * HOUR).num_rows == 1
    late = capture(db, XHS, [{"id": "p", "likes": "135"}], hour=1)
    export_direct(db, XHS, late, root)
    fallen = read_compact(root, XHS.id, START, START + 2 * HOUR)
    assert fallen.equals(read_window(root, XHS.id, START, START + 2 * HOUR))
    assert fallen["likes"].to_pylist() == [100, 135]
    out = compact(root, XHS.id, START, START + 2 * HOUR)
    assert out["rows"] == 2
    assert read_compact(root, XHS.id, START, START + 2 * HOUR).equals(fallen)


def test_compact_is_idempotent(tmp_path):
    db, root = tmp_path / "source.sqlite", tmp_path / "series"
    for i in range(3):
        export_direct(db, XHS, capture(db, XHS, [{"id": "p", "likes": str(i)}], hour=i), root)
    first = compact(root, XHS.id, START, START + 3 * HOUR)
    digest = hashlib.sha256(first["data"].read_bytes()).hexdigest()
    again = snapshot(root)
    second = compact(root, XHS.id, START, START + 3 * HOUR)
    assert second["inputs"] == first["inputs"] and second["rows"] == first["rows"] == 3
    assert hashlib.sha256(second["data"].read_bytes()).hexdigest() == digest
    assert snapshot(root) == again
    assert read_compact(root, XHS.id, START, START + 3 * HOUR).equals(
        read_window(root, XHS.id, START, START + 3 * HOUR))


def test_compact_preserves_every_observation(tmp_path):
    db, root = tmp_path / "source.sqlite", tmp_path / "series"
    export_direct(db, XHS, capture(db, XHS, [{"id": "a", "likes": "100"}, {"id": "b", "likes": "--"}], hour=0), root)
    export_direct(db, XHS, capture(db, XHS, [{"id": "a", "likes": "1.2万"}], hour=1, scope="s1"), root)
    export_direct(db, XHS, capture(db, XHS, [], hour=2), root)
    export_direct(db, XHS, capture(db, XHS, None, hour=3), root)
    out = compact(root, XHS.id, START, START + 4 * HOUR)
    assert out["rows"] == 3
    assert len(out["inputs"]) == len(read_attempts(root, XHS.id, START, START + 4 * HOUR)) == 4
    assert out["data"].read_bytes()
    result = read_compact(root, XHS.id, START, START + 4 * HOUR).to_pylist()
    expected = read_window(root, XHS.id, START, START + 4 * HOUR).to_pylist()
    assert result == expected
    assert [(r["observed_at"], r["batch_id"], r["ordinal"]) for r in result] == sorted(
        (r["observed_at"], r["batch_id"], r["ordinal"]) for r in expected)
    assert [r["likes"] for r in result] == [100, None, 12000]
    assert [r["scope"] for r in result] == ["", "", "s1"]


def test_compact_empty_window_stays_fresh(tmp_path):
    db, root = tmp_path / "source.sqlite", tmp_path / "series"
    export_direct(db, XHS, capture(db, XHS, [{"id": "p", "likes": "1"}], hour=0), root)
    out = compact(root, XHS.id, START + 10 * HOUR, START + 11 * HOUR)
    assert out["inputs"] == [] and out["rows"] == 0
    assert read_compact(root, XHS.id, START + 10 * HOUR, START + 11 * HOUR).num_rows == 0

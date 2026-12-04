from subprocess import CompletedProcess

import pyarrow as pa
import pyarrow.parquet as pq

import backfill_douyin_time as backfill


def _envelope(items):
    return {"ok": True, "data": {"err_no": 0, "err_msg": "success",
            "data": {"VideoInfo": {
                vid: {"ItemInfo": {"BaseInfo": {"CreateTime": ts}}}
                for vid, ts in items.items()}}}}


def test_fills_missing_create_time_only(tmp_path, monkeypatch):
    src = tmp_path / "2026-12-04" / "part-1.parquet"
    src.parent.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist([
        {"keyword": "A股", "rank": 1, "url": "https://www.douyin.com/video/100", "taken_at": "2026-12-04 10:00:00"},
        {"keyword": "A股", "rank": 2, "url": "https://example.com/x", "taken_at": "2026-12-04 10:00:00"},
    ]), src)
    monkeypatch.setattr(backfill, "SRC", tmp_path)

    def run(payload):
        assert payload == {"VideoIds": [100]}
        return CompletedProcess([], 0, stdout=json_dumps(_envelope({"100": 1796361720})), stderr="")

    assert backfill.main(run=run) == 0
    rows = pq.read_table(src).to_pylist()
    assert rows[0]["create_time"] == "2026-12-04 05:22:00"
    assert rows[1]["create_time"] is None


def test_cli_failure_writes_nothing(tmp_path, monkeypatch):
    src = tmp_path / "2026-12-04" / "part-1.parquet"
    src.parent.mkdir(parents=True)
    before = pa.Table.from_pylist([
        {"keyword": "A股", "rank": 1, "url": "https://www.douyin.com/video/100", "taken_at": "2026-12-04 10:00:00"}])
    pq.write_table(before, src)
    monkeypatch.setattr(backfill, "SRC", tmp_path)

    def run(payload):
        return CompletedProcess([], 1, stdout="", stderr="auth expired")

    assert backfill.main(run=run) == 2
    assert pq.read_table(src).equals(before)


def json_dumps(payload):
    import json
    return json.dumps(payload)

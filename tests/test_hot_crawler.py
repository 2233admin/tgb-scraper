import json

import pytest

import hot_crawler as hot
import hot_rows as mapping


def write_config(path, jobs):
    path.write_text(json.dumps({"jobs": jobs}, ensure_ascii=False), encoding="utf-8")


def test_load_jobs_reads_definitions(tmp_path):
    path = tmp_path / "crawlers.json"
    write_config(path, [{"id": "wire", "argv": ["eastmoney", "kuaixun"], "board": "cn-wire",
                         "fields": {"title": "title", "text": "summary"}, "key": "title",
                         "date": "source"}])
    jobs = hot.load_jobs(path)
    assert len(jobs) == 1
    assert jobs[0].argv == ["eastmoney", "kuaixun"]
    assert jobs[0].fields["text"] == "summary"
    assert jobs[0].date == "source"


def test_load_jobs_of_missing_file_is_empty(tmp_path):
    assert hot.load_jobs(tmp_path / "nope.json") == []


def test_extract_records_finds_the_list_in_a_payload():
    payload = {"ok": True, "data": [{"title": "a"}, {"title": "b"}]}
    assert len(mapping.extract_records(payload)) == 2
    assert mapping.extract_records({"ok": True, "data": {"not": "a list"}}) == []
    assert mapping.extract_records([{"title": "a"}]) == [{"title": "a"}]


def test_pick_reads_dotted_paths():
    record = {"a": {"b": "value"}, "c": "plain"}
    assert mapping.pick(record, "a.b") == "value"
    assert mapping.pick(record, "c") == "plain"
    assert mapping.pick(record, "a.missing") == ""
    assert mapping.pick(record, None) == ""


def test_normalize_date_accepts_the_shapes_opencli_returns():
    assert mapping.normalize_date("2026-11-29 19:50:30") == "2026-11-29 19:50"
    assert mapping.normalize_date("2026-11-29") == "2026-11-29 00:00"
    assert mapping.normalize_date("2026/11/29 08:00:00") == "2026-11-29 08:00"
    assert mapping.normalize_date("not a date") == ""


def test_build_rows_maps_fields_and_makes_a_stable_code():
    job = hot.Job(id="wire", argv=["eastmoney", "kuaixun"], board="cn-wire",
                  fields={"title": "title", "text": "summary", "date": "time"}, key="title",
                  date="source")
    records = [{"title": "市场消息", "summary": "正文内容", "time": "2026-11-29 19:50:30"}]
    rows = mapping.build_rows(records, job)
    assert rows[0]["board"] == "cn-wire"
    assert rows[0]["title"] == "市场消息"
    assert rows[0]["text"] == "正文内容"
    assert rows[0]["created_at"] == "2026-11-29 19:50"
    assert rows[0]["code"] == mapping.build_rows(records, job)[0]["code"]
    assert len(rows[0]["code"]) == 12


def test_build_rows_falls_back_to_capture_time_when_the_job_says_now():
    job = hot.Job(id="feed", argv=["xiaohongshu", "feed"], board="cn-feed",
                  fields={"title": "title"}, key="id", date="now")
    rows = mapping.build_rows([{"id": "abc", "title": "笔记"}], job)
    assert rows[0]["created_at"].startswith(time_now())
    assert rows[0]["text"] == ""


def time_now() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y-%m-%d")


def test_build_rows_keeps_a_row_undated_when_the_source_date_is_unreadable():
    job = hot.Job(id="wire", argv=["x"], board="b", fields={"title": "title", "date": "time"},
                  key="title", date="source")
    rows = mapping.build_rows([{"title": "消息", "time": "昨天"}], job)
    assert rows[0]["created_at"] == ""


def test_build_rows_skips_records_without_title_or_text():
    job = hot.Job(id="wire", argv=["x"], board="b", fields={"title": "title"}, key="title")
    assert mapping.build_rows([{"other": 1}], job) == []


def test_save_rows_keeps_one_copy_per_document(tmp_path):
    rows = [
        {"code": "a1", "url": "", "board": "b", "title": "t", "floor": 1, "uid": "", "author": "",
         "created_at": "2026-11-27 10:00", "text": "x", "n_img": 0, "source": "s"},
        {"code": "a1", "url": "", "board": "b", "title": "t2", "floor": 1, "uid": "", "author": "",
         "created_at": "2026-11-27 10:05", "text": "y", "n_img": 0, "source": "s"},
    ]
    hot.save_rows(rows, "b", tmp_path)
    stored = hot.load_rows("b", tmp_path)
    assert len(stored) == 1
    assert stored[0]["title"] == "t2"


def test_registry_reloads_when_the_file_changes(tmp_path):
    path = tmp_path / "crawlers.json"
    write_config(path, [{"id": "a", "argv": ["x"], "board": "b"}])
    registry = hot.Registry(path)
    assert [job.id for job in registry.jobs()] == ["a"]
    write_config(path, [{"id": "a", "argv": ["x"], "board": "b"}, {"id": "b", "argv": ["y"], "board": "c"}])
    import os

    stamp = os.path.getmtime(path) + 1
    os.utime(path, (stamp, stamp))
    assert [job.id for job in registry.jobs()] == ["a", "b"]
    assert registry.get("b").board == "c"


def test_render_argv_fills_the_word_and_the_dates(monkeypatch):
    job = hot.Job(id="j", argv=["eastmoney", "longhu", "--date", "{last_trading_day}",
                                 "--limit", "{today8}", "--word", "{keyword}"], board="b")
    monkeypatch.setattr(hot, "last_trading_day", lambda: "2026-12-01")
    rendered = hot.render_argv(job, "白银")
    assert rendered[:3] == ["eastmoney", "longhu", "--date"]
    assert rendered[3] == "2026-12-01"
    assert len(rendered[5]) == 8 and rendered[5].isdigit()
    assert rendered[7] == "白银"


def test_run_opencli_reports_a_failing_command(monkeypatch):
    class Failed:
        returncode = 1
        stdout = b""
        stderr = b"boom"

    monkeypatch.setattr(hot.subprocess, "run", lambda *args, **kwargs: Failed())
    with pytest.raises(RuntimeError, match="opencli exited 1"):
        hot.run_opencli(["eastmoney", "kuaixun"])


def test_pick_count_reads_numbers_and_written_counts():
    assert mapping.pick_count({"likes": "1184"}, "likes") == 1184
    assert mapping.pick_count({"likes": 1184}, "likes") == 1184
    assert mapping.pick_count({"likes": "1.2万"}, "likes") == 12000
    assert mapping.pick_count({}, "likes") == 0


def test_pick_count_strips_thousands_commas():
    assert mapping.pick_count({"likes": "1,234"}, "likes") == 1234
    assert mapping.pick_count({"likes": "1,234,567"}, "likes") == 1234567


def test_run_job_expands_a_word_list_and_records_the_word_on_every_row(monkeypatch, tmp_path):
    seen = []

    def fake_run(argv, timeout=180):
        seen.append(argv)
        return {"ok": True, "data": [{"title": f"笔记 {argv[2]}", "url": f"http://x/{argv[2]}"}]}

    monkeypatch.setattr(hot, "run_opencli", fake_run)
    monkeypatch.setattr(hot, "last_trading_day", lambda: "2026-12-01")
    job = hot.Job(id="s", argv=["douyin", "search", "{keyword}", "--limit", "5"], board="b",
                  fields={"title": "title", "url": "url"}, key="url", keywords=["白银", "黄金"])
    result = hot.run_job(job, tmp_path)
    assert result["rows"] == 2
    assert result["rows_per_keyword"] == {"白银": 1, "黄金": 1}
    assert result["errors"] == {}
    assert seen[0] == ["douyin", "search", "白银", "--limit", "5"]
    stored = hot.load_rows("b", tmp_path)
    assert {row["uid"] for row in stored} == {"白银", "黄金"}
    assert len({row["code"] for row in stored}) == 2


def test_run_job_keeps_going_when_one_word_fails(monkeypatch, tmp_path):
    def fake_run(argv, timeout=180):
        if argv[2] == "白银":
            raise RuntimeError("boom")
        return {"ok": True, "data": [{"title": "ok", "url": "http://x/1"}]}

    monkeypatch.setattr(hot, "run_opencli", fake_run)
    monkeypatch.setattr(hot, "last_trading_day", lambda: "2026-12-01")
    job = hot.Job(id="s", argv=["douyin", "search", "{keyword}"], board="b",
                  fields={"title": "title", "url": "url"}, key="url", keywords=["白银", "黄金"])
    result = hot.run_job(job, tmp_path)
    assert result["rows"] == 1
    assert "白银" in result["errors"]
    assert "boom" in result["errors"]["白银"]


def test_run_job_keyword_workers_match_serial(monkeypatch, tmp_path):
    import time

    def fake_run(argv, timeout=180):
        time.sleep(0.05)
        if argv[2] == "bad":
            raise RuntimeError("boom")
        return {"ok": True, "data": [{"title": f"t-{argv[2]}", "url": f"http://x/{argv[2]}",
                                     "stamp": "2026-12-01 10:00"}]}

    monkeypatch.setattr(hot, "run_opencli", fake_run)
    monkeypatch.setattr(hot, "last_trading_day", lambda: "2026-12-01")

    def make_job():
        return hot.Job(id="s", argv=["douyin", "search", "{keyword}"], board="b",
                       fields={"title": "title", "url": "url", "date": "stamp"}, key="url", date="source",
                       keywords=["a", "bad", "b", "c"])

    serial = hot.run_job(make_job(), tmp_path / "serial", keyword_workers=1)
    parallel = hot.run_job(make_job(), tmp_path / "parallel", keyword_workers=4)
    assert parallel["rows"] == serial["rows"] == 3
    assert parallel["rows_per_keyword"] == serial["rows_per_keyword"]
    assert set(parallel["errors"]) == set(serial["errors"]) == {"bad"}
    serial_rows = hot.load_rows("b", tmp_path / "serial")
    parallel_rows = hot.load_rows("b", tmp_path / "parallel")
    assert [r["uid"] for r in parallel_rows] == [r["uid"] for r in serial_rows]


def test_crawler_jobs_match_classification():
    from pathlib import Path

    root = Path(__file__).parent.parent
    crawlers = json.loads((root / "crawlers.json").read_text(encoding="utf-8"))["jobs"]
    catalog = json.loads((root / "catalog" / "classification.json").read_text(encoding="utf-8"))
    by_id = {job["id"]: job for job in crawlers}
    assert len(by_id) == len(crawlers), "crawlers.json 里有重复 id"
    for job in crawlers:
        assert job.get("market") in {"china", "global", "unscoped"}, job["id"]
    markets = catalog["markets"]
    for market, groups in markets.items():
        for cid in groups.get("hot", []):
            assert cid in by_id, f"{cid} 在 classification {market}.hot 里但 crawlers.json 没有"
            assert by_id[cid]["market"] == market, f"{cid} 的 market 该是 {market}"
    region_hot = {cid for region in catalog["regions"].values() for cid in region.get("hot", [])}
    for job in crawlers:
        assert job["id"] in region_hot, f"{job['id']} 没进 classification regions hot"


def test_run_all_jobs_matches_serial_with_workers(monkeypatch):
    def fake_run(job, store=None, keyword_workers=1):
        if job.id == "bad":
            raise RuntimeError("bad")
        return {"id": job.id, "board": job.board, "rows": 1}

    monkeypatch.setattr(hot, "run_job", fake_run)
    jobs = [hot.Job(id=i, argv=["x"], board=f"b-{i}") for i in ["a", "b", "bad", "c"]]
    serial = hot.run_all_jobs(jobs, workers=1)
    parallel = hot.run_all_jobs(jobs, workers=4)
    assert [r["id"] for r in serial] == ["a", "b", "bad", "c"]
    assert [r["id"] for r in parallel] == ["a", "b", "bad", "c"]
    assert serial[2]["error"].endswith("bad")
    assert parallel[2]["error"].endswith("bad")

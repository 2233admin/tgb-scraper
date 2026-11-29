import json

import pytest

import hot_crawler as hot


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
    assert len(hot.extract_records(payload)) == 2
    assert hot.extract_records({"ok": True, "data": {"not": "a list"}}) == []
    assert hot.extract_records([{"title": "a"}]) == [{"title": "a"}]


def test_pick_reads_dotted_paths():
    record = {"a": {"b": "value"}, "c": "plain"}
    assert hot.pick(record, "a.b") == "value"
    assert hot.pick(record, "c") == "plain"
    assert hot.pick(record, "a.missing") == ""
    assert hot.pick(record, None) == ""


def test_normalize_date_accepts_the_shapes_opencli_returns():
    assert hot.normalize_date("2026-11-29 19:50:30") == "2026-11-29 19:50"
    assert hot.normalize_date("2026-11-29") == "2026-11-29 00:00"
    assert hot.normalize_date("2026/11/29 08:00:00") == "2026-11-29 08:00"
    assert hot.normalize_date("not a date") == ""


def test_build_rows_maps_fields_and_makes_a_stable_code():
    job = hot.Job(id="wire", argv=["eastmoney", "kuaixun"], board="cn-wire",
                  fields={"title": "title", "text": "summary", "date": "time"}, key="title",
                  date="source")
    records = [{"title": "市场消息", "summary": "正文内容", "time": "2026-11-29 19:50:30"}]
    rows = hot.build_rows(records, job)
    assert rows[0]["board"] == "cn-wire"
    assert rows[0]["title"] == "市场消息"
    assert rows[0]["text"] == "正文内容"
    assert rows[0]["created_at"] == "2026-11-29 19:50"
    assert rows[0]["code"] == hot.build_rows(records, job)[0]["code"]
    assert len(rows[0]["code"]) == 12


def test_build_rows_falls_back_to_capture_time_when_the_job_says_now():
    job = hot.Job(id="feed", argv=["xiaohongshu", "feed"], board="cn-feed",
                  fields={"title": "title"}, key="id", date="now")
    rows = hot.build_rows([{"id": "abc", "title": "笔记"}], job)
    assert rows[0]["created_at"].startswith(time_now())
    assert rows[0]["text"] == ""


def time_now() -> str:
    from datetime import datetime

    return datetime.now().strftime("%Y-%m-%d")


def test_build_rows_keeps_a_row_undated_when_the_source_date_is_unreadable():
    job = hot.Job(id="wire", argv=["x"], board="b", fields={"title": "title", "date": "time"},
                  key="title", date="source")
    rows = hot.build_rows([{"title": "消息", "time": "昨天"}], job)
    assert rows[0]["created_at"] == ""


def test_build_rows_skips_records_without_title_or_text():
    job = hot.Job(id="wire", argv=["x"], board="b", fields={"title": "title"}, key="title")
    assert hot.build_rows([{"other": 1}], job) == []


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


def test_run_opencli_reports_a_failing_command(monkeypatch):
    class Failed:
        returncode = 1
        stdout = b""
        stderr = b"boom"

    monkeypatch.setattr(hot.subprocess, "run", lambda *args, **kwargs: Failed())
    with pytest.raises(RuntimeError, match="opencli exited 1"):
        hot.run_opencli(["eastmoney", "kuaixun"])

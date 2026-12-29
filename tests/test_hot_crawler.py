import json
import multiprocessing
import subprocess
import sys
import threading
from dataclasses import replace
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from runpy import run_path

import pytest

import nmd_runtime.opencli_run as opencli_run

import hot.crawler as hot
import hot.rows as mapping


def write_config(path, jobs):
    path.write_text(json.dumps({"jobs": jobs}, ensure_ascii=False, default=lambda o: o.to_dict() if hasattr(o, "to_dict") else o), encoding="utf-8")


def market_job(*keywords):
    return replace(next(job for job in hot.load_jobs() if job.id == "eastmoney-us-kline"),
                   keywords=list(keywords))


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


def test_render_argv_only_reads_calendar_for_trading_day_tokens(monkeypatch):
    calls = []

    def trading_day():
        calls.append(True)
        return "2026-11-27"

    monkeypatch.setattr(hot, "last_trading_day", trading_day)
    job = hot.Job(id="j", argv=["eastmoney", "longhu", "--date", "{last_trading_day}",
                                 "--limit", "{today8}", "--word", "{keyword}"], board="b")
    assert hot.render_argv(job, "白银")[3] == "2026-11-27"
    assert hot.render_argv(replace(job, argv=["search", "{keyword}"]), "白银") == ["search", "白银"]
    assert calls == [True]


def test_market_corrections_cannot_replace_bars_with_invalid_fields(monkeypatch, tmp_path):
    job = market_job("AAPL")
    bar = {"date": "2026-11-27", "close": 200.5, "volume": 1000}

    monkeypatch.setattr(hot, "last_trading_day", lambda: pytest.fail("unexpected calendar read"))
    def replay(*records, job=job):
        monkeypatch.setattr(hot, "run_opencli", lambda *_: {"ok": True, "data": list(records)})
        return hot.run_job(job, tmp_path)

    replay(bar)
    original = hot.load_rows(job.board, tmp_path)[0]
    for invalid in (
        {"close": None}, {"close": "price 7"}, {"close": "3,4"}, {"close": float("inf")},
        {"close": float("nan")}, {"close": 0}, {"volume": "about 10"},
        {"volume": float("-inf")}, {"volume": -1}, {"date": "2026-11-31"},
        {"date": "2026-11-27 00:00:00 trailing"},
    ):
        assert replay({**bar, **invalid})["status"] == "failed"
    assert replay(bar, job=replace(job, fields={"title": "date", "date": "date"}))["status"] == "failed"
    assert hot.load_rows(job.board, tmp_path) == [original]
    assert replay(dict(bar, close="2.01e2", volume=0),
                  {"date": "2026-11-26", "close": 199})["rows"] == 2
    older, corrected = hot.load_rows(job.board, tmp_path)
    assert (older["created_at"][:10], older["volume"]) == ("2026-11-26", None)
    assert (corrected["code"], corrected["close"], corrected["volume"]) == (original["code"], 201, 0)


@pytest.mark.parametrize(
    "job_id,responses,status,http,states,stored",
    [
        ("xhs-asset-search", [b'{"ok":true,"data":[]}'],
         "empty", 200, ["empty"], set()),
        ("eastmoney-us-kline", [b'{"ok":true,"data":[]}'],
         "failed", 502, ["failed"], set()),
        ("xhs-asset-search", [b'{"ok":true,"data":{"records":[]}}'],
         "failed", 502, ["failed"], set()),
        ("xhs-asset-search", [b'{"ok":true,"data":[null]}'],
         "failed", 502, ["failed"], set()),
        ("xhs-asset-search", [b'{bad', b'{"ok":false,"error":"denied"}'],
         "failed", 502, ["failed", "failed"], set()),
        ("eastmoney-us-kline",
         [b'[{"date":"2026-11-27","close":10}]', b'{bad', b'[{"date":"2026-11-27","close":20}]'],
         "partial", 200, ["success", "failed", "success"], {"AAPL", "MSFT"}),
    ],
)


def test_entrypoints_distinguish_empty_failure_and_partial(
    job_id, responses, status, http, states, stored, monkeypatch, tmp_path, capsys,
):
    job = next(job for job in hot.load_jobs() if job.id == job_id)
    words = job.keywords[:len(responses)]
    config = tmp_path / "config.json"
    write_config(config, [replace(job, keywords=words).__dict__])
    cli_store = tmp_path / "cli"

    def transport():
        fixtures = iter(responses)
        return lambda *_args, **_kw: subprocess.CompletedProcess([], 0, next(fixtures), b"")

    monkeypatch.setattr(opencli_run, "run", transport())
    monkeypatch.setattr(sys, "argv", ["hot_crawler.py", "--config", str(config),
                                     "--store", str(cli_store), "--run", job_id])
    with pytest.raises(SystemExit) as exc:
        run_path(hot.__file__, run_name="__main__")
    cli = json.loads(capsys.readouterr().out)
    assert exc.value.code == int(status == "failed")

    monkeypatch.setattr(hot, "opencli_run", transport())
    http_store = tmp_path / "http"
    with ThreadingHTTPServer(("127.0.0.1", 0), hot.make_handler(hot.Registry(config), http_store)) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        conn = HTTPConnection(*server.server_address, timeout=5)
        try:
            conn.request("POST", f"/api/v1/run?id={job_id}")
            response = conn.getresponse()
            assert response.status == http
            assert json.loads(response.read()) == cli
        finally:
            conn.close()
            server.shutdown()
            worker.join()
    assert cli["status"] == status
    assert [cli["status_per_keyword"][word] for word in words] == states
    assert set(cli["errors"]) == {word for word, state in zip(words, states) if state == "failed"}
    for store in (cli_store, http_store):
        assert {row["uid"] for row in hot.load_rows(job.board, store)} == stored
    if job_id == "eastmoney-us-kline" and status == "failed":
        assert "MissingMarketData" in cli["errors"][words[0]]


def _write_in_process(store, code, ready, entered, release=None):
    actual_write = hot.pq.write_table

    def tracked_write(*args, **kwargs):
        entered.set()
        if release is not None and not release.wait(20):
            raise TimeoutError("test never released writer")
        actual_write(*args, **kwargs)

    hot.pq.write_table = tracked_write
    ready.set()
    hot.save_rows([{"code": code, "board": "b", "created_at": "2026-11-27"}], "b", store)


def test_same_board_writers_serialize_but_other_boards_do_not(tmp_path):
    ctx = multiprocessing.get_context("spawn")
    ready, first_writing, second_ready, second_writing, release = (ctx.Event() for _ in range(5))
    hot.save_rows([{"code": "base", "board": "b", "created_at": "2026-11-25"}], "b", tmp_path)
    a = ctx.Process(target=_write_in_process, args=(tmp_path, "a", ready, first_writing, release))
    b = ctx.Process(target=_write_in_process, args=(tmp_path, "b", second_ready, second_writing))
    a.start()
    try:
        assert first_writing.wait(15)
        b.start()
        assert second_ready.wait(15)
        assert not second_writing.wait(2), "second writer entered before the first published"
        hot.save_rows([{"code": "other", "board": "other", "created_at": "2026-11-27"}], "other", tmp_path)
    finally:
        release.set()
        for process in (a, b):
            if process.pid is not None:
                process.join(15)
                if process.is_alive():
                    process.terminate()
                    process.join()
    assert a.exitcode == b.exitcode == 0
    assert {row["code"] for row in hot.load_rows("b", tmp_path)} == {"base", "a", "b"}
    assert [row["code"] for row in hot.load_rows("other", tmp_path)] == ["other"]


def test_publication_failure_leaves_old_parquet(monkeypatch, tmp_path):
    target = hot.save_rows([{"code": "old", "board": "b", "created_at": "2026-11-27"}], "b", tmp_path)
    old = target.read_bytes()

    def refused(*_):
        raise PermissionError("publication refused")

    monkeypatch.setattr(type(target), "replace", refused)
    with pytest.raises(PermissionError):
        hot.save_rows([{"code": "new", "board": "b", "created_at": "2026-11-28"}], "b", tmp_path)
    assert target.read_bytes() == old
    assert not list(target.parent.glob("*.tmp"))


def test_missing_volume_correction_keeps_known_value_but_explicit_zero_replaces_it(monkeypatch, tmp_path):
    job = market_job("AAPL")
    record = {"date": "2026-11-27", "close": 210, "volume": 6000}
    monkeypatch.setattr(hot, "run_opencli", lambda *_: [record.copy()])
    hot.run_job(job, tmp_path)
    del record["volume"]
    record["close"] = 211
    hot.run_job(job, tmp_path)
    assert [(r["close"], r["volume"]) for r in hot.load_rows(job.board, tmp_path)] == [(211, 6000)]
    record["volume"] = 0
    hot.run_job(job, tmp_path)
    del record["volume"]
    record["close"] = 212
    hot.run_job(job, tmp_path)
    assert [(r["close"], r["volume"]) for r in hot.load_rows(job.board, tmp_path)] == [(212, 0)]


def test_legacy_untyped_zero_is_not_inherited_as_known_volume(monkeypatch, tmp_path):
    job = market_job("AAPL")
    hot.save_rows([{
        "code": "937f91c5bd66", "board": job.board, "uid": "AAPL", "created_at": "2026-11-27",
        "close": 210, "volume": 0,
    }], job.board, tmp_path)
    monkeypatch.setattr(hot, "run_opencli", lambda *_: [{"date": "2026-11-27", "close": 211}])
    hot.run_job(job, tmp_path)
    assert [(r["close"], r["volume"]) for r in hot.load_rows(job.board, tmp_path)] == [(211, None)]


def test_shareholder_slots_preserve_periods_and_replace_only_matching_legacy_slot(monkeypatch, tmp_path):
    job = next(job for job in hot.load_jobs() if job.id == "eastmoney-holders")
    job = replace(job, keywords=["601398"])
    hot.save_rows([{
        "code": "a8a6c4111710", "board": job.board, "uid": "601398",
        "created_at": "2026-06-30 00:00", "title": "原六月", "text": "原六月",
    }], job.board, tmp_path)
    record = {"rank": 1, "name": "九月", "reportDate": "2026-09-30", "holdNum": 50}
    monkeypatch.setattr(hot, "run_opencli", lambda *_: [record.copy()])
    hot.run_job(job, tmp_path)
    both = [("2026-06-30", "原六月"), ("2026-09-30", "九月")]
    assert [(r["created_at"][:10], r["title"]) for r in hot.load_rows(job.board, tmp_path)] == both
    record.update(reportDate="2026-09-31", name="不能落盘")
    assert hot.run_job(job, tmp_path)["status"] == "failed"
    record.update(reportDate="2026/06/30", name="更正六月")
    hot.run_job(job, tmp_path)
    hot.run_job(job, tmp_path)
    assert [(r["created_at"][:10], r["title"]) for r in hot.load_rows(job.board, tmp_path)] == [
        ("2026-06-30", "更正六月"), ("2026-09-30", "九月"),
    ]


def test_longhu_uses_window_and_keeps_distinct_dates_and_reasons(monkeypatch, tmp_path):
    job = next(job for job in hot.load_jobs() if job.id == "eastmoney-longhu")
    hot.save_rows([{
        "code": "1fba9c87dbe8", "board": job.board, "uid": "",
        "created_at": "2026-12-01 00:00", "title": "原快照", "text": "原因甲",
    }], job.board, tmp_path)
    calendar_calls = []
    argv = []
    monkeypatch.setattr(hot, "last_trading_day", lambda: calendar_calls.append(1) or "2026-11-27")
    record = {"code": "600519", "name": "公司"}

    def transport(cmd, timeout):
        argv.append(cmd)
        body = [
            dict(record, tradeDate="2026-12-01", reason="原因甲"),
            dict(record, tradeDate="2026-12-01", reason="原因乙"),
            dict(record, tradeDate="2026-11-30", reason="原因甲"),
            dict(record, tradeDate="", reason="无法核实日期"),
        ]
        return subprocess.CompletedProcess(cmd, 0, json.dumps(body).encode(), b"")

    monkeypatch.setattr(hot, "opencli_run", transport)
    result = hot.run_job(job, tmp_path)
    stored = hot.load_rows(job.board, tmp_path)
    assert {(r["created_at"][:10], r["text"]) for r in stored} == {
        ("2026-12-01", "原因甲"), ("2026-12-01", "原因乙"), ("2026-11-30", "原因甲"),
    }
    assert len(stored) == 3
    assert result["status"] == "partial"
    assert len(argv) == 1 and "--date" not in argv[0] and calendar_calls == []

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest

import jin10.mcp as j


def page(cursor=None):
    return {
        "status": 200,
        "message": "success",
        "data": {
            "items": [
                {
                    "content": "证据",
                    "time": "2026-12-08 12:10:00",
                    "url": "https://flash.jin10.com/detail/123",
                }
            ],
            "has_more": cursor is not None,
            "next_cursor": cursor or "",
        },
    }


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(j, "_credential", lambda: "fixture")
    return tmp_path / "state.sqlite3"


def test_quota_cache_reopen_and_cursor(state, monkeypatch):
    calls = []

    def invoke(token, name, args, reserve):
        reserve()
        calls.append((name, args))
        return page(None if args else "next")

    monkeypatch.setattr(j, "_invoke", invoke)
    first = j.query("list_flash", {}, db_path=state)
    assert first["origin"] == "remote"
    assert j.query("list_flash", {}, db_path=state) == dict(first, origin="cache")
    assert [
        r["receipt"] for r in j.pages("list_flash", {}, db_path=state, max_pages=3)
    ] == [first["receipt"], first["receipt"] + 1]
    assert calls == [("list_flash", {}), ("list_flash", {"cursor": "next"})]
    monkeypatch.setattr(
        j, "_credential", lambda: pytest.fail("offline read looked for secret")
    )
    assert (
        j.query("list_flash", {}, db_path=state, offline=True)["observed_at"]
        == first["observed_at"]
    )
    with pytest.raises(LookupError):
        j.query("get_news", {"id": "absent"}, db_path=state, offline=True)
    with pytest.raises(ValueError):
        j.query("list_flash", {"offset": 10}, db_path=state)


def test_last_slot_race_and_no_refund(state, monkeypatch):
    monkeypatch.setenv("JIN10_MCP_DAILY_LIMIT", "1")

    def invoke(token, name, args, reserve):
        reserve()
        raise TimeoutError("sent")

    monkeypatch.setattr(j, "_invoke", invoke)

    def run(i):
        try:
            j.query("get_news", {"id": str(i)}, db_path=state)
        except (TimeoutError, j.LocalLimit) as e:
            return type(e)

    with ThreadPoolExecutor(2) as pool:
        assert set(pool.map(run, [1, 2])) == {TimeoutError, j.LocalLimit}
    assert j.usage(state)["tools"]["get_news"]["reserved"] == 1


def test_server_limit_isolated_and_resets_at_beijing_midnight(state, monkeypatch):
    from jin10.wire import DailyLimit

    clock = [datetime(2026, 12, 8, 15, 59, 58, tzinfo=timezone.utc)]
    monkeypatch.setattr(j, "_now", lambda: clock[0])
    sent = []

    def invoke(token, name, args, reserve):
        reserve()
        sent.append(name)
        if len(sent) == 1:
            raise DailyLimit("quota")
        return (
            page()
            if name == "list_flash"
            else {"status": 200, "message": "", "data": []}
        )

    monkeypatch.setattr(j, "_invoke", invoke)
    with pytest.raises(DailyLimit):
        j.query("list_flash", {}, db_path=state)
    with pytest.raises(j.LocalLimit):
        j.query("list_flash", {}, db_path=state)
    j.query("list_calendar", {}, db_path=state)
    clock[0] = datetime(2026, 12, 8, 16, 0, 0, tzinfo=timezone.utc)
    assert j.query("list_flash", {}, db_path=state)["origin"] == "remote"
    assert sent == ["list_flash", "list_calendar", "list_flash"]


def test_corruption_and_stale_never_claim_fresh(state, monkeypatch):
    clock = [datetime(2026, 12, 8, 3, tzinfo=timezone.utc)]
    monkeypatch.setattr(j, "_now", lambda: clock[0])
    monkeypatch.setattr(j, "_invoke", lambda t, n, a, r: (r(), page())[1])
    j.query("list_flash", {}, db_path=state)
    clock[0] = datetime(2026, 12, 8, 4, tzinfo=timezone.utc)
    assert j.query("list_flash", {}, db_path=state, offline=True)["stale"]
    with sqlite3.connect(state) as db:
        db.execute("UPDATE receipts SET payload='{}'")
    with pytest.raises(ValueError, match="digest"):
        j.query("list_flash", {}, db_path=state, offline=True)


def test_bad_continuation_never_refetches_loop(state, monkeypatch):
    monkeypatch.setattr(j, "_invoke", lambda t, n, a, r: (r(), page("same"))[1])
    it = j.pages("list_flash", {}, db_path=state, max_pages=4)
    assert next(it)["receipt"] != next(it)["receipt"]
    with pytest.raises(ValueError, match="cursor"):
        next(it)
    assert j.usage(state)["tools"]["list_flash"]["reserved"] == 2


def _process_call(dbpath, start, q):
    from unittest.mock import patch

    def paid(token, name, args, reserve):
        reserve()
        return page()

    with (
        patch.object(j, "_credential", return_value="fixture"),
        patch.object(j, "_invoke", side_effect=paid),
    ):
        start.wait(15)
        try:
            q.put(
                j.query(
                    "list_flash",
                    {"cursor": str(__import__("os").getpid())},
                    db_path=dbpath,
                )["origin"]
            )
        except j.LocalLimit:
            q.put("blocked")


def test_two_processes_cannot_send_the_same_last_slot(state):
    import multiprocessing as mp

    with sqlite3.connect(state) as db:
        j._setup(db)
        db.execute(
            "INSERT INTO quota(day,tool,reserved) VALUES(?,?,1499)",
            (j._day(), "list_flash"),
        )
    ctx = mp.get_context("spawn")
    start, result = ctx.Event(), ctx.Queue()
    workers = [
        ctx.Process(target=_process_call, args=(state, start, result)) for _ in range(2)
    ]
    for worker in workers:
        worker.start()
    start.set()
    for worker in workers:
        worker.join(30)
        assert worker.exitcode == 0
    assert {result.get(timeout=1) for _ in workers} == {"remote", "blocked"}
    assert j.usage(state)["tools"]["list_flash"]["reserved"] == 1500


def test_summary_cli_does_not_remove_page_continuation(state,monkeypatch,capsys):
    import json
    import sys
    monkeypatch.setattr(j,'_invoke',lambda t,n,a,r:(r(),page('more'))[1])
    real = j.query
    monkeypatch.setattr(j,'query',lambda n,a,**kw:real(n,a,db_path=state,offline=kw['offline']))
    monkeypatch.setattr(sys,'argv',['jin10_mcp.py','list_flash','--summary'])
    j.main()
    assert json.loads(capsys.readouterr().out)['has_more'] is True

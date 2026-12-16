from contextlib import closing
from datetime import datetime, timezone
import sqlite3

import pytest
import jin10_mcp as gateway


def item(n):
    return dict(
        id=str(n),
        title="标题" + str(n),
        introduction="简介",
        url=f"https://xnews.jin10.com/details/{n}",
        time=f"2026-12-08T{n:02d}:00:00+08:00",
    )


@pytest.fixture
def chain(tmp_path, monkeypatch):
    path = tmp_path / "state.sqlite3"
    calls = []

    def invoke(_, name, args, reserve):
        reserve()
        calls.append((name, args.copy()))
        if name == "list_news":
            data = (
                dict(items=[item(3)], has_more=True, next_cursor="opaque")
                if not args
                else dict(items=[item(2), item(1)], has_more=False, next_cursor="")
            )
        else:
            n = int(args["id"])
            data = item(n) | dict(content="·“”" if n == 2 else "真正的报道内容")
        return dict(status=200, message="", data=data)

    monkeypatch.setattr(gateway, "_credential", lambda: "fixture")
    monkeypatch.setattr(gateway, "_invoke", invoke)
    seed = gateway.query("list_news", {}, db_path=path)["receipt"]
    gateway.query("get_news", {"id": "3"}, db_path=path)
    monkeypatch.setattr(
        gateway, "_now", lambda: datetime(2050, 1, 1, tzinfo=timezone.utc)
    )
    calls.clear()
    return path, seed, calls


def test_expired_detail_reused_page_survives_partial_budget_and_offline_needs_no_secret(
    chain, monkeypatch
):
    from jin10_news_history import run

    path, seed, calls = chain
    result = run(path, seed, pages=1, details=1)
    assert calls == [("list_news", {"cursor": "opaque"}), ("get_news", {"id": "2"})]
    assert (
        result["reason"] == "detail_budget"
        and result["missing"] == 1
        and result["ids"] == 3
    )
    calls.clear()
    resumed = run(path, seed, pages=0, details=1)
    assert calls == [("get_news", {"id": "1"})] and resumed["reason"] == "end_of_chain"
    assert resumed["missing"] == 0 and resumed["details"] == 3
    monkeypatch.setattr(
        gateway, "_credential", lambda: pytest.fail("offline asked for a key")
    )
    calls.clear()
    replay = run(path, seed, offline=True)
    assert (
        calls == []
        and replay["forms"] == resumed["forms"]
        and replay["tip"] == resumed["tip"]
    )
    assert replay["oldest"] == "2026-12-08T01:00:00+08:00"


def test_wrong_seed_digest_or_account_never_calls(chain, monkeypatch):
    from jin10_news_history import run

    path, seed, calls = chain
    monkeypatch.setattr(gateway, "_credential", lambda: "different")
    with pytest.raises(PermissionError):
        run(path, seed)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE receipts SET sha256='bad' WHERE id=?", (seed,))
    with pytest.raises(ValueError, match="digest"):
        run(path, seed, offline=True)
    assert calls == []


def test_daily_limit_is_one_reserved_call_and_never_empty_detail(chain, monkeypatch):
    from jin10_news_history import run

    path, seed, _ = chain
    gateway.query("list_news", {"cursor": "opaque"}, db_path=path)

    def limit(token, name, args, reserve):
        reserve()
        raise gateway.DailyLimit("今日该工具调用次数已达上限，请明日再试")

    monkeypatch.setattr(gateway, "_invoke", limit)
    limited = run(path, seed)
    assert limited["reason"] == "detail_quota" and limited["remote"]["get_news"] == 1
    assert limited["details"] == 1 and limited["missing"] == 2
    assert run(path, seed)["remote"]["get_news"] == 0


@pytest.mark.parametrize("fault", ["cursor", "url", "forward"])
def test_reject_invalid_continuation_before_fetching_its_details(chain, fault):
    from jin10_news_history import run

    path, seed, calls = chain
    child = gateway.query("list_news", {"cursor": "opaque"}, db_path=path)
    body = child["structuredContent"]
    if fault == "cursor":
        body["data"].update(has_more=True, next_cursor="opaque")
    if fault == "url":
        body["data"]["items"][0]["url"] = "https://xnews.jin10.com/details/3"
    if fault == "forward":
        body["data"]["items"][0]["time"] = "2026-12-09T00:00:00+08:00"
    raw = gateway._pack(body)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "UPDATE receipts SET payload=?,sha256=? WHERE id=?",
            (raw, gateway._digest(raw), child["receipt"]),
        )
    calls.clear()
    with pytest.raises(ValueError):
        run(path, seed)
    assert calls == []

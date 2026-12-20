import sqlite3
from contextlib import closing
from datetime import datetime, timezone

import pytest

import jin10.mcp as gateway
import jin10.mcp_history as history
from nmd_runtime.acquisition_cache import recent, replay


def page(hour, cursor):
    item = dict(
        content="内容",
        time=f"2026-12-08T{hour:02}:00:00+08:00",
        url=f"https://flash.jin10.com/detail/{hour}",
    )
    return dict(
        status=200,
        message="",
        data=dict(items=[item], next_cursor=cursor, has_more=bool(cursor)),
    )


def test_restart_uses_original_cursor_receipt_without_new_charge(tmp_path, monkeypatch):
    path = tmp_path / "ops/jin10-mcp/state.sqlite3"
    monkeypatch.setattr(gateway, "_credential", lambda: "fixture")
    calls = []

    def invoke(t, n, a, r):
        r()
        calls.append(dict(a))
        return {
            None: page(12, "opaque-A"),
            "opaque-A": page(11, "opaque-B"),
            "opaque-B": page(10, ""),
        }[a.get("cursor")]

    monkeypatch.setattr(gateway, "_invoke", invoke)
    gateway.query("list_flash", {}, db_path=path)
    expected = gateway.query("list_flash", {"cursor": "opaque-A"}, db_path=path)
    capture = history.capture

    def crash(*a, **kw):
        capture(*a, **kw)
        raise OSError("interrupted")

    with monkeypatch.context() as m:
        m.setattr(history, "capture", crash)
        with pytest.raises(OSError):
            history.run(tmp_path, 1)
    # Another interactive request for A now takes a different branch. Recovery must keep the first receipt.
    with monkeypatch.context() as m:
        m.setattr(gateway, "_now", lambda: datetime(2050, 1, 1, tzinfo=timezone.utc))
        m.setattr(
            gateway, "_invoke", lambda t, n, a, r: (r(), page(11, "wrong-branch"))[1]
        )
        gateway.query("list_flash", {"cursor": "opaque-A"}, db_path=path)
    result = history.run(tmp_path, 2)
    assert result["reason"] == "end_of_chain" and result["remote"] == 1
    assert calls == [{}, {"cursor": "opaque-A"}, {"cursor": "opaque-B"}]
    records = recent(tmp_path / "acquisition-cache.sqlite3", "news:jin10-flash")
    assert len(records) == 2
    assert {r["stage"] for r in records} == {"history_rows"}
    assert any(
        r["captured_at"] == expected["observed_at"]
        and replay(tmp_path / "acquisition-cache.sqlite3", r["id"])["rows"][0][
            "mcp_receipt"
        ]
        == expected["receipt"]
        for r in records
    )
    assert history.run(tmp_path, 2)["remote"] == 0


def test_repeated_cursor_stops_before_archive(tmp_path, monkeypatch):
    path = tmp_path / "ops/jin10-mcp/state.sqlite3"
    monkeypatch.setattr(gateway, "_credential", lambda: "fixture")
    monkeypatch.setattr(
        gateway, "_invoke", lambda t, n, a, r: (r(), page(11 if a else 12, "A"))[1]
    )
    gateway.query("list_flash", {}, db_path=path)
    with pytest.raises(ValueError, match="cursor"):
        history.run(tmp_path, 2)
    assert not (tmp_path / "acquisition-cache.sqlite3").exists()
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM receipts").fetchone()[0] == 2


def test_keep_room_for_live_and_reject_changed_account(tmp_path, monkeypatch):
    path = tmp_path / "ops/jin10-mcp/state.sqlite3"
    monkeypatch.setattr(gateway, "_credential", lambda: "fixture")
    monkeypatch.setattr(gateway, "_invoke", lambda t, n, a, r: (r(), page(12, "A"))[1])
    gateway.query("list_flash", {}, db_path=path)
    monkeypatch.setenv("JIN10_MCP_DAILY_LIMIT", "3")
    assert history.run(tmp_path, 1)["reason"] == "quota_pause"
    monkeypatch.setattr(gateway, "_credential", lambda: "another")
    with pytest.raises(PermissionError):
        history.run(tmp_path, 1)


@pytest.mark.parametrize("matched", [True, False])
def test_bridge_requires_two_consecutive_originals_and_restarts(
    tmp_path, monkeypatch, matched
):
    path = tmp_path / history.DIR / "state.sqlite3"
    monkeypatch.setattr(gateway, "_credential", lambda: "fixture")

    def many(hours, cursor):
        p = page(hours[0], cursor)
        p["data"]["items"] = [page(h, cursor)["data"]["items"][0] for h in hours]
        return p

    results = iter(
        [
            many([10, 9], "head-one"),
            many([14, 13], "head-two"),
            many([12, 11], "bridge"),
            many([10, 9] if matched else [9, 8], "tail"),
        ]
    )
    monkeypatch.setattr(gateway, "_invoke", lambda t, n, a, r: (r(), next(results))[1])
    gateway.query("list_flash", {}, db_path=path)
    with monkeypatch.context() as m:
        m.setattr(gateway, "_now", lambda: datetime(2050, 1, 1, tzinfo=timezone.utc))
        gateway.query("list_flash", {}, db_path=path)
    assert history.bridge(tmp_path, 1)["reason"] == "batch_limit"
    assert history.bridge(tmp_path, 1)["outcomes"] == {
        "2": "overlap" if matched else "no_overlap"
    }
    assert history.bridge(tmp_path, 8)["remote"] == 0
    assert {
        r["count"]
        for r in recent(tmp_path / "acquisition-cache.sqlite3", "news:jin10-flash")
    } == {2}

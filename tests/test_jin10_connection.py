import pytest

import jin10_mcp as j


@pytest.fixture
def wire(tmp_path, monkeypatch):
    monkeypatch.setattr(j, "DB", tmp_path / "state.sqlite3")
    monkeypatch.setattr(j, "_credential", lambda: "fixture")
    monkeypatch.setenv("JIN10_MCP_DAILY_LIMIT", "2")
    calls = []
    rows = [{"time": "2026-12-08 12:10:00", "content": "正文", "url": "https://example.invalid/1"}]

    def invoke(token, name, args, reserve):
        calls.append((name, args))
        reserve()
        return {"status": 200, "message": "ok", "data": {
            "items": rows, "has_more": True, "next_cursor": "unused"}}

    monkeypatch.setattr(j, "_invoke", invoke)
    return calls, rows


def test_probe_connection_uses_live_flash_and_shared_quota(wire):
    calls, rows = wire
    j.query("list_flash", {}, db_path=j.DB)
    rows.append(dict(rows[0], content="另一条快讯"))
    assert j.probe_connection() == "金十连接成功，收到 2 条快讯。"
    with pytest.raises(ValueError, match="^金十连接探测失败。$"):
        j.probe_connection()
    assert calls == [("list_flash", {}), ("list_flash", {})]


@pytest.mark.parametrize("invalid", [[], [{}], [{"content": "  ", "time": "今天", "url": "链接"}]])
def test_probe_connection_rejects_invalid_rows(wire, invalid):
    calls, rows = wire
    rows[:] = invalid
    with pytest.raises(ValueError, match="^金十连接探测失败。$"):
        j.probe_connection()
    assert calls == [("list_flash", {})]


def test_probe_connection_hides_upstream_error(wire, monkeypatch):
    def fail(*args):
        raise RuntimeError("private upstream details")

    monkeypatch.setattr(j, "_invoke", fail)
    with pytest.raises(ValueError, match="^金十连接探测失败。$") as exc:
        j.probe_connection()
    assert exc.value.__context__ is None

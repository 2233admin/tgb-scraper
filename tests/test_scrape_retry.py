"""The list page survives a dropped connection and reports the real error."""

import httpx
import pytest

import nmd_runtime.scrape as scrape


class FakeLimiter:
    def wait(self):
        return None


class FlakyClient:
    """Fails the first call with a dropped connection, then succeeds."""

    def __init__(self, status=200, body="<html></html>"):
        self.calls = 0
        self.status = status
        self.body = body

    def get(self, url, timeout=20):
        self.calls += 1
        if self.calls == 1:
            raise httpx.ReadError("[SSL: UNEXPECTED_EOF_WHILE_READING]")
        return httpx.Response(self.status, text=self.body, request=httpx.Request("GET", url))


def test_list_codes_retries_once_after_a_dropped_connection():
    client = FlakyClient(body='<a href="/a/ABC123/">x</a>')
    codes = scrape.list_codes("jinghua", 499, client, FakeLimiter(), strict=True)
    assert codes == ["ABC123"]
    assert client.calls == 2


def test_list_codes_reports_the_first_error_when_the_fallback_is_missing():
    class AlwaysFails:
        def __init__(self):
            self.calls = 0

        def get(self, url, timeout=20):
            self.calls += 1
            raise httpx.ReadError("[SSL: UNEXPECTED_EOF_WHILE_READING]")

    client = AlwaysFails()
    with pytest.raises(httpx.ReadError):
        scrape.list_codes("jinghua", 499, client, FakeLimiter(), strict=True)
    assert client.calls == 3  # the first form twice, the fallback once before it raises


def test_list_codes_still_raises_a_404_without_a_prior_error():
    client = FlakyClient(status=404, body="")
    with pytest.raises(httpx.HTTPStatusError):
        scrape.list_codes("jinghua", 499, client, FakeLimiter(), strict=True)


@pytest.mark.parametrize("strict", [False, True])
def test_direct_404_preserves_the_pagination_mode(strict):
    def reply(request):
        assert request.url.path == "/jinghua/499-0"
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        if strict:
            with pytest.raises(httpx.HTTPStatusError) as error:
                scrape.list_codes("jinghua", 499, client, FakeLimiter(), strict=True)
            assert error.value.response.status_code == 404
        else:
            assert scrape.list_codes("jinghua", 499, client, FakeLimiter()) == []


@pytest.mark.parametrize("fallback_status", [200, 404, None])
def test_alternate_pagination_keeps_the_first_error_if_it_cannot_read_the_page(
    fallback_status, monkeypatch,
):
    monkeypatch.setattr(scrape.time, "sleep", lambda _: None)
    paths = iter(["/jinghua/499-0", "/jinghua/499-0", "/jinghua/499/0"])
    first_error = httpx.ReadError("first listing request failed")

    def reply(request):
        assert request.url.path == next(paths)
        if request.url.path.endswith("-0"):
            raise first_error
        if fallback_status is None:
            raise httpx.ConnectError("alternate listing request failed")
        return httpx.Response(fallback_status, text='<a href="/a/ABC123/">x</a>')

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        if fallback_status == 200:
            assert scrape.list_codes("jinghua", 499, client, FakeLimiter(), strict=True) == ["ABC123"]
        else:
            with pytest.raises(httpx.ReadError) as error:
                scrape.list_codes("jinghua", 499, client, FakeLimiter(), strict=True)
            assert error.value is first_error
    assert next(paths, None) is None


def test_run_board_todo_keeps_global_snapshot_semantics_without_full_load(tmp_path, monkeypatch):
    from nmd_runtime.scrape import open_state

    db = open_state(tmp_path / "state.db")
    db.executemany(
        "INSERT OR IGNORE INTO seen VALUES (?, ?, ?)",
        [("c1", 1, "tieba"), ("c2", 1, "bbs")],
    )
    db.executemany("INSERT OR IGNORE INTO dead VALUES (?, ?, ?)", [("c3", "empty", 0.0)])
    db.commit()
    monkeypatch.setattr(
        scrape, "list_codes",
        lambda board, page, client, limiter: ["c1", "c2", "c3", "c4", "c4", "c5"]
        if page == 1 else ["c5", "c6"],
    )
    monkeypatch.setattr(scrape, "fetch_one", lambda code, board, client, limiter, **kw: [])
    scrape.run_board("tieba", 2, None, None, db, tmp_path, 4)
    # c1/c2 全局 seen 去重（跨 board 也一样），c3 死信，c4/c5 本轮内去重
    assert sorted(r[0] for r in db.execute("SELECT code FROM dead")) == ["c3", "c4", "c5", "c6"]
    assert sorted(r[0] for r in db.execute("SELECT code FROM seen")) == ["c1", "c2"]


def _ns(status=200, url="https://www.tgb.cn/a/C1", text="", payload=None):
    from types import SimpleNamespace
    return SimpleNamespace(status_code=status, url=url, text=text,
                           json=lambda: payload, raise_for_status=lambda: None)


def test_fetch_one_login_wall_raises_instead_of_empty():
    class WallClient:
        def get(self, u, timeout=None):
            return _ns(url="https://sso.tgb.cn/web/login?ret=https://www.tgb.cn/a/W1",
                       text="<html><body>login</body></html>")
    with pytest.raises(scrape.LoginRequired):
        scrape.fetch_one("W1", "bbs", WallClient(), FakeLimiter())


def test_fetch_one_does_not_retry_403():
    class Forbidden:
        def __init__(self):
            self.calls = 0
        def get(self, u, timeout=None):
            self.calls += 1
            return _ns(status=403, text="forbidden")
    client = Forbidden()
    with pytest.raises(RuntimeError, match="403"):
        scrape.fetch_one("C9", "bbs", client, FakeLimiter())
    assert client.calls == 1


def test_discover_index_reads_dto_list():
    class IndexClient:
        def get(self, u, timeout=None):
            assert "getZh?pageNo=" in u
            return _ns(payload={"dto": {"list": [
                {"newTopicID": 111}, {"newTopicID": 222}, {"newTopicID": 111},
            ]}})
    assert scrape.discover_index(IndexClient(), 1, FakeLimiter()) == ["111", "222"]


def _row(code):
    return {"code": code, "url": f"https://www.tgb.cn/a/{code}", "board": "b",
            "title": "t", "floor": 1, "uid": "u", "author": "a",
            "created_at": "2026-12-01", "text": f"text of {code} here",
            "n_img": 0, "source": "html"}


def test_waf_midrun_flushes_aborts_and_cools_down(tmp_path, monkeypatch):
    from nmd_runtime.scrape import open_state
    db = open_state(tmp_path / "state.db")
    def fake_fetch(code, board, client, limiter, **kw):
        if code == "B":
            raise scrape.WafBlocked("被跳转到 CertPage")
        return [_row(code)]
    monkeypatch.setattr(scrape, "list_codes", lambda *a: ["A", "B"])
    monkeypatch.setattr(scrape, "fetch_one", fake_fetch)
    with pytest.raises(scrape.WafBlocked):
        scrape.run_board("b", 1, None, FakeLimiter(), db, tmp_path, 1)
    assert (tmp_path / "data" / ".tgb_cooldown").exists()
    assert [r[0] for r in db.execute("SELECT code FROM seen")] == ["A"]
    assert db.execute("SELECT code FROM dead").fetchall() == []
    assert list((tmp_path / "data" / "parquet").rglob("*.parquet")) != []


def test_login_wall_post_never_marked_dead(tmp_path, monkeypatch):
    from nmd_runtime.scrape import open_state
    db = open_state(tmp_path / "state.db")
    def fake_fetch(code, board, client, limiter, **kw):
        raise scrape.LoginRequired("正文被重定向到登录页 W1")
    monkeypatch.setattr(scrape, "list_codes", lambda *a: ["W1"])
    monkeypatch.setattr(scrape, "fetch_one", fake_fetch)
    with pytest.raises(scrape.LoginRequired):
        scrape.run_board("b", 1, None, FakeLimiter(), db, tmp_path, 1)
    assert db.execute("SELECT code FROM dead").fetchall() == []


def _main_argv(tmp_path, *extra):
    import sys
    (tmp_path / "cookies.json").write_text("[]", encoding="utf-8")
    return ["scrape.py", "--root", str(tmp_path), *extra]


def test_main_stops_whole_run_on_first_waf(tmp_path, monkeypatch):
    import sys
    calls = []
    def fake_run(board, *a, **kw):
        calls.append(board)
        raise scrape.WafBlocked("被跳转到 CertPage")
    monkeypatch.setattr(scrape, "run_board", fake_run)
    monkeypatch.setattr(sys, "argv", _main_argv(tmp_path, "--board", "all"))
    assert scrape.main() == 2
    assert calls == ["bbs"]
    assert (tmp_path / "data" / ".tgb_cooldown").exists()


def test_main_respects_cooldown_and_stale_passes(tmp_path, monkeypatch):
    import sys, time
    from nmd_runtime.scrape import write_cooldown
    calls = []
    monkeypatch.setattr(scrape, "run_board", lambda *a, **kw: calls.append(a[0]))
    monkeypatch.setattr(scrape, "run_index",
                        lambda *a, **kw: calls.append("index"))
    monkeypatch.setattr(sys, "argv", _main_argv(tmp_path))
    write_cooldown(tmp_path)
    assert scrape.main() == 0
    assert calls == []
    (tmp_path / "data" / ".tgb_cooldown").write_text(str(time.time() - 7 * 3600),
                                                    encoding="utf-8")
    assert scrape.main() == 0
    assert calls == ["index"]

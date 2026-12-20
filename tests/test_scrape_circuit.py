"""熔断/冷却/登录墙/重试/记账：WAF 整轮停、有冷却写入、参数可调、不毒化 dead、记账三数齐。"""

import inspect
import time

import httpx
import pytest

import nmd_runtime.scrape as scrape


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(scrape.time, "sleep", lambda *a: None)


class FakeLimiter:
    def wait(self):
        return None


ARTICLE = (
    '<html><head><title>T_淘股吧</title></head><body>'
    '<div class="comment-data" id="reply_7_1">'
    '<div class="comment-data-user">au\n2026-01-02</div>'
    '<div class="comment-data-text">hi</div>'
    "</div></body></html>"
)


def resp(status, url, text=""):
    return httpx.Response(status, text=text, request=httpx.Request("GET", url))


class ScriptClient:
    """按帖子 code 决定回什么；记录实际发起的抓取。"""

    def __init__(self, routes):
        self.routes = routes
        self.fetched = []
        self.calls = 0

    def get(self, url, timeout=25):
        self.calls += 1
        code = url.rsplit("/", 1)[-1]
        self.fetched.append(code)
        kind = self.routes.get(code, ("empty",))
        if kind[0] == "article":
            return resp(200, url, ARTICLE)
        if kind[0] == "empty":
            return resp(200, url, "<html>no floors</html>")
        if kind[0] == "waf-status":
            return resp(403, url, "<html>blocked</html>")
        if kind[0] == "waf-page":
            return resp(200, "https://www.tgb.cn/CertPage.html", "<html>cert</html>")
        if kind[0] == "login":
            return resp(200, "https://sso.tgb.cn/web/login/index", "<html>login</html>")
        if kind[0] == "status":
            return resp(kind[1], url, "<html>e</html>")
        raise httpx.ConnectError("boom")


def test_fetch_one_waf_never_retries():
    for route in ("waf-status", "waf-page"):
        client = ScriptClient({"X": (route,)})
        with pytest.raises(scrape.WafBlocked):
            scrape.fetch_one("X", "bbs", client, FakeLimiter())
        assert client.calls == 1


def test_fetch_one_login_wall_raises_without_retry():
    client = ScriptClient({"X": ("login",)})
    with pytest.raises(scrape.LoginRequired):
        scrape.fetch_one("X", "bbs", client, FakeLimiter())
    assert client.calls == 1


def test_fetch_one_4xx_does_not_retry():
    client = ScriptClient({"X": ("status", 404)})
    with pytest.raises(RuntimeError):
        scrape.fetch_one("X", "bbs", client, FakeLimiter())
    assert client.calls == 1


def test_fetch_one_5xx_and_network_errors_retry():
    stats = {"list": 0, "article": 0, "retry": 0}
    client = ScriptClient({"X": ("status", 500)})
    with pytest.raises(RuntimeError):
        scrape.fetch_one("X", "bbs", client, FakeLimiter(), stats)
    assert client.calls == 3
    assert stats["retry"] == 2


def test_fetch_one_network_error_retries_then_succeeds():
    class Flaky:
        def __init__(self):
            self.calls = 0

        def get(self, url, timeout=25):
            self.calls += 1
            if self.calls <= 2:
                raise httpx.ConnectError("dropped")
            return resp(200, url, "<html>no floors</html>")

    stats = {"list": 0, "article": 0, "retry": 0}
    assert scrape.fetch_one("X", "bbs", Flaky(), FakeLimiter(), stats) == []
    assert stats["retry"] == 2


def test_run_board_waf_stops_the_whole_round(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(scrape, "list_codes", lambda *a, **k: ["A", "B", "C"])
    client = ScriptClient({"A": ("article",), "B": ("waf-status",)})
    db = scrape.open_state(tmp_path / "s.db")
    with pytest.raises(scrape.WafBlocked):
        scrape.run_board("bbs", 1, client, FakeLimiter(), db, tmp_path, 1)
    stats = {"list": 3, "article": 1, "retry": 0}

    assert client.fetched == ["A", "B"]  # C 整轮停止后未再抓
    assert scrape.cooldown_until(db) > time.time()  # 熔断写了冷却
    assert db.execute("SELECT COUNT(*) FROM dead").fetchone()[0] == 0  # 不毒化 dead
    assert db.execute("SELECT code, floor FROM seen").fetchall() == [("A", 1)]
    assert (stats["list"], stats["article"]) == (3, 1)
    out = capsys.readouterr().out
    assert "list=3" in out and "article=1" in out and "retry=0" in out


def test_run_board_login_wall_stops_without_dead(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(scrape, "list_codes", lambda *a, **k: ["L1", "L2"])
    client = ScriptClient({"L1": ("login",), "L2": ("login",)})
    db = scrape.open_state(tmp_path / "s.db")
    with pytest.raises(scrape.LoginRequired):
        scrape.run_board("bbs", 1, client, FakeLimiter(), db, tmp_path, 1)
    stats = {"list": 2, "article": 0, "retry": 0}

    assert client.fetched == ["L1"]
    assert db.execute("SELECT COUNT(*) FROM dead").fetchone()[0] == 0
    assert stats["list"] == 2 and stats["article"] == 0
    assert "retry=" in capsys.readouterr().out


def test_run_board_skips_while_in_cooldown(tmp_path, capsys):
    client = ScriptClient({})
    db = scrape.open_state(tmp_path / "s.db")
    scrape.set_cooldown(db, 6)
    stats = scrape.run_board("bbs", 1, client, FakeLimiter(), db, tmp_path, 1)

    assert client.calls == 0
    assert stats == {"list": 0, "article": 0, "retry": 0}
    assert "冷却" in capsys.readouterr().out


def test_cooldown_hours_is_tunable(tmp_path):
    db = scrape.open_state(tmp_path / "s.db")
    assert inspect.signature(scrape.run_board).parameters["cooldown_hours"].default == 6.0
    before = time.time()
    scrape.set_cooldown(db, 0.5)
    assert 1700 < scrape.cooldown_until(db) - before < 1900


def test_run_board_accounts_list_article_retry(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(scrape, "list_codes", lambda *a, **k: ["A", "E"])
    client = ScriptClient({"A": ("article",), "E": ("empty",)})
    db = scrape.open_state(tmp_path / "s.db")
    stats = scrape.run_board("bbs", 1, client, FakeLimiter(), db, tmp_path, 1)

    assert stats == {"list": 2, "article": 1, "retry": 0}
    out = capsys.readouterr().out
    assert "list=2" in out and "article=1" in out and "retry=0" in out
    assert db.execute("SELECT reason FROM dead").fetchall() == [("empty",)]

"""The list page that the site answers with a login page ends the anonymous run."""

import httpx
import pytest

import nmd_runtime.scrape as scrape
import nmd_runtime.worker as worker


class FakeLimiter:
    def wait(self):
        return None


class LoginClient:
    """Every list request lands on the site's login page."""

    def __init__(self):
        self.calls = 0

    def get(self, url, timeout=20):
        self.calls += 1
        final = "https://sso.tgb.cn/web/login/index"
        return httpx.Response(
            200, text="<html>login</html>", request=httpx.Request("GET", final)
        )


def test_list_codes_raises_login_required_for_a_login_redirect():
    client = LoginClient()
    with pytest.raises(scrape.LoginRequired):
        scrape.list_codes("bbs", 5709, client, FakeLimiter(), strict=True)
    assert client.calls == 1  # a login page is an answer, not a dropped connection


def test_list_codes_still_reads_a_board_page():
    class BoardClient:
        def get(self, url, timeout=20):
            return httpx.Response(
                200,
                text='<a href="/a/ABC123/">x</a>',
                request=httpx.Request("GET", url),
            )

    assert scrape.list_codes("bbs", 500, BoardClient(), FakeLimiter(), strict=True) == [
        "ABC123"
    ]


def test_worker_stops_at_the_login_wall_without_failing(monkeypatch, capsys, tmp_path):
    def login_wall(*args, **kwargs):
        raise scrape.LoginRequired("列表页被重定向到登录页 https://sso.tgb.cn/web/login/index")

    monkeypatch.setattr(worker, "open_state", lambda path: scrape.open_state(tmp_path / "s.db"))
    monkeypatch.setattr(worker, "list_codes", login_wall)
    monkeypatch.setattr(
        "sys.argv",
        ["worker.py", "--board", "bbs", "--max-pages", "1", "--interval", "2.5", "--anon"],
    )

    assert worker.main() == 0
    assert "登录" in capsys.readouterr().out

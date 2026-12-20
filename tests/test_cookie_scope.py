import json
from pathlib import Path

import httpx

from nmd_runtime.scrape import cookie_event_hooks, load_cookies


def cookie(
    name, value, domain, path="/", expires=1893456000, secure=False, session=False
):
    return {
        "name": name,
        "value": value,
        "domain": domain,
        "path": path,
        "secure": secure,
        "expires": expires,
        "session": session,
        "httpOnly": True,
    }


def sent_cookie_header(jar, url):
    seen = {}

    def handle(request):
        seen["header"] = request.headers.get("cookie", "")
        return httpx.Response(200)

    with httpx.Client(
        cookies={},
        event_hooks=cookie_event_hooks(jar),
        transport=httpx.MockTransport(handle),
        follow_redirects=False,
    ) as client:
        client.get(url)
    return seen["header"]


def test_cookies_are_scoped_to_the_requested_host(tmp_path):
    path = tmp_path / "cookies.json"
    path.write_text(
        json.dumps(
            [
                cookie("login", "shared", ".tgb.cn"),
                cookie("acw_tc", "www-only", "www.tgb.cn"),
                cookie("acw_tc", "cj-only", "cj.tgb.cn"),
                cookie("acw_tc", "shuo-only", "shuo.tgb.cn"),
            ]
        ),
        encoding="utf-8",
    )

    jar = load_cookies(path)
    header = sent_cookie_header(jar, "https://www.tgb.cn/bbs/5688/0")
    cookies = dict(part.strip().split("=", 1) for part in header.split(";") if part.strip())
    assert cookies == {"login": "shared", "acw_tc": "www-only"}


def test_expired_cookies_are_not_sent(tmp_path):
    path = tmp_path / "cookies.json"
    path.write_text(
        json.dumps([cookie("old", "value", ".tgb.cn", expires=1)]),
        encoding="utf-8",
    )

    header = sent_cookie_header(load_cookies(path), "https://www.tgb.cn/bbs/")
    assert "old" not in header


def test_host_only_cookie_is_limited_to_its_exact_host(tmp_path):
    path = tmp_path / "cookies.json"
    path.write_text(
        json.dumps([cookie("host", "value", "www.tgb.cn")]),
        encoding="utf-8",
    )

    host_header = sent_cookie_header(load_cookies(path), "https://www.tgb.cn/")
    nested_header = sent_cookie_header(
        load_cookies(path), "https://nested.www.tgb.cn/"
    )
    assert "host=value" in host_header
    assert "host=value" not in nested_header

def test_path_cookie_matches_only_its_path_prefix(tmp_path):
    path = tmp_path / "cookies.json"
    path.write_text(
        json.dumps([cookie("section", "bbs", ".tgb.cn", path="/bbs")]),
        encoding="utf-8",
    )
    jar = load_cookies(path)
    bbs_header = sent_cookie_header(jar, "https://www.tgb.cn/bbs/5688/0")
    other_header = sent_cookie_header(jar, "https://www.tgb.cn/bbsx/5688/0")
    assert "section=bbs" in bbs_header
    assert "section=bbs" not in other_header


def test_secure_cookie_is_not_sent_over_http(tmp_path):
    path = tmp_path / "cookies.json"
    path.write_text(
        json.dumps([cookie("secure", "value", ".tgb.cn", secure=True)]),
        encoding="utf-8",
    )

    header = sent_cookie_header(load_cookies(path), "http://www.tgb.cn/bbs/")
    assert "secure=value" not in header


def test_session_cookie_is_sent_despite_negative_cdp_expiry(tmp_path):
    path = tmp_path / "cookies.json"
    path.write_text(
        json.dumps(
            [cookie("session", "value", ".tgb.cn", expires=-1, session=True)]
        ),
        encoding="utf-8",
    )

    header = sent_cookie_header(load_cookies(path), "https://www.tgb.cn/bbs/")
    assert "session=value" in header


def test_http_only_metadata_is_preserved(tmp_path):
    path = tmp_path / "cookies.json"
    path.write_text(
        json.dumps([cookie("private", "value", ".tgb.cn")]),
        encoding="utf-8",
    )
    jar = load_cookies(path)
    loaded = next(item for item in jar if item.name == "private")
    assert loaded.has_nonstandard_attr("HttpOnly")


def test_response_cookie_is_available_on_same_origin_redirect(tmp_path):
    path = tmp_path / "cookies.json"
    path.write_text("[]", encoding="utf-8")
    jar = load_cookies(path)
    sent = []

    def handle(request):
        sent.append(request.headers.get("cookie", ""))
        if request.url.path == "/start":
            return httpx.Response(
                302,
                headers={
                    "Location": "/next",
                    "Set-Cookie": "acw_tc=challenge; Domain=www.tgb.cn; Path=/",
                },
            )
        return httpx.Response(200)

    with httpx.Client(
        cookies={},
        event_hooks=cookie_event_hooks(jar),
        transport=httpx.MockTransport(handle),
        follow_redirects=True,
    ) as client:
        client.get("https://www.tgb.cn/start")

    assert sent == ["", "acw_tc=challenge"]

import json
import re
import sqlite3
import sys
from contextlib import closing
from hashlib import sha1
from pathlib import Path
from types import SimpleNamespace

import httpx
import pyarrow.parquet as pq
import pytest

import news


TENCENT = "cn-tencent-724"
FASTBULL = "cn-fastbull-news"
QQ_ARTICLE = "https://view.inews.qq.com/a/20261201A05QW800"
FAST_ARTICLE = "https://www.fastbull.com/cn/news-detail/4387900_1"


@pytest.fixture
def catalog():
    sources = json.loads((news.ROOT / "sources.json").read_text(encoding="utf-8"))
    return {src["id"]: src for src in sources["sources"]}


def response_transport(url, response):
    def reply(request):
        assert (request.method, str(request.url)) == ("GET", url)
        return response()

    return httpx.MockTransport(reply)


@pytest.fixture
def isolated_news(tmp_path, monkeypatch):
    def configure(source, transport):
        (tmp_path / "sources.json").write_text(
            json.dumps({"sources": [source]}), encoding="utf-8",
        )
        monkeypatch.setattr(news, "ROOT", tmp_path)
        monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json")
        monkeypatch.setattr(sys, "argv", ["news.py", "--source", source["id"]])
        client = httpx.Client
        monkeypatch.setattr(news.httpx, "Client", lambda **kw: client(transport=transport, **kw))
        return tmp_path / "data"

    return configure


def stored_rows(root):
    rows = []
    for part in (root / "parquet").rglob("*.parquet"):
        with pq.ParquetFile(part) as file:
            rows.extend(file.read().to_pylist())
    return sorted(rows, key=lambda r: (r["url"], r["created_at"]))


def test_tencent_reads_nested_article_link_credit_and_wall_time(catalog, isolated_news):
    source = catalog[TENCENT]
    payload = {"data": {"tabs": [{"articleList": [
        {"title": "快讯标题", "desc": "<b>市场摘要</b>", "link_info": {"url": QQ_ARTICLE},
         "media_info": {"chl_name": "财联社"}, "publish_time": "2026-12-01 09:47:08.1234"},
        {"title": "只有标题", "link_info": {"url": "https://view.inews.qq.com/a/second"},
         "publish_time": "2026-02-30 09:00:00", "update_time": "2026-12-01 09:45:13"},
        {"desc": "只有摘要", "link_info": {"url": "https://view.inews.qq.com/a/third"}},
        *({"title": "不能以标题补正文", "link_info": {"url": url}} for url in (
            None, "{raw:link_info.url}", source["config"]["url"],
            "https://view.inews.qq.com/a/", "https://view.inews.qq.com.evil.invalid/a/item",
        )),
    ]}]}}
    transport = response_transport(source["config"]["url"], lambda: httpx.Response(200, json=payload))
    root = isolated_news(source, transport)
    news.main()
    rows = stored_rows(root)
    assert [(r["url"], r["title"], r["author"], r["created_at"], r["text"]) for r in rows] == [
        (QQ_ARTICLE, "快讯标题", "财联社", "2026-12-01 09:47:08.1234", "市场摘要"),
        ("https://view.inews.qq.com/a/second", "只有标题", "", "", ""),
        ("https://view.inews.qq.com/a/third", "只有摘要", "", "", "只有摘要"),
    ]


def fast_card(path, clock, summary):
    return (f'<a class="trending_type" href="{path}"><h4 class="title">标题 11:59</h4>'
            f'{summary}<span class="new_time" {clock}>12:12</span></a>')


def test_fastbull_reads_both_routes_and_does_not_invent_clock_or_body(catalog, isolated_news):
    source = catalog[FASTBULL]
    markup = "<main>" + "".join([
        fast_card("/cn/news-detail/4387900_1", 'data-date="1796088134078"', '<p class="brief">真实摘要</p>'),
        fast_card("/cn/news-detail/4387900_1", 'data-date="1796088134079"', '<p class="brief">真实摘要</p>'),
        fast_card("/cn/newsdetail/2", 'data-date="12:10"', '<p class="brief">  </p>'),
        fast_card("/cn/newsdetail/3", "", ""),
        fast_card("/cn/newsdetail/", 'data-date="1796088134078"', ""),
        fast_card("//evil.invalid/cn/newsdetail/4", 'data-date="1796088134078"', ""),
        fast_card("", 'data-date="1796088134078"', ""),
    ]) + "</main>"
    transport = response_transport(source["config"]["url"], lambda: httpx.Response(200, text=markup))
    root = isolated_news(source, transport)
    news.main()
    rows = stored_rows(root)
    assert [(r["url"], r["title"], r["created_at"], r["text"]) for r in rows] == [
        (FAST_ARTICLE, "标题 11:59", "2026-12-01T01:22:14.078+00:00", "真实摘要"),
        (FAST_ARTICLE, "标题 11:59", "2026-12-01T01:22:14.079+00:00", "真实摘要"),
        ("https://www.fastbull.com/cn/newsdetail/2", "标题 11:59", "", ""),
        ("https://www.fastbull.com/cn/newsdetail/3", "标题 11:59", "", ""),
    ]


def test_fastbull_writer_preserves_versions_and_ignores_exact_replay(catalog, isolated_news, monkeypatch):
    source = catalog[FASTBULL]
    clock = SimpleNamespace(time=news.time.time, strftime=lambda fmt: "20261201-020000")
    monkeypatch.setattr(news, "time", clock)
    versions = [fast_card("/cn/news-detail/4387900_1", f'data-date="{ms}"', '<p class="brief">同一摘要</p>')
                for ms in (1796088134078, 1796088134079, 1796088134080)]
    cards = [versions[0], versions[0], versions[1]]
    transport = response_transport(source["config"]["url"], lambda: httpx.Response(200, text="<main>" + "".join(cards) + "</main>"))
    root = isolated_news(source, transport)
    legacy = sha1(FAST_ARTICLE.encode("utf-8")).hexdigest()[:12]
    with closing(news.open_state(root / "state.db")) as db:
        db.execute("INSERT INTO seen VALUES (?, ?, ?)", (legacy, 1, FASTBULL))
        db.commit()

    news.main()
    cards.append(versions[2])
    news.main()
    news.main()

    rows = stored_rows(root)
    assert sorted((r["url"], r["created_at"], r["text"]) for r in rows) == [
        (FAST_ARTICLE, f"2026-12-01T01:22:14.{ms}+00:00", "同一摘要") for ms in ("078", "079", "080")
    ]
    parts = sorted((root / "parquet").rglob("*.parquet"))
    assert len(parts) == 2
    assert all(re.fullmatch(rf"part-20261201-020000-{FASTBULL}-[0-9a-f]{{32}}\.parquet", p.name)
               for p in parts)
    with closing(sqlite3.connect(root / "state.db")) as db:
        stored = db.execute("SELECT code FROM seen WHERE board = ?", (FASTBULL,)).fetchall()
    assert sorted(code for (code,) in stored) == sorted([legacy, *(r["code"] for r in rows)])


@pytest.mark.parametrize("sid", [TENCENT, FASTBULL])
def test_unchanged_listing_stays_healthy_but_an_empty_listing_counts(catalog, isolated_news, sid):
    source = catalog[sid]
    articles = [{"title": "快讯", "link_info": {"url": QQ_ARTICLE}}]
    cards = [fast_card("/cn/news-detail/4387900_1", 'data-date="1796088134078"', "")]

    def response():
        if sid == TENCENT:
            return httpx.Response(200, json={"data": {"tabs": [{"articleList": articles}]}})
        return httpx.Response(200, text="<main>" + "".join(cards) + "</main>")

    root = isolated_news(source, response_transport(source["config"]["url"], response))

    def health():
        state = json.loads((root / "health.json").read_text(encoding="utf-8"))[sid]
        return state["state"], state["empty"]

    news.main()
    initial = stored_rows(root)
    assert [r["url"] for r in initial] == [QQ_ARTICLE if sid == TENCENT else FAST_ARTICLE]
    for _ in range(5):
        news.main()
    assert health() == ("ok", 0)
    assert stored_rows(root) == initial

    articles.clear()
    cards.clear()
    news.main()
    assert health() == ("ok", 1)
    for _ in range(4):
        news.main()
    assert health() == ("dead", 5)


@pytest.mark.parametrize("sid, url", [(TENCENT, QQ_ARTICLE), (FASTBULL, FAST_ARTICLE)])
def test_list_source_does_not_mark_seen_when_parquet_write_fails(
    sid, url, catalog, isolated_news, monkeypatch,
):
    source = catalog[sid]
    if sid == TENCENT:
        def response():
            return httpx.Response(200, json={"data": {"tabs": [{"articleList": [
                {"title": "标题", "desc": "摘要", "publish_time": "2026-12-01 09:47:08",
                 "link_info": {"url": url}},
            ]}]}})
    else:
        def response():
            return httpx.Response(200, text=fast_card(
                "/cn/news-detail/4387900_1", 'data-date="1796088134078"', '<p class="brief">摘要</p>',
            ))
    root = isolated_news(source, response_transport(source["config"]["url"], response))

    def fail_after_partial_write(table, where, **kwargs):
        Path(where).write_bytes(b"partial")
        raise OSError("injected Parquet failure")

    with monkeypatch.context() as m:
        m.setattr(pq, "write_table", fail_after_partial_write)
        with pytest.raises(OSError, match="injected Parquet failure"):
            news.main()
    with closing(sqlite3.connect(root / "state.db")) as db:
        seen = db.execute("SELECT code FROM seen WHERE board = ?", (sid,)).fetchall()
    files = [path.name for path in (root / "parquet").rglob("*") if path.is_file()]
    assert (seen, files) == ([], [])

    news.main()
    rows = stored_rows(root)
    assert [r["url"] for r in rows] == [url]
    with closing(sqlite3.connect(root / "state.db")) as db:
        assert db.execute("SELECT code FROM seen WHERE board = ?", (sid,)).fetchall() == [(rows[0]["code"],)]


def test_regular_dict_json_still_expands_simple_template_and_keeps_title_fallback():
    url = "https://example.invalid/list"
    source = {"id": "ordinary", "config": {"url": url, "itemsPath": "data.0.items",
              "titlePaths": ["title"], "publishedAtPath": "published", "urlTemplate": "https://example.invalid/{raw:id}"}}
    transport = response_transport(url, lambda: httpx.Response(200, json={"data": {"0": {"items": [
        {"title": "普通标题", "id": "123", "published": "2026-11-30 20:21"},
    ]}}}))
    with httpx.Client(transport=transport) as client:
        rows = news.parse_json(source, client)
    assert [(r["url"], r["title"], r["text"], r["created_at"]) for r in rows] == [
        ("https://example.invalid/123", "普通标题", "普通标题", "2026-11-30 20:21"),
    ]


def test_fill_rss_bodies_only_fetches_missing_text():
    hits = []

    def reply(request):
        hits.append(str(request.url))
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"},
                              content='<html><head><meta charset="utf-8"></head><body><p>正文</p></body></html>'.encode("utf-8"))

    rows = [
        {"url": "https://example.invalid/a", "text": ""},
        {"url": "https://example.invalid/a", "text": ""},
        {"url": "https://example.invalid/b", "text": "已有"},
        {"url": "", "text": ""},
    ]
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        assert news.fill_rss_bodies(rows, client) == 2
    assert [r["text"] for r in rows] == ["正文", "正文", "已有", ""]
    assert hits == ["https://example.invalid/a"]


def test_quiet_skip_exempts_versioned_and_bounds_rounds():
    assert news.quiet_skip("x", {}) is False
    assert news.quiet_skip("x", {"quiet": 2}) is False
    assert news.quiet_skip("x", {"quiet": 3}) is True
    assert news.quiet_skip("x", {"quiet": 4}) is True
    assert news.quiet_skip("x", {"quiet": 5}) is False
    assert news.quiet_skip(news.MICROSOFT, {"quiet": 4}) is False
    assert news.quiet_skip(news.MKTNEWS, {"quiet": 4}) is False


EMPTY_FEED = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<rss version="2.0"><channel><title>t</title></channel></rss>'
)


def test_quiet_source_skips_two_rounds_then_revisits(tmp_path, monkeypatch):
    hits = []
    feed = "https://example.invalid/feed"
    source = {"id": "quiet-rss", "name": "Q", "kind": "rss", "config": {"feedUrl": feed}}
    (tmp_path / "sources.json").write_text(json.dumps({"sources": [source]}), encoding="utf-8")
    monkeypatch.setattr(news, "ROOT", tmp_path)
    monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json")
    monkeypatch.setattr(news, "EXTRA", [])
    monkeypatch.setattr(sys, "argv", ["news.py"])

    def reply(request):
        hits.append(1)
        return httpx.Response(200, content=EMPTY_FEED)

    real_client = httpx.Client
    monkeypatch.setattr(news.httpx, "Client",
                        lambda **kw: real_client(transport=httpx.MockTransport(reply), **kw))
    for _ in range(6):
        news.main()
    assert len(hits) == 4
    health = json.loads((tmp_path / "data" / "health.json").read_text(encoding="utf-8"))["quiet-rss"]
    assert health["quiet"] == 3
    assert health["state"] == "ok"


def test_fail_wait_for_is_exponential_capped_and_stable():
    assert news.FAIL_SKIP_AFTER == 2
    assert news.FAIL_SKIP_MAX == 8
    assert news.fail_wait_for("bad", 0) == 0
    assert news.fail_wait_for("bad", 1) == 0
    assert news.fail_wait_for("bad", 2) == 1
    assert news.fail_wait_for("bad", 3) == 2
    assert news.fail_wait_for("bad", 4) == 4
    assert news.fail_wait_for("bad", 9) == 8
    for sid in ("a", "openai-news", "x-foo"):
        for fail in range(2, 12):
            base = min(2 ** (fail - 2), 8)
            got = news.fail_wait_for(sid, fail)
            assert base <= got <= base + 1
            assert got == news.fail_wait_for(sid, fail)


def _backoff_scaffold(tmp_path, monkeypatch, sid):
    source = {"id": sid, "name": "B", "kind": "rss",
              "config": {"feedUrl": "https://example.invalid/f"}}
    (tmp_path / "sources.json").write_text(json.dumps({"sources": [source]}), encoding="utf-8")
    monkeypatch.setattr(news, "ROOT", tmp_path)
    monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json")
    monkeypatch.setattr(news, "EXTRA", [])
    monkeypatch.setattr(sys, "argv", ["news.py"])


def test_failing_source_backs_off_then_retries(tmp_path, monkeypatch):
    _backoff_scaffold(tmp_path, monkeypatch, "bad")
    attempts = []

    def boom(src, client=None, seen=None, outdir=None):
        attempts.append(1)
        raise TimeoutError("boom")

    monkeypatch.setattr(news, "parse_rss", boom)
    for _ in range(8):
        news.main()
    # r1/r2 尝试，r3 跳过，r4 尝试，r5/r6 跳过，r7 尝试，r8 跳过
    assert len(attempts) == 4
    st = json.loads((tmp_path / "data" / "health.json").read_text(encoding="utf-8"))["bad"]
    assert (st["fail"], st["empty"], st["fail_wait"], st["state"]) == (4, 4, 3, "ok")
    h = {"bad": dict(st)}
    news.mark(h, "bad", True, 0.0)
    assert (h["bad"]["fail"], h["bad"]["fail_wait"]) == (0, 0)


def test_quiet_empty_never_arms_backoff(tmp_path, monkeypatch):
    _backoff_scaffold(tmp_path, monkeypatch, "quiet-rss")
    monkeypatch.setattr(news, "parse_rss",
                        lambda src, client=None, seen=None, outdir=None: [])
    for _ in range(3):
        news.main()
    st = json.loads((tmp_path / "data" / "health.json").read_text(encoding="utf-8"))["quiet-rss"]
    assert st.get("fail", 0) == 0
    assert st.get("fail_wait", 0) == 0


def test_no_quiet_flag_runs_every_round(tmp_path, monkeypatch):
    _backoff_scaffold(tmp_path, monkeypatch, "quiet-rss")
    hits = []

    def reply(request):
        hits.append(1)
        return httpx.Response(200, content=EMPTY_FEED)

    real_client = httpx.Client
    monkeypatch.setattr(news.httpx, "Client",
                        lambda **kw: real_client(transport=httpx.MockTransport(reply), **kw))
    monkeypatch.setenv("TGB_NO_QUIET", "1")
    for _ in range(6):
        news.main()
    # 开关只关稳态跳过：连抓 5 轮，第 6 轮走判死（判死不受开关管）
    assert len(hits) == 5
    st = json.loads((tmp_path / "data" / "health.json").read_text(encoding="utf-8"))["quiet-rss"]
    assert (st.get("quiet", 0), st["state"]) == (0, "dead")


def test_no_backoff_flag_retries_until_dead(tmp_path, monkeypatch):
    _backoff_scaffold(tmp_path, monkeypatch, "bad")
    attempts = []

    def boom(src, client=None, seen=None, outdir=None):
        attempts.append(1)
        raise TimeoutError("boom")

    monkeypatch.setattr(news, "parse_rss", boom)
    monkeypatch.setenv("TGB_NO_BACKOFF", "1")
    for _ in range(6):
        news.main()
    assert len(attempts) == 5


def _tgb_scaffold(tmp_path, monkeypatch):
    source = {"id": "cn-tgb-index", "name": "T", "kind": "json_list",
              "config": {"url": "https://www.tgb.cn/newIndex/getZh?pageNo=1",
                         "mode": "json_api", "itemsPath": "dto.list"}}
    (tmp_path / "sources.json").write_text(json.dumps({"sources": [source]}), encoding="utf-8")
    monkeypatch.setattr(news, "ROOT", tmp_path)
    monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json")
    monkeypatch.setattr(news, "EXTRA", [])
    monkeypatch.setattr(sys, "argv", ["news.py"])


def test_tgb_skipped_during_cooldown(tmp_path, monkeypatch):
    _tgb_scaffold(tmp_path, monkeypatch)
    from scrape import write_cooldown
    write_cooldown(tmp_path)

    class NoFetch:
        def __init__(self, *a, **kw):
            pass
        def get(self, *a, **kw):
            raise AssertionError("cooldown 内不得碰淘股吧")

    monkeypatch.setattr(news.httpx, "Client", NoFetch)
    news.main()
    h = json.loads((tmp_path / "data" / "health.json").read_text(encoding="utf-8"))
    assert h.get("cn-tgb-index", {}).get("fail", 0) == 0


def test_tgb_waf_writes_cooldown(tmp_path, monkeypatch):
    _tgb_scaffold(tmp_path, monkeypatch)
    from types import SimpleNamespace

    class WalledClient:
        def __init__(self, *a, **kw):
            pass
        def get(self, url, headers=None, timeout=None):
            return SimpleNamespace(url="https://www.tgb.cn/CertPage?x=1",
                                   raise_for_status=lambda: None)

    monkeypatch.setattr(news.httpx, "Client", WalledClient)
    news.main()
    assert (tmp_path / "data" / ".tgb_cooldown").exists()
    h = json.loads((tmp_path / "data" / "health.json").read_text(encoding="utf-8"))
    assert h["cn-tgb-index"]["fail"] >= 1


def test_tgb_stale_cooldown_runs(tmp_path, monkeypatch):
    _tgb_scaffold(tmp_path, monkeypatch)
    import time
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / ".tgb_cooldown").write_text(
        str(time.time() - 7 * 3600), encoding="utf-8")
    hits = []
    real_client = httpx.Client

    def reply(request):
        hits.append(1)
        return httpx.Response(200, json={"dto": {"list": []}})

    monkeypatch.setattr(news.httpx, "Client",
                        lambda **kw: real_client(transport=httpx.MockTransport(reply), **kw))
    news.main()
    assert len(hits) == 1


def _hnrss_newest_xml():
    return """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Hacker News: Newest</title>
<item><title>Test Post Alpha</title><link>https://example.com/alpha</link>
<comments>https://news.ycombinator.com/item?id=50758977</comments>
<pubDate>Fri, 04 Dec 2026 10:29:00 +0000</pubDate>
<description>Points: 1 # Comments: 0</description></item>
<item><title>No Link Post</title><comments>https://news.ycombinator.com/item?id=1</comments>
<pubDate>Fri, 04 Dec 2026 10:28:44 +0000</pubDate><description>x</description></item>
</channel></rss>"""


def test_hnrss_newest_parses_article_urls_and_timestamps():
    src = {"id": "rss-hackernews-newest",
           "config": {"feedUrl": "https://hnrss.org/newest?count=30"}}
    transport = response_transport(src["config"]["feedUrl"],
                                   lambda: httpx.Response(200, text=_hnrss_newest_xml()))
    rows = news.parse_rss(src, httpx.Client(transport=transport))
    assert [(r["url"], r["created_at"]) for r in rows] == [
        ("https://example.com/alpha", "2026-12-04 10:29:00"),
    ]


def _jin10_config():
    return {"url": "https://flash-api.jin10.com/get_flash_list?channel=-8200&vip=1",
            "mode": "json_api",
            "headers": {"referer": "https://www.jin10.com/"},
            "itemsPath": "data",
            "titlePaths": ["data.title", "data.content"],
            "summaryPaths": ["data.content"],
            "publishedAtPath": "time",
            "publishedAtUtcOffset": "+08:00",
            "externalIdPath": "id",
            "urlTemplate": "https://flash.jin10.com/detail/{raw:id}",
            "ingestNoiseFilter": {"dropMarkers": ["该内容仅为VIP用户提供",
                                                 "升级至最新版本解锁"]}}


def test_jin10_flash_parses_and_drops_vip_placeholders():
    src = {"id": "jin10-flash", "name": "T", "kind": "json_list",
           "config": _jin10_config()}
    payload = {"data": [
        {"id": "C1", "time": "2026-12-04 10:00:00",
         "data": {"title": "央行开展5000亿元MLF操作", "content": "详情：利率持平。"}},
        {"id": "V1", "time": "2026-12-04 09:59:00",
         "data": {"title": "该内容仅为VIP用户提供", "content": "升级至最新版本解锁"}},
    ]}
    transport = response_transport(src["config"]["url"],
                                   lambda: httpx.Response(200, json=payload))
    rows = news.parse_json(src, httpx.Client(transport=transport))
    assert len(rows) == 1
    assert (rows[0]["url"], rows[0]["title"], rows[0]["created_at"]) == (
        "https://flash.jin10.com/detail/C1", "央行开展5000亿元MLF操作",
        "2026-12-04 10:00:00")


def test_newsnow_36kr_uses_item_urls_and_ms_dates():
    src = {"id": "cn-36kr-hot", "name": "T", "kind": "json_list",
           "config": {"url": "https://newsnow.world/api/s?id=36kr",
                      "mode": "json_api",
                      "itemsPath": "items",
                      "titlePaths": ["title"],
                      "publishedAtPath": "extra.date",
                      "publishedAtUnit": "epoch_ms",
                      "externalIdPath": "id",
                      "urlTemplate": "{raw:url}"}}
    payload = {"status": "success", "items": [
        {"url": "https://www.36kr.com/newsflashes/4097920445662213",
         "title": "热门中概股美股盘前普跌", "id": "/newsflashes/4097920445662213",
         "extra": {"date": 1796389713201}},
        {"url": "https://www.36kr.com/newsflashes/4097820141657249",
         "title": "", "id": "/newsflashes/4097820141657249",
         "extra": {"date": 1796386113210}},
    ]}
    transport = response_transport(src["config"]["url"],
                                   lambda: httpx.Response(200, json=payload))
    rows = news.parse_json(src, httpx.Client(transport=transport))
    assert [(r["url"], r["title"], r["created_at"]) for r in rows] == [
        ("https://www.36kr.com/newsflashes/4097920445662213",
         "热门中概股美股盘前普跌", "2026-12-04 21:08"),
        ("https://www.36kr.com/newsflashes/4097820141657249",
         "", "2026-12-04 20:08"),
    ]

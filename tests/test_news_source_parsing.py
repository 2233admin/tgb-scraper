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

from nmd_runtime.acquisition_cache import recent, replay

import news


TENCENT = "cn-tencent-724"
FASTBULL = "cn-fastbull-news"
QQ_ARTICLE = "https://view.inews.qq.com/a/20261201A05QW800"
FAST_ARTICLE = "https://www.fastbull.com/cn/news-detail/4387900_1"


@pytest.fixture
def catalog():
    sources = json.loads((news.ROOT / "sources.json").read_text(encoding="utf-8"))["sources"]
    ids = {src["id"] for src in news.EXTRA}
    return {src["id"]: src for src in sources if src["id"] not in ids} | {
        src["id"]: src for src in news.EXTRA
    }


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
    assert health() == ("ok", 5)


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


def test_nested_raw_template_resolves_two_dotted_rows():
    source = {
        "id": "nested",
        "config": {
            "url": "https://example.invalid/list",
            "titlePaths": ["data.title"],
            "summaryTemplate": "{raw:data.summary}|{raw:seq}",
            "urlTemplate": "{raw:data.url}",
            "publishedAtPath": "published",
        },
    }
    items = [
        {
            "data": {
                "title": "标题一",
                "summary": "摘要一",
                "url": "https://example.invalid/a",
            },
            "seq": 0,
            "published": "2026-12-14 10:00",
        },
        {
            "data": {
                "title": "标题二",
                "summary": "摘要二",
                "url": "https://example.invalid/b",
            },
            "seq": 7,
            "published": "2026-12-14 10:01",
        },
    ]
    rows = news.map_items(source, items)
    assert [r["url"] for r in rows] == [
        "https://example.invalid/a",
        "https://example.invalid/b",
    ]
    assert all("{raw:" not in r["url"] for r in rows)
    assert [(r["title"], r["text"]) for r in rows] == [
        ("标题一", "摘要一|0"),
        ("标题二", "摘要二|7"),
    ]
    assert rows[0]["code"] != rows[1]["code"]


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


EMPTY_FEED = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<rss version="2.0"><channel><title>t</title></channel></rss>'
)


def test_legacy_quiet_source_receives_one_round_exclusive(tmp_path, monkeypatch):
    hits = []
    feed = "https://example.invalid/feed"
    source = {"id": "quiet-rss", "name": "Q", "kind": "rss", "config": {"feedUrl": feed}}
    (tmp_path / "sources.json").write_text(json.dumps({"sources": [source]}), encoding="utf-8")
    monkeypatch.setattr(news, "ROOT", tmp_path)
    monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json")
    monkeypatch.setattr(news, "EXTRA", [])
    monkeypatch.setattr(sys, "argv", ["news.py"])
    news.HEALTH.parent.mkdir(exist_ok=True)
    news.HEALTH.write_text(json.dumps({"quiet-rss": {"state": "ok", "quiet": 3}}))
    url = "https://example.invalid/unique"
    single = f'<rss version="2.0"><channel><item><title>Exclusive</title><link>{url}</link></item></channel></rss>'.encode()

    def reply(request):
        hits.append(1)
        return httpx.Response(200, content=single if len(hits) == 1 else EMPTY_FEED)

    real_client = httpx.Client
    monkeypatch.setattr(news.httpx, "Client",
                        lambda **kw: real_client(transport=httpx.MockTransport(reply), **kw))
    for number in range(1, 8):
        news.main()
        assert len(hits) == number
        assert [r['url'] for r in stored_rows(news.HEALTH.parent)] == [url]
    receipt = json.loads(news.HEALTH.read_text())["quiet-rss"]
    assert receipt['outcome'] == 'empty' and receipt['fail'] == 0


def test_missing_json_list_is_not_reported_as_an_empty_source(isolated_news):
    url = 'https://example.invalid/list'
    source = {'id': 'drift', 'kind': 'json_list', 'config': {'url': url, 'itemsPath': 'data.items'}}
    data = isolated_news(source, response_transport(url, lambda: httpx.Response(200, json={'other': []})))
    news.main()
    result = json.loads((data / 'health.json').read_text())['drift']
    assert result['outcome'] == 'error' and result['reason'] == 'missing configured JSON list'


WIRE_A = {'title': 'A', 'url': 'https://fixture.invalid/a'}
WIRE_B = {'title': 'B', 'url': 'https://fixture.invalid/b'}


def window_script(name, items):
    return '<script>window.' + name + '=' + json.dumps({'newsData': items}) + ';</script>'


def run_snapshot_argv(monkeypatch, argv, sources):
    monkeypatch.setattr(news, "load_sources", lambda: list(sources))
    monkeypatch.setattr(sys, "argv", ["news.py"] + argv)
    news.main()


def test_snapshot_tier_fetches_without_touching_state(isolated_news, catalog, capsys, monkeypatch):
    ticker = catalog["mkt-okx-btc-ticker"]
    payload = {"code": "0", "data": [{
        "instId": "BTC-USDT-SWAP", "last": "42666", "bidPx": "42665.9",
        "askPx": "42666", "vol24h": "19392727.23", "high24h": "45850",
        "low24h": "42558.9", "ts": "1797438797536",
    }]}
    transport = response_transport(
        ticker["config"]["url"], lambda: httpx.Response(200, json=payload),
    )
    data_dir = isolated_news(ticker, transport)
    run_snapshot_argv(monkeypatch, ["--snapshot", "official"], [ticker])
    out = json.loads(capsys.readouterr().out)
    assert len(out) == 1 and out[0]["source"] == "mkt-okx-btc-ticker" and out[0]["ok"]
    assert out[0]["tier"] == "official"
    assert out[0]["rows"][0]["text"].startswith("last=42666")
    # 快照不落 parquet、不记 seen、不写 health。
    assert list(data_dir.rglob("*.parquet")) == []
    state = data_dir / "state.db"
    if state.exists():
        with closing(sqlite3.connect(state)) as db:
            assert db.execute("SELECT COUNT(*) FROM seen").fetchone()[0] == 0
    assert not (data_dir / "health.json").exists()


def test_snapshot_unknown_selector_exits(isolated_news, catalog, monkeypatch):
    ticker = catalog["mkt-okx-btc-ticker"]
    transport = response_transport(
        ticker["config"]["url"], lambda: httpx.Response(200, json={"code": "0", "data": []}),
    )
    isolated_news(ticker, transport)
    with pytest.raises(SystemExit):
        run_snapshot_argv(monkeypatch, ["--snapshot", "no-such-source"], [ticker])


def test_snapshot_source_error_is_reported_not_raised(isolated_news, catalog, capsys, monkeypatch):
    ticker = catalog["mkt-okx-btc-ticker"]
    transport = response_transport(
        ticker["config"]["url"], lambda: httpx.Response(503, text="busy"),
    )
    isolated_news(ticker, transport)
    run_snapshot_argv(monkeypatch, ["--snapshot", "mkt-okx-btc-ticker"], [ticker])
    out = json.loads(capsys.readouterr().out)
    assert out[0]["ok"] is False and "503" in out[0]["error"]


def test_snapshot_rejects_mutually_exclusive_flags(isolated_news, catalog, monkeypatch):
    ticker = catalog["mkt-okx-btc-ticker"]
    transport = response_transport(
        ticker["config"]["url"], lambda: httpx.Response(200, json={"code": "0", "data": []}),
    )
    isolated_news(ticker, transport)
    with pytest.raises(SystemExit):
        run_snapshot_argv(monkeypatch, ["--snapshot", "official", "--reset", "news"], [ticker])


@pytest.mark.parametrize('sid,payload,expected', [
    ('sina-finance-roll', [WIRE_B], None),
    ('sina-finance-roll', {'result': {'data': [WIRE_A]}, 'other': [WIRE_B]}, ['A']),
    ('sina-finance-roll', {'result': {'data': []}, 'other': [WIRE_B]}, []),
    ('sina-finance-roll', '<script>var unrelated=' + json.dumps([WIRE_B]) + ';</script>', None),
    ('cn-ifeng-finance', window_script('promos', [WIRE_B]) + window_script('allData', []), []),
    ('cn-ifeng-finance', window_script('promos', [WIRE_B]) + window_script('allData', [WIRE_A]), ['A']),
    ('cn-ifeng-finance', window_script('notallData', [WIRE_B]), None),
    ('cn-ifeng-finance', '<script>window.promos={"newsData":[{"title":"B"}]};'
                         'window.allData={"newsData":[{"title":"A","url":"https://fixture.invalid/a"}]};</script>', ['A']),
    ('cn-ifeng-finance', '<script>window.allData={"newsData":[{"title":"B"}]};'
                         'window.allData={"newsData":[]};</script>', None),
    ('cn-aibase-news', '<script>{"noninitialArticles":[{"Id":2,"title":"B"}]}</script>', None),
    ('cn-aibase-news', '<script>{"initialArticles":[]}</script>', []),
    ('cn-aibase-news', '<script>{"initialArticles":[{"Id":1,"title":"A"}]}</script>', ['A']),
    ('cn-aibase-news', '<script>var page={"props":{"initialArticles":[{"Id":1,"title":"A"}]}};</script>', ['A']),
    ('cn-aibase-news', '<script>var page={"ad":"initialArticles", "related":[{"title":"B"}]};</script>', None),
    ('cn-xueqiu-hot', [{'id': 2, 'original_status': {'title': 'B'}}], None),
    ('cn-xueqiu-hot', {'wrong': []}, None),
    ('cn-xueqiu-hot', {'items': []}, []),
    ('cn-xueqiu-hot', {'items': [{'id': 1, 'original_status': {'title': 'A'}}]}, ['A']),
    ('oc-eastmoney-kuaixun', {'ok': False, 'data': [WIRE_B]}, None),
    ('oc-eastmoney-kuaixun', {'ok': True, 'data': {}}, None),
    ('oc-eastmoney-kuaixun', {'data': [WIRE_A]}, ['A']),
    ('oc-eastmoney-kuaixun', {'ok': True, 'data': []}, []),
    ('cn-v2ex-topics', [WIRE_A], ['A']),
    ('cn-v2ex-topics', {'ads': [WIRE_B], 'promos': []}, None),
])
def test_only_registered_list_is_credited(sid, payload, expected, catalog, isolated_news, monkeypatch):
    source = (catalog | {s['id']: s for s in news.EXTRA})[sid]
    url = source['config'].get('url')
    def reply(request):
        assert url and str(request.url) == url
        return httpx.Response(200, text=payload) if isinstance(payload, str) else httpx.Response(200, json=payload)
    data = isolated_news(source, httpx.MockTransport(reply))
    if source['kind'] == 'cdp_json':
        monkeypatch.setattr('nmd_runtime.browser_fetch.fetch_json', lambda *_: json.dumps(payload))
    elif source['kind'] == 'opencli':
        monkeypatch.setattr(news, 'run_opencli', lambda *_args, **_kw: SimpleNamespace(
            returncode=0, stdout=json.dumps(payload).encode(), stderr=b''))
    news.main()
    health = json.loads((data / 'health.json').read_text())[sid]
    db = data / 'acquisition-cache.sqlite3'
    batch, = recent(db, 'news:' + sid)
    rows = replay(db, batch['id'])['rows']
    if expected is None:
        assert (batch['outcome'], health['outcome'], rows, health['last_success_at']) == ('error', 'error', None, None)
    else:
        assert [r['title'] for r in rows] == expected
        assert (batch['outcome'], health['outcome']) == (('captured', 'updated') if expected else ('empty', 'empty'))
    assert [r['title'] for r in stored_rows(data)] == (expected or [])


WIRE_TICKER = {"code": "0", "data": [{
    "instId": "BTC-USDT-SWAP", "last": "42666", "bidPx": "42665.9",
    "askPx": "42666", "vol24h": "19392727.23", "high24h": "45850",
    "low24h": "42558.9", "ts": "1797438797536",
}]}


def test_interval_gate_defers_recent_success(isolated_news, catalog, capsys, monkeypatch):
    ticker = catalog["mkt-okx-btc-ticker"]
    transport = response_transport(
        ticker["config"]["url"], lambda: httpx.Response(200, json=WIRE_TICKER),
    )
    data = isolated_news(ticker, transport)
    news.main()
    h = json.loads((data / "health.json").read_text())
    h[ticker["id"]]["last_success_at"] = h[ticker["id"]]["last_success_at"] - 60
    (data / "health.json").write_text(json.dumps(h), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["news.py"])
    capsys.readouterr()
    news.main()
    assert "deferred mkt-okx-btc-ticker (interval=5m)" in capsys.readouterr().out


def test_interval_gate_exempts_explicit_source(isolated_news, catalog, capsys, monkeypatch):
    ticker = catalog["mkt-okx-btc-ticker"]
    transport = response_transport(
        ticker["config"]["url"], lambda: httpx.Response(200, json=WIRE_TICKER),
    )
    data = isolated_news(ticker, transport)
    news.main()
    h = json.loads((data / "health.json").read_text())
    h[ticker["id"]]["last_success_at"] = h[ticker["id"]]["last_success_at"] - 60
    (data / "health.json").write_text(json.dumps(h), encoding="utf-8")
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["news.py", "--source", ticker["id"]])
    news.main()
    out = capsys.readouterr().out
    assert "deferred" not in out and "mkt-okx-btc-ticker" in out


def test_tier_filter_selects_only_tier_sources(isolated_news, catalog, capsys, monkeypatch):
    ticker = catalog["mkt-okx-btc-ticker"]
    margin = catalog["mkt-em-margin-600519"]
    seen_urls = []
    def reply(request):
        seen_urls.append(str(request.url))
        if "okx.com" in str(request.url):
            return httpx.Response(200, json=WIRE_TICKER)
        return httpx.Response(200, json={"result": {"data": []}})
    data = isolated_news(ticker, httpx.MockTransport(reply))
    monkeypatch.setattr(news, "load_sources", lambda: [ticker, margin])
    monkeypatch.setattr(sys, "argv", ["news.py", "--tier", "official"])
    news.main()
    out = capsys.readouterr().out
    assert "mkt-okx-btc-ticker" in out
    assert "mkt-em-margin-600519" not in out.split("完成")[0]
    assert all("eastmoney" not in u for u in seen_urls)


def test_interval_gate_ignores_non_int_and_missing(isolated_news, capsys, monkeypatch):
    plain = {
        "id": "plain-source", "name": "无间隔源", "kind": "json_list",
        "interval_minutes": "30",
        "config": {"url": "https://fixture.invalid/api", "itemsPath": "data",
                    "titlePaths": ["title"], "urlTemplate": "{raw:url}"},
    }
    transport = response_transport(
        plain["config"]["url"], lambda: httpx.Response(200, json={"data": [WIRE_A]}),
    )
    data = isolated_news(plain, transport)
    news.main()
    h = json.loads((data / "health.json").read_text())
    h[plain["id"]]["last_success_at"] = h[plain["id"]]["last_success_at"] - 1
    (data / "health.json").write_text(json.dumps(h), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["news.py"])
    capsys.readouterr()
    news.main()
    out = capsys.readouterr().out
    assert "deferred plain-source" not in out

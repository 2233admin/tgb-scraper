import json
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pyarrow.parquet as pq
import pytest

import news


@pytest.fixture
def collector(tmp_path, monkeypatch):
    source = {"id": "test-source", "kind": "web_list", "config": {"itemSelector": "li"}}
    (tmp_path / "sources.json").write_text(
        json.dumps({"sources": [source]}), encoding="utf-8"
    )
    monkeypatch.setattr(news, "ROOT", tmp_path)
    monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json")
    monkeypatch.setattr(news, "EXTRA", [])
    monkeypatch.setattr(sys, "argv", ["news.py", "--source", "test-source"])
    rows = []
    monkeypatch.setattr(news, "parse_web", lambda src, client: rows)
    return tmp_path, rows


def test_gelonghui_items_without_routes_keep_distinct_article_ids():
    source = next(
        item
        for item in json.loads((news.ROOT / "sources.json").read_text(encoding="utf-8"))[
            "sources"
        ]
        if item["id"] == "cn-gelonghui-live"
    )
    first = {"id": 2786357, "title": "First", "createTimestamp": 1796039053}
    second = {"id": 2786356, "title": "Second", "createTimestamp": 1796039053}
    a, b, replay = news.map_items(
        source, [first, second, {**first, "route": "https://www.gelonghui.com/live/2786357"}]
    )
    assert a["url"] == "https://www.gelonghui.com/live/2786357"
    assert b["code"] != a["code"]
    assert replay["code"] == a["code"]


def item(url):
    return news.row(
        "test-source", url, "title", "article text", "2026-11-26 12:00", "html"
    )


def test_failed_parquet_write_can_be_retried(collector, monkeypatch):
    root, rows = collector
    rows.append(item("https://example.com/a"))
    with monkeypatch.context() as m:

        def fail_write(table, path, **kwargs):
            path.write_bytes(b"incomplete")
            raise OSError("simulated write failure")

        m.setattr(news.pq, "write_table", fail_write)
        with pytest.raises(OSError, match="simulated write failure"):
            news.main()
    with sqlite3.connect(root / "data" / "state.db") as db:
        assert db.execute("SELECT count(*) FROM seen").fetchone()[0] == 0
    assert not list((root / "data" / "parquet").rglob("*.parquet"))
    assert not list((root / "data" / "parquet").rglob("*.tmp"))
    news.main()
    files = list((root / "data" / "parquet").rglob("*.parquet"))
    assert len(files) == 1
    assert (
        pq.ParquetFile(files[0]).read().to_pylist()[0]["url"] == "https://example.com/a"
    )


def test_no_new_articles_still_caches_the_ordered_batch(collector):
    from acquisition_cache import replay, recent
    root, rows = collector
    a,b = item('https://example.com/a'),item('https://example.com/b')
    b['text'] = 'regional weather warning'
    rows[:] = [a,b]
    news.main()
    rows[:] = [b,a,b]
    news.main()
    db = root/'data/acquisition-cache.sqlite3'
    latest, previous = recent(db,'news:test-source')
    assert [r['url'] for r in replay(db,latest['id'])['rows']] == [b['url'],a['url'],b['url']]
    assert [r['url'] for r in replay(db,previous['id'])['rows']] == [a['url'],b['url']]
    assert len(list((root/'data/parquet').rglob('*.parquet'))) == 1


def test_two_batches_in_same_second_do_not_overwrite(collector, monkeypatch):
    root, rows = collector
    monkeypatch.setattr(news.time, "strftime", lambda *args: "20261126-120000")
    rows.append(item("https://example.com/a"))
    news.main()
    rows[:] = [item("https://example.com/b")]
    news.main()
    files = list((root / "data" / "parquet").rglob("*.parquet"))
    assert len(files) == 2
    assert {pq.ParquetFile(p).read().to_pylist()[0]["url"] for p in files} == {
        "https://example.com/a",
        "https://example.com/b",
    }


def test_http_source_is_persisted_once(tmp_path, monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'<ul><li><a href="/a">News title</a><time>2026-11-26 12:00</time></li></ul>'
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        source = {
            "id": "local",
            "kind": "web_list",
            "config": {
                "url": url,
                "itemSelector": "li",
                "linkSelector": "a",
                "publishedAtSelector": "time",
            },
        }
        (tmp_path / "sources.json").write_text(
            json.dumps({"sources": [source]}), encoding="utf-8"
        )
        monkeypatch.setattr(news, "ROOT", tmp_path)
        monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json")
        monkeypatch.setattr(news, "EXTRA", [])
        monkeypatch.setattr(sys, "argv", ["news.py", "--source", "local"])
        news.main()
        news.main()
        files = list((tmp_path / "data" / "parquet").rglob("*.parquet"))
        assert len(files) == 1
        row = pq.ParquetFile(files[0]).read().to_pylist()[0]
        assert (row["url"], row["title"], row["created_at"]) == (
            url + "a",
            "News title",
            "2026-11-26 12:00",
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_csrc_official_news_source_matches_current_public_list():
    source = next(
        item
        for item in json.loads(
            (news.ROOT / "sources.json").read_text(encoding="utf-8")
        )["sources"]
        if item["id"] == "cn-csrc-news"
    )
    html = """<ul id="list" class="list mt10"><li><span></span>
      <a href="//www.csrc.gov.cn/csrc/c100028/c7673674/content.shtml"
         title="中国证监会传达学习贯彻国务院常务会议精神">
        中国证监会传达学习贯彻国务院常务会议精神</a>
      <span class="date">2026-11-27</span></li></ul>"""

    rows = news.parse_web_html(source, html)

    assert source["config"]["url"] == (
        "https://www.csrc.gov.cn/csrc/c100028/common_xq_list.shtml?tab=02"
    )
    assert len(rows) == 1
    assert rows[0]["title"] == "中国证监会传达学习贯彻国务院常务会议精神"
    assert rows[0]["url"] == (
        "https://www.csrc.gov.cn/csrc/c100028/c7673674/content.shtml"
    )
    assert rows[0]["created_at"] == "2026-11-27"


def test_http_web_list_source_uses_configured_html_parser(tmp_path, monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = (
                '<ul id="list"><li><a href="/csrc/c100028/c1/content.shtml">'
                'Notice</a><span class="date">2026-11-27</span></li></ul>'
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        source = {
            "id": "cn-csrc-news",
            "kind": "web_list",
            "config": {
                "url": url,
                "itemSelector": "#list > li",
                "linkSelector": "a[href]",
                "publishedAtSelector": "span.date",
            },
        }
        (tmp_path / "sources.json").write_text(
            json.dumps({"sources": [source]}), encoding="utf-8"
        )
        monkeypatch.setattr(news, "ROOT", tmp_path)
        monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json")
        monkeypatch.setattr(news, "EXTRA", [])
        monkeypatch.setattr(sys, "argv", ["news.py", "--source", "cn-csrc-news"])

        news.main()

        files = list((tmp_path / "data" / "parquet").rglob("*.parquet"))
        assert len(files) == 1
        row = pq.ParquetFile(files[0]).read().to_pylist()[0]
        assert row["url"] == url + "csrc/c100028/c1/content.shtml"
        assert row["title"] == "Notice"
        assert row["created_at"] == "2026-11-27"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_opencli_html_source_parses_only_allowed_articles(monkeypatch):
    import subprocess

    source = {
        "id": "cn-csrc-news",
        "kind": "web_list",
        "config": {
            "url": "https://www.csrc.gov.cn/csrc/c100028/common_xq_list.shtml?tab=02",
            "via": "opencli",
            "itemSelector": "#list > li",
            "allowUrlPrefixes": ["https://www.csrc.gov.cn/csrc/c100028/"],
        },
    }
    markdown = """- [Official title](https://www.csrc.gov.cn/csrc/c100028/c1/content.shtml "Official title")2026-11-27
- [Other section](https://www.csrc.gov.cn/csrc/c106311/c2/content.shtml "Other section")2026-11-27"""

    def run(args, **kwargs):
        assert args[1:3] == ["web", "read"]
        assert "--site-session" in args and "ephemeral" in args
        return subprocess.CompletedProcess(args, 0, markdown, "")

    monkeypatch.setattr(subprocess, "run", run)
    rows = news.parse_web(source, client=None)

    assert [(row["title"], row["url"], row["created_at"]) for row in rows] == [
        (
            "Official title",
            "https://www.csrc.gov.cn/csrc/c100028/c1/content.shtml",
            "2026-11-27",
        )
    ]


def test_sse_exchange_notices_use_first_party_page_and_url_allowlist(monkeypatch):
    import subprocess

    source = next(
        item
        for item in json.loads(
            (news.ROOT / "sources.json").read_text(encoding="utf-8")
        )["sources"]
        if item["id"] == "cn-sse-exchange-notices"
    )
    markdown = """2026-11-27 [SSE notice](https://www.sse.com.cn/disclosure/announcement/general/c/c_20261127_1.shtml "SSE notice")
2026-11-27 [Other page](https://www.sse.com.cn/home/other.shtml "Other page")"""

    def run(args, **kwargs):
        assert args[1:3] == ["web", "read"]
        return subprocess.CompletedProcess(args, 0, markdown, "")

    monkeypatch.setattr(subprocess, "run", run)
    rows = news.parse_web(source, client=None)

    assert source["config"]["url"] == (
        "https://www.sse.com.cn/disclosure/announcement/general/index.shtml"
    )
    assert [(item["title"], item["created_at"]) for item in rows] == [
        ("SSE notice", "2026-11-27")
    ]


def test_cfa_public_notice_api_maps_public_notice_records(monkeypatch):
    source = {
        "id": "cn-cfachina-announcements",
        "kind": "json_list",
        "config": {
            "url": "https://www.cfachina.org/qx-search/api/wcmSearch/searchDocsByProgram?pageNo=1&pageSize=15&keyword=&programName=%E5%8D%8F%E4%BC%9A%E5%85%AC%E5%91%8A",
            "itemsPath": "data.dataList",
            "titlePaths": ["docTitle"],
            "publishedAtPath": "docRelTime",
            "urlTemplate": "https://www.cfachina.org{raw:docPubUrl}",
        },
    }

    class Response:
        headers = {"content-type": "application/json"}

        def raise_for_status(self):
            pass

        def json(self):
            return {
                "errcode": 0,
                "data": {
                    "dataList": [
                        {
                            "docTitle": "关于发布指引的通知",
                            "docRelTime": "2026-11-11",
                            "docPubUrl": "/aboutassociation/associationannouncement/202611/t20261111_91818.html",
                        }
                    ]
                },
            }

    class Client:
        def get(self, url, **kwargs):
            assert "programName=%E5%8D%8F%E4%BC%9A%E5%85%AC%E5%91%8A" in url
            return Response()

    rows = news.parse_json(source, Client())

    assert len(rows) == 1
    assert rows[0]["title"] == "关于发布指引的通知"
    assert rows[0]["created_at"] == "2026-11-11"
    assert rows[0]["url"] == (
        "https://www.cfachina.org/aboutassociation/associationannouncement/202611/t20261111_91818.html"
    )


def test_szse_official_news_uses_its_first_party_route(monkeypatch):
    import subprocess

    source = next(
        item
        for item in json.loads(
            (news.ROOT / "sources.json").read_text(encoding="utf-8")
        )["sources"]
        if item["id"] == "cn-szse-official-news"
    )
    markdown = """- [SZSE news](https://www.szse.cn/www/aboutus/trends/news/t20261123_623994.html "SZSE news")2026-11-23"""

    def run(args, **kwargs):
        assert args[1:3] == ["web", "read"]
        return subprocess.CompletedProcess(args, 0, markdown, "")

    monkeypatch.setattr(subprocess, "run", run)
    rows = news.parse_web(source, client=None)

    assert source["config"]["url"] == "https://www.szse.cn/www/aboutus/trends/news/"
    assert len(rows) == 1
    assert rows[0]["title"] == "SZSE news"
    assert rows[0]["created_at"] == "2026-11-23"

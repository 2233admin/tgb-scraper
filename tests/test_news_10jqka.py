import hashlib
import shutil
import sqlite3
import sys
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import httpx
import pyarrow.parquet as pq

import news


def test_10jqka_persists_only_link_verified_publication_times(tmp_path, monkeypatch):
    source = "cn-10jqka-news"
    listing = "https://news.10jqka.com.cn/gdxw_list/index.shtml"
    cases = [
        ("http://field.10jqka.com.cn/20261202/c682429015.shtml", "机器人报告发布",
         "<span>12月02日 05:00</span>", "南京发布新报告", "2026-12-02 05:00"),
        ("https://stock.10jqka.com.cn/hks/20261201/c682425194.shtml", "12月22日召开股东大会",
         "<span>12月01日 20:36</span>", "12月22日 09:00 开会", "2026-12-01 20:36"),
        ("https://news.10jqka.com.cn/20261202/c682429016.shtml", "企业披露投票安排",
         "", "12月02日 09:00 召开会议", ""),
        ("https://news.10jqka.com.cn/20251231/c682429017.shtml", "去年最后一条公告",
         "<span>12月31日 23:59</span>", "", "2025-12-31 23:59"),
        ("https://news.10jqka.com.cn/20260101/c682429018.shtml", "新年第一条公告",
         "<span>01月01日 00:01</span>", "", "2026-01-01 00:01"),
        ("https://news.10jqka.com.cn/20260101/c682429019.shtml", "链接与列表日期冲突",
         "<span>12月31日 23:59</span>", "", ""),
        ("https://news.10jqka.com.cn/20260229/c682429020.shtml", "无效闰日",
         "<span>02月29日 03:30</span>", "", ""),
        ("https://news.10jqka.com.cn/20261202/c682429021.shtml", "无效钟点",
         "<span>12月02日 24:00</span>", "", ""),
        ("https://news.10jqka.com.cn/c682429022.shtml?d=/20261202/c1.shtml", "只有查询串带日期",
         "<span>12月02日 05:00</span>", "", ""),
        ("https://example.org/20261202/c682429023.shtml", "外站链接",
         "<span>12月02日 05:00</span>", "", ""),
        ("https://news.10jqka.com.cn/20261202/c682429024.shtml", "12月02日 10:00",
         "", "", ""),
        ("https://news.10jqka.com.cn/20261202/c682429025.shtml", "同一卡片有两个发稿钟点",
         "<span>12月02日 05:00</span><span>12月02日 06:00</span>", "", ""),
        ("https://news.10jqka.com.cn/20261202/c682429026.shtml", "今天更新的市场报告",
         "<span>今天</span>", "", ""),
    ]
    cards = []
    for url, title, published, summary, _ in cases:
        label = f"<span>{title}</span>" if title == "12月02日 10:00" else title
        cards.append(f'<li><span class="arc-title"><a href="{url}">{label}</a>{published}</span>'
                     f'<a class="arc-cont" href="{url}">{summary}</a></li>')
    page = ('<div class="list-con"><ul>' + ''.join(cards) + '</ul></div>').encode()

    class ListHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(page)

    shutil.copyfile(news.ROOT / "sources.json", tmp_path / "sources.json")
    monkeypatch.setattr(news, "ROOT", tmp_path)
    monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json")
    monkeypatch.setattr(sys, "argv", ["news.py", "--source", source])
    requests = []
    handle_request = httpx.HTTPTransport.handle_request
    with ThreadingHTTPServer(("127.0.0.1", 0), ListHandler) as server, httpx.HTTPTransport() as local:
        def route_to_fixture(transport, request):
            requests.append(str(request.url))
            assert str(request.url) == listing
            request.url = httpx.URL(f"http://127.0.0.1:{server.server_port}{request.url.path}")
            return handle_request(local, request)

        monkeypatch.setattr(httpx.HTTPTransport, "handle_request", route_to_fixture)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            news.main()
            news.main()
        finally:
            server.shutdown()
            thread.join()

    assert requests == [listing, listing]
    expected = {url: (title, ts) for url, title, _, _, ts in cases}
    parts = sorted((tmp_path / "data" / "parquet").rglob("*.parquet"))
    with closing(sqlite3.connect(tmp_path / "data" / "state.db")) as db:
        assert set(db.execute("SELECT code, floor, board FROM seen")) == {
            (hashlib.sha1(url.encode()).hexdigest()[:12], 1, source) for url in expected
        }
    rows = []
    for part in parts:
        part_rows = pq.ParquetFile(part).read().to_pylist()
        for r in part_rows:
            expected_month = r["created_at"][:7] if r["created_at"] else "unknown"
            assert part.parent.name == expected_month
        rows.extend(part_rows)
    assert {r["url"]: (r["title"], r["created_at"]) for r in rows} == expected
    assert {r["url"]: (r["board"], r["text"], r["source"]) for r in rows} == {
        url: (source, title, "html") for url, (title, _) in expected.items()
    }
    assert sorted(part.parent.name for part in parts) == ["2025-12", "2026-01", "2026-12", "unknown"]

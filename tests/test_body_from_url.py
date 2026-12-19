"""README bodyFromUrl 语义：无摘要条目抓文章页，失败时闭合、不丢行。"""
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pyarrow.parquet as pq
import pytest

import news

FEED = "https://huggingface.co/blog/feed.xml"
ARTICLE = "https://huggingface.co/blog/test-article-alpha"
TITLE = "Test Article Alpha"
PUBDATE = "Wed, 02 Dec 2026 09:01:18 +0000"


def feed_xml():
    return ("""<?xml version="1.0" encoding="UTF-8"?>"""
            """<rss version="2.0"><channel><title>t</title>"""
            """<link>https://huggingface.co/blog</link>"""
            f"""<item><title>{TITLE}</title><link>{ARTICLE}</link>"""
            f"""<pubDate>{PUBDATE}</pubDate><guid>{ARTICLE}</guid></item>"""
            """</channel></rss>""").encode()


def article_html(heading=TITLE, containers=1):
    inner = "".join(
        """<div class="blog-content"><p>First paragraph of the confirmed body.</p>"""
        """<p>Second paragraph carries the verified fact.</p></div>"""
        for _ in range(containers))
    return (f"""<html><head><title>{heading}</title></head><body>"""
            f"""<nav>Site navigation chrome</nav><h1>{heading}</h1>{inner}"""
            """<footer>Footer chrome</footer></body></html>""").encode()


@pytest.fixture
def replay(tmp_path, monkeypatch):
    catalog = Path(__file__).parent.parent / "sources.json"
    (tmp_path / catalog.name).write_bytes(catalog.read_bytes())
    monkeypatch.setattr(news, "ROOT", tmp_path)
    monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json", raising=False)
    client_class = httpx.Client

    def run(reply):
        monkeypatch.setattr(sys, "argv", ["news.py", "--source", "hf-blog"])
        transport = httpx.MockTransport(reply)
        monkeypatch.setattr(news.httpx, "Client", lambda **kw: client_class(transport=transport, **kw))
        news.main()

    def raw():
        found = []
        for part in (tmp_path / "data" / "parquet").rglob("*.parquet"):
            with pq.ParquetFile(part) as file:
                found.extend(file.read().to_pylist())
        return found

    return SimpleNamespace(run=run, raw=raw)


def reply_for(article_status=200, article_bytes=None, heading=TITLE, containers=1):
    body = article_bytes if article_bytes is not None else article_html(heading, containers)

    def reply(request):
        url = str(request.url)
        if url == FEED:
            return httpx.Response(200, content=feed_xml(),
                                  headers={"content-type": "application/rss+xml"})
        if url == ARTICLE:
            return httpx.Response(article_status, content=body,
                                  headers={"content-type": "text/html; charset=utf-8"})
        pytest.fail(f"unexpected request: {url}")

    return reply


def test_body_from_url_fills_unique_container(replay):
    replay.run(reply_for())
    rows = replay.raw()
    assert len(rows) == 1
    assert "First paragraph of the confirmed body." in rows[0]["text"]
    assert "Second paragraph carries the verified fact." in rows[0]["text"]
    assert "Site navigation chrome" not in rows[0]["text"]
    assert rows[0]["body_complete"] is True


def test_body_from_url_rejects_title_mismatch(replay):
    replay.run(reply_for(heading="Unrelated Market Recap"))
    rows = replay.raw()
    assert len(rows) == 1
    assert rows[0]["text"] == ""
    assert not rows[0].get("body_complete")


def test_body_from_url_rejects_ambiguous_container(replay):
    replay.run(reply_for(containers=2))
    rows = replay.raw()
    assert len(rows) == 1
    assert rows[0]["text"] == ""
    assert not rows[0].get("body_complete")


def test_body_from_url_rejects_http_error(replay):
    replay.run(reply_for(article_status=404, article_bytes=b"nope"))
    rows = replay.raw()
    assert len(rows) == 1
    assert rows[0]["text"] == ""
    assert not rows[0].get("body_complete")

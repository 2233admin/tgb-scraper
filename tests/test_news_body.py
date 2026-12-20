"""Gitea #3: RSS detail-body fetching must not truncate, mix chrome, or accept errors."""
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import httpx
import pyarrow.parquet as pq
import pytest

import news
import nmd_runtime.prepare as prepare

FIXTURES = Path(__file__).parents[1] / "tests" / "fixtures"
HF_FEED = "https://huggingface.co/blog/feed.xml"
HF_URL = "https://huggingface.co/blog/huggingface/state-of-os-hf-fall-2026"
ECB_FEED = "https://www.ecb.europa.eu/rss/press.html"
ECB_URL = ("https://www.ecb.europa.eu//press/key/date/2026/html/"
           "ecb.sp261130~d2ee564cfe.en.html")
HF_LATE_FACT = "6,500 in September"
ECB_SPEECH = "It is a pleasure and an honour to return to this Committee"


@pytest.fixture
def replay(tmp_path, monkeypatch):
    catalog = Path(__file__).parents[1] / "sources.json"
    (tmp_path / catalog.name).write_bytes(catalog.read_bytes())
    monkeypatch.setattr(news, "ROOT", tmp_path)
    monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json", raising=False)
    client_class = httpx.Client

    def run(source, reply):
        monkeypatch.setattr(sys, "argv", ["news.py", "--source", source])
        transport = httpx.MockTransport(reply)
        monkeypatch.setattr(news.httpx, "Client", lambda **kw: client_class(transport=transport, **kw))
        news.main()

    def rows(folder):
        found = []
        for part in (tmp_path / "data" / folder).rglob("*.parquet"):
            with pq.ParquetFile(part) as file:
                found.extend(file.read().to_pylist())
        return found

    def train():
        monkeypatch.setattr(prepare, "SRC", tmp_path / "data" / "parquet")
        monkeypatch.setattr(prepare, "CNINFO", tmp_path / "data" / "staging" / "cninfo", raising=False)
        monkeypatch.setattr(prepare, "DST", tmp_path / "data" / "prepared")
        monkeypatch.setattr(prepare, "STATE", tmp_path / "data" / "prep_state.db")
        monkeypatch.setattr(sys, "argv", ["prepare.py"])
        prepare.main()

    return SimpleNamespace(run=run, raw=lambda: rows("parquet"),
                            prepared=lambda: rows("prepared"), train=train)


def feed_reply(feed_bytes, article_bytes, article_status=200, article_type="text/html; charset=utf-8"):
    def reply(request):
        url = str(request.url)
        if url in (HF_FEED, ECB_FEED):
            return httpx.Response(200, content=feed_bytes,
                                  headers={"content-type": "application/rss+xml"})
        if url in (HF_URL, ECB_URL):
            return httpx.Response(article_status, content=article_bytes,
                                  headers={"content-type": article_type})
        pytest.fail(f"unexpected request: {url}")

    return reply


def test_hf_detail_body_keeps_late_fact_and_drops_chrome(replay):
    feed = (FIXTURES / "rss-body-hf.xml").read_bytes()
    article = (FIXTURES / "hf-article-body.html").read_bytes()
    replay.run("hf-blog", feed_reply(feed, article))

    rows = replay.raw()
    assert len(rows) == 1
    text = rows[0]["text"]
    assert HF_LATE_FACT in text
    assert "Back to Articles" not in text
    assert len(text) > 3000
    assert rows[0]["body_complete"] is True
    assert rows[0]["url"] == HF_URL
    assert rows[0]["title"] == "State of Open Source on Hugging Face: Fall 2026"
    assert rows[0]["created_at"] == "2026-11-30 22:15:02"

    replay.train()
    trained = replay.prepared()
    assert len(trained) == 1
    assert HF_LATE_FACT in trained[0]["text"]


def test_ecb_detail_body_drops_navigation_and_footer(replay):
    feed = (FIXTURES / "rss-body-ecb.xml").read_bytes()
    article = (FIXTURES / "ecb-article-body.html").read_bytes()
    replay.run("rss-ecb-press", feed_reply(feed, article))

    rows = replay.raw()
    assert len(rows) == 1
    text = rows[0]["text"]
    assert ECB_SPEECH in text
    assert "Our monetary policy strategy" not in text
    assert "Reproduction is permitted" not in text
    assert "Introductory statement in three charts" not in text
    assert len(text) > 3000
    assert rows[0]["url"] == ECB_URL

    replay.train()
    trained = replay.prepared()
    assert len(trained) == 1
    assert ECB_SPEECH in trained[0]["text"]


def test_failed_detail_keeps_no_error_text_and_recovers_without_reset(replay):
    feed = (FIXTURES / "rss-body-ecb.xml").read_bytes()
    article = (FIXTURES / "ecb-article-body.html").read_bytes()
    status = {"code": 404}

    def reply(request):
        url = str(request.url)
        if url == ECB_FEED:
            return httpx.Response(200, content=feed,
                                  headers={"content-type": "application/rss+xml"})
        if url == ECB_URL:
            if status["code"] == 404:
                return httpx.Response(404, content=b"<html><body><p>Article not found</p></body></html>",
                                      headers={"content-type": "text/html"})
            return httpx.Response(200, content=article,
                                  headers={"content-type": "text/html; charset=utf-8"})
        pytest.fail(f"unexpected request: {url}")

    replay.run("rss-ecb-press", reply)
    failed = replay.raw()
    assert len(failed) == 1
    assert failed[0]["text"] == ""
    assert "Article not found" not in failed[0]["text"]
    assert not failed[0].get("body_complete")
    replay.train()
    assert replay.prepared() == []

    status["code"] = 200
    replay.run("rss-ecb-press", reply)
    recovered = replay.raw()
    assert len(recovered) == 2
    bodies = [row for row in recovered if row["text"]]
    assert len(bodies) == 1
    assert ECB_SPEECH in bodies[0]["text"]
    replay.train()
    trained = replay.prepared()
    assert len(trained) == 1
    assert ECB_SPEECH in trained[0]["text"]

    replay.run("rss-ecb-press", reply)
    assert len(replay.raw()) == 2


def test_detail_page_for_another_article_is_rejected(replay):
    feed = (FIXTURES / "rss-body-ecb.xml").read_bytes().replace(
        b"Hearing of the Committee on Economic and Monetary Affairs of the European Parliament",
        b"A Different Speech About Fiscal Policy")
    article = (FIXTURES / "ecb-article-body.html").read_bytes()
    replay.run("rss-ecb-press", feed_reply(feed, article))

    rows = replay.raw()
    assert len(rows) == 1
    assert rows[0]["text"] == ""
    assert not rows[0].get("body_complete")


def test_entry_with_summary_never_requests_the_detail_page(replay):
    feed = (FIXTURES / "rss-body-ecb.xml").read_bytes().replace(
        b"<pubDate>", b"<description>Publisher supplied summary.</description><pubDate>")
    article = (FIXTURES / "ecb-article-body.html").read_bytes()

    def reply(request):
        url = str(request.url)
        if url == ECB_FEED:
            return httpx.Response(200, content=feed,
                                  headers={"content-type": "application/rss+xml"})
        pytest.fail(f"detail page must not be requested: {url}")

    replay.run("rss-ecb-press", reply)
    rows = replay.raw()
    assert len(rows) == 1
    assert "Publisher supplied summary." in rows[0]["text"]
    assert ECB_SPEECH not in rows[0]["text"]
    assert not rows[0].get("body_complete")

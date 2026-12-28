"""Regression tests for D1 (RSS feedUrl dedup cache), D2 (per-row month bucketing), and D8 (ID/key hygiene)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import jin10.backfill as jin10_backfill
import jin10.mcp_poll as jin10_mcp_poll
import news
from nmd_runtime.scrape import open_state

ROOT = Path(__file__).resolve().parent.parent

SAMPLE_RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>NBS</title>
<item>
  <title>CPI Release</title>
  <link>https://www.stats.gov.cn/sj/zxfb/202612/t20261228_1.html</link>
  <description>Headline summary</description>
  <pubDate>Mon, 28 Dec 2026 01:30:00 +0000</pubDate>
</item>
</channel></rss>
"""


def test_d1_rss_feed_cache_deduplicates_concurrent_same_url():
    calls = 0
    lock = threading.Lock()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        with lock:
            calls += 1
        time.sleep(0.03)
        return httpx.Response(200, content=SAMPLE_RSS, headers={"content-type": "application/xml"})

    url = "https://www.stats.gov.cn/sj/zxfb/rss.xml"
    src_a = {"id": "cn-nbs-release", "kind": "rss", "config": {"feedUrl": url}}
    src_b = {"id": "cn-zgtj", "kind": "rss", "config": {"feedUrl": url}}
    cache = news.RssFeedCache()

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(news.parse_rss, src_a, client, None, None, cache)
            f2 = pool.submit(news.parse_rss, src_b, client, None, None, cache)
            rows_a, rows_b = f1.result(), f2.result()

    assert calls == 1
    assert len(rows_a) == 1 and rows_a[0]["board"] == "cn-nbs-release"
    assert len(rows_b) == 1 and rows_b[0]["board"] == "cn-zgtj"


def test_d1_rss_feed_cache_does_not_poison_failures():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, text="busy")
        return httpx.Response(200, content=SAMPLE_RSS, headers={"content-type": "application/xml"})

    src = {"id": "cn-nbs-release", "kind": "rss", "config": {"feedUrl": "https://example.invalid/rss.xml"}}
    cache = news.RssFeedCache()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            news.parse_rss(src, client, feed_cache=cache)
        rows = news.parse_rss(src, client, feed_cache=cache)
    assert attempts == 2
    assert len(rows) == 1


def test_d2_month_bucket_validation():
    assert news.news_month_bucket({"created_at": "2026-11-30 23:59:59"}) == "2026-11"
    assert news.news_month_bucket({"created_at": "2026-12-01T00:00:01+00:00"}) == "2026-12"
    assert news.news_month_bucket({"created_at": "2026-13-01"}) == "unknown"
    assert news.news_month_bucket({"created_at": ""}) == "unknown"
    assert news.news_month_bucket({}) == "unknown"


def test_d2_publish_versioned_news_splits_cross_month_and_recovers_created_at(tmp_path):
    db = open_state(tmp_path / "state.db")
    outdir = tmp_path / "parquet" / "board=news"
    sid = "cn-test-versioned"

    def make_row(url: str, title: str, ts: str):
        r = news.row(sid, url, title, title, ts, "rss")
        r["body_complete"] = False
        r["code"] = news.version_code(r)
        r["_vcode"] = r["code"]
        return r

    rows = [
        make_row("https://example.invalid/nov", "Nov item", "2026-11-30 23:58:00"),
        make_row("https://example.invalid/dec", "Dec item", "2026-12-01 00:02:00"),
        make_row("https://example.invalid/unk", "Undated item", ""),
    ]
    last_part = news.publish_versioned_news(db, outdir, sid, list(rows))
    assert last_part is not None
    assert db.execute("SELECT COUNT(*) FROM pending_news_parts").fetchone()[0] == 0

    for month, expected_url in [
        ("2026-11", "https://example.invalid/nov"),
        ("2026-12", "https://example.invalid/dec"),
        ("unknown", "https://example.invalid/unk"),
    ]:
        parts = list((outdir / month).glob("part-*.parquet"))
        assert len(parts) == 1, f"expected 1 part in {month}, got {parts}"
        read_rows = pq.read_table(parts[0]).to_pylist()
        assert [r["url"] for r in read_rows] == [expected_url]

    # Simulate a crash after placing a pending part and verify recover_versioned_news restores created_at.
    crash_row = make_row("https://example.invalid/crash", "Crash item", "2026-12-15 10:00:00")
    rel = f"2026-12/part-20261215-100000-{sid}-{'a' * 32}.parquet"
    crash_part = outdir / rel
    crash_part.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist([crash_row], schema=news.NEWS_SCHEMA), crash_part)
    db.execute("INSERT OR REPLACE INTO pending_news_parts VALUES (?, ?)", (sid, rel))
    db.commit()

    news.recover_versioned_news(db, outdir, sid)
    rec = db.execute(
        "SELECT created_at FROM versioned_urls WHERE board=? AND url=?",
        (sid, "https://example.invalid/crash"),
    ).fetchone()
    assert rec == ("2026-12-15 10:00:00",)
    db.close()


def test_d2_jin10_backfill_ingest_splits_cross_month(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    db = open_state(data / "state.db")
    src = {
        "id": "jin10-flash",
        "kind": "json_list",
        "config": {
            "url": "https://flash-api.jin10.com/get_flash_list",
            "titlePaths": ["data.title"],
            "summaryPaths": ["data.content"],
            "publishedAtPath": "time",
            "publishedAtUtcOffset": "+08:00",
            "externalIdPath": "id",
            "urlTemplate": "https://flash.jin10.com/detail/{raw:id}",
        },
    }
    items = {
        "1001": {"id": "1001", "time": "2026-11-30 23:59:50", "data": {"title": "Nov", "content": "Nov body"}},
        "1002": {"id": "1002", "time": "2026-12-01 00:00:10", "data": {"title": "Dec", "content": "Dec body"}},
    }
    evidence = {
        "1001": ("ops/ref1.json", "2026-12-01T00:05:00+00:00"),
        "1002": ("ops/ref1.json", "2026-12-01T00:05:00+00:00"),
    }
    res = jin10_backfill.ingest(data, db, src, items, ["1001", "1002"], "batch1", evidence, replayed=True)
    assert len(res["parts"]) == 2
    assert any("parquet/board=news/2026-11/" in p for p in res["parts"])
    assert any("parquet/board=news/2026-12/" in p for p in res["parts"])
    for rel in res["parts"]:
        month = Path(rel).parent.name
        rows = pq.read_table(data / rel).to_pylist()
        assert len(rows) == 1
        assert rows[0]["created_at"].startswith(month)
    db.close()


def test_d2_jin10_mcp_publish_splits_cross_month(tmp_path):
    db = open_state(tmp_path / "data" / "state.db")
    rows = [
        jin10_mcp_poll.flash_row(
            {"url": "https://flash.jin10.com/detail/2001", "title": "Nov", "content": "Nov flash", "time": "2026-11-30 23:59:00"},
            "2026-11-30T15:59:05+00:00",
            42,
        ),
        jin10_mcp_poll.flash_row(
            {"url": "https://flash.jin10.com/detail/2002", "title": "Dec", "content": "Dec flash", "time": "2026-12-01 00:01:00"},
            "2026-11-30T16:01:05+00:00",
            42,
        ),
    ]
    with db:
        written, _ = jin10_mcp_poll.publish(db, tmp_path, rows, "jin10_mcp:list_flash:42", run_id=None, regular=False)
    assert written == 2
    nov_part = tmp_path / "data/parquet/board=news/2026-11/part-mcp-42-jin10-flash.parquet"
    dec_part = tmp_path / "data/parquet/board=news/2026-12/part-mcp-42-jin10-flash.parquet"
    assert nov_part.is_file() and dec_part.is_file()
    assert [r["url"] for r in pq.read_table(nov_part).to_pylist()] == ["https://flash.jin10.com/detail/2001"]
    assert [r["url"] for r in pq.read_table(dec_part).to_pylist()] == ["https://flash.jin10.com/detail/2002"]
    db.close()


def test_d8_thinktank_candidate_and_classification_json_hygiene():
    candidates = json.loads((ROOT / "config/candidates/candidates_thinktank.json").read_text(encoding="utf-8"))
    cand_ids = {c["id"]: c for c in candidates}
    assert "cn-ccporg" not in cand_ids
    assert "cn-ccporg-officials" in cand_ids
    assert cand_ids["cn-ccporg-officials"]["url"] == "https://ccporg.org/"

    sources = {s["id"]: s for s in json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))["sources"]}
    assert sources["cn-ccporg"]["config"]["url"] == "https://www.cicpa.org.cn/"

    def reject_dups(pairs):
        seen_keys = set()
        out = {}
        for k, v in pairs:
            assert k not in seen_keys, f"Duplicate JSON key: {k}"
            seen_keys.add(k)
            out[k] = v
        return out

    cls = json.loads((ROOT / "catalog/classification.json").read_text(encoding="utf-8"), object_pairs_hook=reject_dups)
    assert "mkt-ust-curve" in cls["types"]["统计发布"]["news"]
    assert "cn-nbs-release" in cls["types"]["统计发布"]["news"]

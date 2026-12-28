"""Offline fixture tests for L4 policy and corporate filing sources (NDRC, MIIT, CNINFO)."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

import news
import newsroom.gen_sources as gen_sources
from newsroom.temporal import publication

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _source(sid: str) -> dict:
    sources = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))["sources"]
    return next(s for s in sources if s["id"] == sid)


def test_temporal_accepts_slash_dates_and_rejects_mixed_separators():
    ok = publication("2026/12/25", field="span", kind="html", offset="+08:00")
    assert ok["published_at"] == "2026-12-25"
    assert ok["published_at_precision"] == "day"
    assert ok["published_timezone"] == "+08:00"
    assert ok["timestamp_confidence"] == "mapped"
    assert ok["published_at_raw"] == '"2026/12/25"'

    bad = publication("2026-12/25", field="span", kind="html", offset="+08:00")
    assert bad["published_at"] is None
    assert bad["timestamp_confidence"] == "unresolved"


def test_ndrc_fixture_parses_canonical_dates_and_titles():
    src = _source("cn-ndrc-news")
    assert src["config"].get("publishedAtSelector") == "span"
    html = (FIXTURES / "ndrc-xwdt.html").read_text(encoding="utf-8")
    rows = news.parse_web_html(src, html)
    assert len(rows) >= 8
    for r in rows:
        assert r["url"].startswith("https://www.ndrc.gov.cn/")
        assert r["published_at"] is not None
        assert r["published_at_precision"] == "day"
        assert r["published_timezone"] == "+08:00"
        assert r["timestamp_confidence"] == "mapped"
        assert r["created_at"] == r["published_at"]
        assert not r["title"].endswith(("...", "…"))


def test_ndrc_web_html_title_attr_fallback_and_allow_url_prefixes():
    src = _source("cn-ndrc-news")
    sample = """
    <div class="news"><ul class="u-list">
      <li><a href="./xwfb/202612/t20261224_1.html" title="关于2026年12月24日国内成品油价格调整的完整通知">关于2026年12月24日国内成品油价格...</a><span>2026/12/25</span></li>
      <li><a href="https://evil.example/offsite.html" title="Offsite">Offsite</a><span>2026/12/25</span></li>
    </ul></div>
    """
    rows = news.parse_web_html(src, sample)
    assert len(rows) == 1
    assert rows[0]["title"] == "关于2026年12月24日国内成品油价格调整的完整通知"
    assert rows[0]["published_at"] == "2026-12-25"
    assert rows[0]["created_at"] == "2026-12-25"


def test_miit_fixture_and_error_guards():
    src = _source("cn-miit-sjdt")
    assert src["config"].get("allowUrlPrefixes") == ["https://www.miit.gov.cn/"]
    assert gen_sources.route(src) == "HTTP JSON"

    raw = (FIXTURES / "miit-sjdt.json").read_bytes()
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, content=raw, headers={"content-type": "application/json"})
        )
    ) as client:
        rows = news.parse_miit(src, client)
    assert len(rows) >= 10
    for r in rows:
        assert r["url"].startswith("https://www.miit.gov.cn/")
        assert r["published_at"] is not None
        assert r["published_timezone"] == "+08:00"
        assert r["timestamp_confidence"] == "mapped"

    # WAF HTML -> NonJson
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, text="<html>WAF</html>", headers={"content-type": "text/html"})
        )
    ) as client:
        with pytest.raises(news.NonJson):
            news.parse_miit(src, client)

    # API success=false -> ValueError
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"success": False, "message": "err"})
        )
    ) as client:
        with pytest.raises(ValueError, match="MIIT"):
            news.parse_miit(src, client)

    # All items outside allowUrlPrefixes -> CapabilityGap
    offsite_payload = {"success": True, "data": {"html": '<ul><li class="cf"><a class="fl" href="https://other.invalid/a.html">T</a><span class="fr">2026-12-28</span></li></ul>'}}
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=offsite_payload))
    ) as client:
        with pytest.raises(news.CapabilityGap):
            news.parse_miit(src, client)


def test_cninfo_fixture_form_and_sanitization():
    src = _source("cn-cninfo-latest")
    cfg = src["config"]
    assert "stockCode" not in cfg["bodyForm"]
    assert cfg["bodyForm"]["stock"] == ""
    for key in ("category", "trade", "seDate"):
        assert key in cfg["bodyForm"]
    assert cfg["headers"].get("X-Requested-With") == "XMLHttpRequest"

    raw = (FIXTURES / "cninfo-latest.json").read_bytes()
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, content=raw, headers={"content-type": "application/json"})
        )
    ) as client:
        rows = news.parse_json(src, client)
    assert len(rows) >= 1
    first = rows[0]
    assert first["uid"] != ""
    assert first["uid"] in first["text"]
    assert first["url"].startswith("https://static.cninfo.com.cn/")
    assert first["published_at"] is not None
    assert first["timestamp_confidence"] == "mapped"

    # Test <em> stripping and blank adjunctUrl guard
    synthetic = [
        {
            "announcementId": "999001",
            "secCode": "600519",
            "secName": "贵州茅台",
            "announcementTitle": "关于<em>2026</em>年分红方案的公告",
            "announcementTime": 1798473600000,
            "adjunctUrl": "",
        }
    ]
    mapped = news.map_items(src, synthetic)
    assert mapped[0]["title"] == "关于2026年分红方案的公告"
    assert mapped[0]["uid"] == "600519"
    assert mapped[0]["text"] == "600519 贵州茅台"
    assert mapped[0]["url"] == ""
    assert mapped[0]["_origin_key"] == "id:999001"


def test_l4_sources_classified_in_china_and_sources_md():
    cls = json.loads((ROOT / "catalog/classification.json").read_text(encoding="utf-8"))
    for sid in ("cn-ndrc-news", "cn-miit-sjdt", "cn-cninfo-latest"):
        assert sid in cls["regions"]["中国大陆"]["news"]
        assert sid in cls["markets"]["china"]["news"]
        assert sid in cls["types"]["公告与政策"]["news"]

    md = (ROOT / "docs/SOURCES.md").read_text(encoding="utf-8")
    china_sec = md.split("## 国内\n", 1)[1].split("\n## ", 1)[0]
    unknown_sec = md.split("## 待核对\n", 1)[1]
    for sid in ("cn-ndrc-news", "cn-miit-sjdt", "cn-cninfo-latest"):
        assert f"`{sid}`" in china_sec
        assert f"`{sid}`" not in unknown_sec

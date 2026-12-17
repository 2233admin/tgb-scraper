import json
import subprocess

import pytest

import news


@pytest.fixture
def sources():
    return {s["id"]: s for s in json.loads(
        (news.ROOT / "sources.json").read_text(encoding="utf-8")
    )["sources"]}


@pytest.mark.parametrize("sid,item,expected", [
    ("cn-cankaoxiaoxi", {"data": {"url": "https://example.test/a", "title": "t",
                                "description": "d"}}, "https://example.test/a"),
    ("cn-gelonghui-news", {"data": {"link": "https://example.test/b", "title": "t"}},
     "https://example.test/b"),
    ("cn-simuwang-news", {"article_id": 123, "article_title": "t"},
     "https://www.simuwang.com/news/123.html"),
    ("cn-xueqiu-hot", {"original_status": {"id": 456, "user_id": 789, "title": "t"}},
     "https://xueqiu.com/789/456"),
])
def test_map_items_expands_source_templates(sources, sid, item, expected):
    result, = news.map_items(sources[sid], [item])
    assert result["url"] == expected


def test_extra_xueqiu_template():
    src = next(s for s in news.EXTRA if s["id"] == "cn-xueqiu-hot")
    result, = news.map_items(src, [{"id": 123, "original_status": {"id": 123, "title": "t"}}])
    assert result["url"] == "https://xueqiu.com/statuses/123"


def test_distinct_items_keep_distinct_urls_and_codes(sources):
    rows = news.map_items(sources["cn-cankaoxiaoxi"], [
        {"data": {"url": f"https://example.test/{suffix}", "title": "t"}}
        for suffix in ("a", "b")
    ])
    assert {r["url"] for r in rows} == {"https://example.test/a", "https://example.test/b"}
    assert len({r["code"] for r in rows}) == 2


@pytest.mark.parametrize("template", ["{raw:data.url}", "{article_id}"])
@pytest.mark.parametrize("item", [{}, {"data": None}, {"data": {"url": None}}])
def test_missing_template_paths_are_empty(template, item):
    src = {"id": "test", "config": {"url": "https://example.test/fallback",
                                    "urlTemplate": f"https://example.test/{template}"}}
    result, = news.map_items(src, [item])
    assert result["url"] == "https://example.test/"


def test_summary_template_resolves_flat_and_nested_fields():
    src = {"id": "test", "config": {"url": "https://example.test/a",
                                    "summaryTemplate": "{raw:name}: {raw:data.description}"}}
    result, = news.map_items(src, [{"name": "n", "data": {"description": "d"}}])
    assert result["text"] == "n: d"


def test_opencli_expands_paths_and_missing_fields(monkeypatch):
    def run(*args, **kwargs):
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps({"data": [
            {"title": "t", "data": {"user": "alice"}, "article_id": 123},
        ]}).encode(), stderr=b"")

    monkeypatch.setattr(subprocess, "run", run)
    src = {"id": "test", "config": {"argv": [], "urlTemplate":
           "https://example.test/{raw:data.user}/{article_id}/{raw:missing.path}"}}
    result, = news.parse_opencli(src)
    assert result["url"] == "https://example.test/alice/123/"

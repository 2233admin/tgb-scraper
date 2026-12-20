import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from history.local_news_search import Query, search


def test_query_keeps_context_and_supports_nonfinancial_topics():
    assert Query("春季花展").match("市民春季观赏城区大型花展")
    assert Query("春季花展").match("花展将在春季举办")
    assert not Query("春季花展").match("春季" + ("甲" * 100) + "花展")
    assert Query("冬季 社区").match("社区将在冬季供暖")
    with pytest.raises(ValueError):
        Query("   ")


def test_source_editions_and_corrections_are_not_merged(tmp_path):
    folder = tmp_path / "parquet/board=news/unknown"
    folder.mkdir(parents=True)
    row = dict(
        board="a",
        code="abc",
        title="春季花展开展",
        url="https://a.test/news/1",
        text="",
        created_at="12:30",
    )
    rows = [
        row,
        row,
        row | {"text": "现已闭展"},
        row | {"board": "b"},
        row | {"published_at": "2026-05-19", "published_at_precision": "day"},
    ]
    pq.write_table(
        pa.Table.from_pylist(
            rows, schema=pa.schema([(k, pa.string()) for k in rows[-1]])
        ),
        folder / "test.parquet",
    )
    result = search(tmp_path, "春季花展")
    assert result["matching_rows"] == 5 and result["count"] == 4
    copy = next(x for x in result["hits"] if len(x["observations"]) == 2)
    assert copy["published_at"] is None and copy["material"] == "title"
    assert copy["observations"][0]["locator"].endswith("#row0=0") and copy[
        "observations"
    ][1]["locator"].endswith("#row0=1")
    assert {r["source"] for r in result["hits"]} == {"news:a", "news:b"}


def test_citation_is_not_a_literal_match_or_a_second_outlet(tmp_path):
    folder = tmp_path / "parquet/board=news/unknown"
    folder.mkdir(parents=True)
    rows = [
        dict(
            board="water",
            title="本年度压咸补淡启动",
            url="https://example.test/water",
            code="1",
        )
    ]
    pq.write_table(pa.Table.from_pylist(rows), folder / "batch.parquet")
    daily = tmp_path / "daily"
    daily.mkdir()
    (daily / "morning-news-test.md").write_text(
        "1. **流域补水启动。** [参考](https://example.test/water)\n", encoding="utf-8"
    )
    result = search(tmp_path, "流域补水")
    (hit,) = result["hits"]
    assert (
        hit["match"] == "citation"
        and hit["source"] == "news:water"
        and hit["material"] == "title"
    )
    assert hit["cited_by"][0]["locator"] == "daily/morning-news-test.md#line1=1"


def test_jin10_display_titles_keep_distinct_raw_versions(tmp_path):
    folder = tmp_path / "parquet/board=news"
    folder.mkdir(parents=True)
    rows = [
        dict(
            board="jin10-flash",
            code="same",
            title=t,
            url="https://flash.jin10.com/detail/1",
            text="",
        )
        for t in (
            '<b>白银</b><span class="red">上涨</span><br/>1 &lt; 2',
            "白银上涨 1 < 2",
        )
    ]
    pq.write_table(pa.Table.from_pylist(rows), folder / "batch.parquet")
    hits = search(tmp_path, "白银上涨")["hits"]
    assert [h["title"] for h in hits] == ["白银上涨 1 < 2"] * 2
    assert len({h["observations"][0]["material_version"] for h in hits}) == 2

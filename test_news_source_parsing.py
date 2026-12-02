import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import httpx
import pyarrow.parquet as pq
import pytest

import news
import prepare


TENCENT = "cn-tencent-724"
FASTBULL = "cn-fastbull-news"
QQ_ARTICLE = "https://view.inews.qq.com/a/20261201A05QW800"
FAST_ARTICLE = "https://www.fastbull.com/cn/news-detail/4387900_1"


@pytest.fixture
def isolated_news(tmp_path, monkeypatch):
    config = (news.ROOT / "sources.json").read_text(encoding="utf-8")
    (tmp_path / "sources.json").write_text(config, encoding="utf-8")
    sources = {src["id"]: src for src in json.loads(config)["sources"]}
    real_client = httpx.Client

    def configure(sid, response):
        def reply(request):
            assert (request.method, str(request.url)) == ("GET", sources[sid]["config"]["url"])
            return response()

        transport = httpx.MockTransport(reply)
        monkeypatch.setattr(news, "ROOT", tmp_path)
        monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json")
        monkeypatch.setattr(sys, "argv", ["news.py", "--source", sid])
        monkeypatch.setattr(news.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
        return tmp_path / "data"

    return configure


def stored_rows(root):
    rows = []
    for path in (root / "parquet").rglob("*.parquet"):
        with pq.ParquetFile(path) as part:
            rows.extend(part.read().to_pylist())
    return sorted(rows, key=lambda r: (r["url"], r["created_at"]))


@pytest.mark.parametrize(
    "body, expected",
    [
        pytest.param({"content": "<p>央行将政策利率上调至 3.25%</p>"},
                     "央行将政策利率上调至 3.25%", id="usable"),
        pytest.param({}, "利率调整的简短摘要", id="missing"),
        pytest.param({"content": None}, "利率调整的简短摘要", id="null"),
        pytest.param({"content": ""}, "利率调整的简短摘要", id="empty"),
        pytest.param({"content": " \t\n "}, "利率调整的简短摘要", id="whitespace"),
        pytest.param({"content": "<p><br></p>"}, "利率调整的简短摘要", id="tags-only"),
    ],
)
def test_cls_prefers_cleaned_content_in_raw_and_prepared_parquet(
    isolated_news, monkeypatch, body, expected,
):
    item = {"id": 123, "title": "政策利率快讯", "brief": "<b>利率调整的简短摘要</b>",
            "ctime": 1796088134, **body}
    sid = "cn-cls-telegraph"
    root = isolated_news(sid, lambda: httpx.Response(
        200, json={"data": {"roll_data": [item]}},
    ))
    news.main()

    monkeypatch.setattr(sys, "argv", ["prepare.py"])
    monkeypatch.setattr(prepare, "SRC", root / "parquet")
    monkeypatch.setattr(prepare, "DST", root / "prepared")
    monkeypatch.setattr(prepare, "STATE", root / "prep_state.db")
    prepare.main()

    raw, = stored_rows(root)
    part, = prepare.DST.rglob("*.parquet")
    with pq.ParquetFile(part) as parquet:
        prepared, = parquet.read().to_pylist()
    assert (raw["url"], raw["title"], raw["board"], raw["source"]) == (
        "https://www.cls.cn/detail/123", "政策利率快讯", sid, "json",
    )
    assert prepared["code"] == raw["code"]
    assert (raw["text"], prepared["text"]) == (expected, expected)


def tencent_response(*tabs):
    return httpx.Response(200, json={"data": {"tabs": [{"articleList": tab} for tab in tabs]}})


def fast_card(path, clock="", summary=""):
    return (f'<a class="trending_type" href="{path}"><h4 class="title">标题 11:59</h4>'
            f'{summary}<span class="new_time" {clock}>12:12</span></a>')


def fast_response(cards):
    return httpx.Response(200, text="<main>" + "".join(cards) + "</main>")


def test_tencent_persists_nested_links_list_credit_and_wall_time(isolated_news):
    first = {"title": "快讯标题", "desc": "<b>市场摘要</b>", "link_info": {"url": QQ_ARTICLE},
             "media_info": {"chl_name": "财联社"}, "publish_time": "2026-12-01 09:47:08.1234"}
    second = "https://view.inews.qq.com/a/second"
    third = "https://view.inews.qq.com/a/third"
    root = isolated_news(TENCENT, lambda: tencent_response(
        [first, {"title": "只有标题", "link_info": {"url": second},
                 "publish_time": "2026-02-30 09:00:00", "update_time": "2026-12-01 09:45:13"}],
        [first, {**first, "link_info": {"url": third}},
         *({"title": "非文章", "link_info": {"url": url}} for url in (
             None, "{raw:link_info.url}", "https://view.inews.qq.com/a/",
             "https://view.inews.qq.com.evil.invalid/a/item",
         ))],
    ))
    news.main()
    news.main()
    assert [(r["url"], r["title"], r["author"], r["created_at"], r["text"])
            for r in stored_rows(root)] == [
        (QQ_ARTICLE, "快讯标题", "财联社", "2026-12-01 09:47:08.1234", "市场摘要"),
        (second, "只有标题", "", "", ""),
        (third, "快讯标题", "财联社", "2026-12-01 09:47:08.1234", "市场摘要"),
    ]
    assert json.loads((root / "health.json").read_text(encoding="utf-8"))[TENCENT]["empty"] == 0


def test_fastbull_accepts_article_routes_and_does_not_invent_time_or_summary(isolated_news):
    cards = [
        fast_card("/cn/news-detail/4387900_1", 'data-date="1796088134078"', '<p class="brief">真实摘要</p>'),
        fast_card("/cn/newsdetail/2", 'data-date="12:10"', '<p class="brief">  </p>'),
        fast_card("/cn/newsdetail/3"),
        fast_card("/cn/newsdetail/"),
        fast_card("//other.invalid/cn/newsdetail/4"),
        fast_card("http://[bad"),
        fast_card("/cn/newsdetail/embedded space"),
        fast_card(""),
    ]
    root = isolated_news(FASTBULL, lambda: fast_response(cards))
    news.main()
    assert [(r["url"], r["title"], r["author"], r["created_at"], r["text"])
            for r in stored_rows(root)] == [
        (FAST_ARTICLE, "标题 11:59", "", "2026-12-01T01:22:14.078+00:00", "真实摘要"),
        ("https://www.fastbull.com/cn/newsdetail/2", "标题 11:59", "", "", ""),
        ("https://www.fastbull.com/cn/newsdetail/3", "标题 11:59", "", "", ""),
    ]


def test_fastbull_keeps_same_second_versions_without_rewriting_replays(isolated_news, monkeypatch):
    monkeypatch.setattr(news.time, "strftime", lambda fmt: "20261201-020000")
    versions = [fast_card("/cn/news-detail/4387900_1", f'data-date="{ms}"', '<p class="brief">同一摘要</p>')
                for ms in (1796088134078, 1796088134079, 1796088134080)]
    cards = [versions[0], versions[0], versions[1]]
    root = isolated_news(FASTBULL, lambda: fast_response(cards))
    with closing(news.open_state(root / "state.db")) as db:
        db.execute("INSERT INTO seen VALUES (?, 1, ?)", (news.code_of(FAST_ARTICLE), FASTBULL))
        db.commit()

    news.main()
    cards.append(versions[2])
    news.main()
    news.main()
    rows = stored_rows(root)
    assert [(r["url"], r["created_at"], r["text"]) for r in rows] == [
        (FAST_ARTICLE, f"2026-12-01T01:22:14.{ms}+00:00", "同一摘要") for ms in ("078", "079", "080")
    ]
    with closing(sqlite3.connect(root / "state.db")) as db:
        assert set(db.execute("SELECT code FROM seen WHERE board = ?", (FASTBULL,))) == {
            (code,) for code in [news.code_of(FAST_ARTICLE), *(r["code"] for r in rows)]
        }
    assert json.loads((root / "health.json").read_text(encoding="utf-8"))[FASTBULL]["empty"] == 0
    cards.clear()
    news.main()
    assert json.loads((root / "health.json").read_text(encoding="utf-8"))[FASTBULL]["empty"] == 1


@pytest.mark.parametrize("sid,url", [(TENCENT, QQ_ARTICLE), (FASTBULL, FAST_ARTICLE)])
def test_news_wire_retries_after_interrupted_parquet_write(isolated_news, monkeypatch, sid, url):
    if sid == TENCENT:
        def response():
            return tencent_response([{"title": "标题", "link_info": {"url": url}}])
    else:
        def response():
            return fast_response([fast_card("/cn/news-detail/4387900_1")])

    def fail_after_partial_write(table, path, **kwargs):
        Path(path).write_bytes(b"partial")
        raise OSError("injected Parquet failure")

    root = isolated_news(sid, response)
    with monkeypatch.context() as m:
        m.setattr(pq, "write_table", fail_after_partial_write)
        with pytest.raises(OSError):
            news.main()
    assert not any(path.is_file() for path in (root / "parquet").rglob("*"))
    news.main()
    assert [r["url"] for r in stored_rows(root)] == [url]

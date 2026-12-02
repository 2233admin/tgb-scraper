import json
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from xml.sax.saxutils import escape

import httpx
import pyarrow.parquet as pq
import pytest

import news
import prepare

SEC = "us-sec-edgar-10k"
HKEX = "hk-hkex-regulatory"
SEC_URL = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=10-k"
           "&company=&dateb=&owner=include&start=0&count=40&output=atom")
HKEX_URL = "https://www.hkex.com.hk/Services/RSS-Feeds/regulatory-announcements?sc_lang=en"
FIXTURES = Path(__file__).parent / "tests" / "fixtures"
SEC_UA = "Example Research replay@example.invalid"


@pytest.fixture
def replay(tmp_path, monkeypatch):
    catalog = Path(__file__).with_name("sources.json")
    (tmp_path / catalog.name).write_bytes(catalog.read_bytes())
    monkeypatch.setattr(news, "ROOT", tmp_path)
    monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json", raising=False)
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    client_class = httpx.Client

    def run(source, reply):
        monkeypatch.setattr(sys, "argv", ["news.py"] + (["--source", source] if source else []))
        transport = httpx.MockTransport(reply)
        monkeypatch.setattr(news.httpx, "Client", lambda **kw: client_class(transport=transport, **kw))
        news.main()

    def stored():
        rows = []
        for part in (tmp_path / "data" / "parquet").rglob("*.parquet"):
            with pq.ParquetFile(part) as file:
                rows.extend(file.read().to_pylist())
        with closing(sqlite3.connect(tmp_path / "data" / "state.db")) as db:
            seen = db.execute("SELECT code, board FROM seen").fetchall()
        return {row["url"]: row for row in rows}, seen, len(rows)

    return SimpleNamespace(run=run, stored=stored, data=tmp_path / "data")


def test_sec_real_atom_keeps_index_identity_and_source_update_on_replay(replay, monkeypatch, capsys):
    xml = (FIXTURES / "sec-edgar-10k.atom").read_bytes()
    monkeypatch.setenv("SEC_USER_AGENT", SEC_UA)

    def reply(request):
        assert (request.method, str(request.url), request.headers["User-Agent"]) == ("GET", SEC_URL, SEC_UA)
        return httpx.Response(200, content=xml)

    replay.run(SEC, reply)
    rows, seen, count = replay.stored()
    assert count == 2
    assert [tuple(rows[url][k] for k in ("board", "source", "title", "created_at", "text", "uid")) for url in (
        "https://www.sec.gov/Archives/edgar/data/1967649/000162828026076330/0001628280-26-076330-index.htm",
        "https://www.sec.gov/Archives/edgar/data/1071840/000117184326007802/0001171843-26-007802-index.htm",
    )] == [
        (SEC, "rss", "10-K - Vestis Corp (0001967649) (Filer)", "2026-12-01 12:07:52", "", "0001628280-26-076330"),
        (SEC, "rss", "10-K - SolarWindow Technologies, Inc. (0001071840) (Filer)",
         "2026-12-01 02:02:35", "", "0001171843-26-007802"),
    ]
    assert set(seen) == {(row["code"], SEC) for row in rows.values()}
    # Change one item's link spelling and another's title. Accession identity, not title or URL spelling, decides replay.
    xml = xml.replace(b"-076330-index.htm", b"-076330-index.html").replace(
        b"SolarWindow Technologies, Inc. (0001071840)", b"Vestis Corp (0001967649)",
    )
    replay.run(SEC, reply)
    assert replay.stored() == (rows, seen, count)
    assert f"unchanged {SEC}" in capsys.readouterr().out
    assert json.loads((replay.data / "health.json").read_text())[SEC]["empty"] == 0


def test_sec_identical_titles_with_distinct_accessions_are_not_fuzzy_merged(replay, monkeypatch):
    xml = (FIXTURES / "sec-edgar-10k.atom").read_bytes().replace(
        b"SolarWindow Technologies, Inc. (0001071840)", b"Vestis Corp (0001967649)",
    )
    first = xml[xml.index(b"<entry>"):xml.index(b"</entry>") + len(b"</entry>")]
    duplicate = first.replace(b"Vestis Corp", b"Vestis Corporation").replace(
        b"-076330-index.htm", b"-076330-index.html",
    )
    xml = xml.replace(b"</feed>", duplicate + b"</feed>")
    monkeypatch.setenv("SEC_USER_AGENT", SEC_UA)
    replay.run(SEC, lambda request: httpx.Response(200, content=xml))
    rows, seen, count = replay.stored()
    assert count == len(seen) == 2
    assert {row["uid"] for row in rows.values()} == {"0001628280-26-076330", "0001171843-26-007802"}


@pytest.mark.parametrize("ua", [None, "Mozilla/5.0", "Example Research", "replay@example.invalid"])
def test_sec_refuses_to_run_without_operator_identification(replay, monkeypatch, capsys, ua):
    if ua is not None:
        monkeypatch.setenv("SEC_USER_AGENT", ua)
    with pytest.raises(SystemExit) as exc:
        replay.run(SEC, lambda request: pytest.fail("unidentified SEC request sent"))
    assert exc.value.code == 2
    assert f"unavailable {SEC}" in capsys.readouterr().out
    assert not (replay.data / "health.json").exists()


@pytest.mark.parametrize("status", [403, 429, 302])
def test_sec_http_refusals_are_not_empty_success(replay, monkeypatch, capsys, status):
    monkeypatch.setenv("SEC_USER_AGENT", SEC_UA)

    def reply(request):
        assert str(request.url) == SEC_URL
        return httpx.Response(status, headers={"location": "https://example.invalid/do-not-follow"})

    with pytest.raises(SystemExit) as exc:
        replay.run(SEC, reply)
    assert exc.value.code == 1
    assert f"empty {SEC}" not in capsys.readouterr().out
    assert replay.stored() == ({}, [], 0)


def test_hkex_real_rss_keeps_original_link_title_and_source_date(replay, capsys):
    xml = (FIXTURES / "hkex-regulatory.rss").read_bytes()

    def reply(request):
        assert (request.method, str(request.url)) == ("GET", HKEX_URL)
        return httpx.Response(200, content=xml)

    replay.run(HKEX, reply)
    rows, seen, count = replay.stored()
    url = "https://www.hkex.com.hk/News/Regulatory-Announcements/2026/2611182news?sc_lang=en"
    assert set(rows) == {url}
    row = rows[url]
    assert (row["board"], row["source"], row["created_at"]) == (HKEX, "rss", "2026-11-18 08:27:00")
    assert row["title"] == (
        "Announcement - In relation to the matter of Tianju Dihe (Suzhou) Technology Co., Ltd. "
        "(a joint stock company incorporated in the People’s Republic of China with limited liability) "
        "(Stock Code: 2479) Cancellation of listing"
    )
    assert seen == [(row["code"], HKEX)]
    assert count == 1
    replay.run(HKEX, reply)
    assert replay.stored() == (rows, seen, count)
    assert f"unchanged {HKEX}" in capsys.readouterr().out
    assert json.loads((replay.data / "health.json").read_text())[HKEX]["empty"] == 0


def feed_variants(source):
    if source == SEC:
        xml = (FIXTURES / "sec-edgar-10k.atom").read_bytes()
        first, second = re.findall(rb"<entry>.*?</entry>", xml, re.S)
        bad = second.replace(b"2026-11-30T21:02:35-05:00", b"2026-11-31T21:02:35-05:00")
        follow = second.replace(b"007802", b"007803")
        return xml.replace(second, bad + follow), xml, xml.replace(first, b"").replace(second, bad)
    xml = (FIXTURES / "hkex-regulatory.rss").read_bytes()
    item, = re.findall(rb"<item>.*?</item>", xml, re.S)
    bad = item.replace(b"18 Nov 2026", b"31 Nov 2026")
    follow = item.replace(b"2611182news", b"2611183news")
    return xml.replace(item, follow + bad + follow.replace(b"2611183news", b"2611184news")), xml, xml.replace(item, bad)


@pytest.mark.parametrize("source", [SEC, HKEX])
def test_mixed_feed_publishes_siblings_and_later_correction(replay, monkeypatch, capsys, source):
    mixed, corrected, _ = feed_variants(source)
    monkeypatch.setenv("SEC_USER_AGENT", SEC_UA)

    def run(payload):
        replay.run(source, lambda request: httpx.Response(200, content=payload))

    with pytest.raises(SystemExit) as error:
        run(mixed)
    assert error.value.code == 1
    message = capsys.readouterr().out
    assert f"partial {source}" in message and "kept=2" in message and "rejected=1" in message
    rows, seen, count = replay.stored()
    assert count == len(seen) == 2
    omitted = "007802" if source == SEC else "2611182news"
    assert not any(omitted in url for url in rows)
    run(corrected)
    all_rows, seen, count = replay.stored()
    assert count == len(seen) == 3 and all(url in all_rows for url in rows)
    assert sum(omitted in url for url in all_rows) == 1
    run(corrected)
    assert replay.stored() == (all_rows, seen, count)
    assert f"unchanged {source}" in capsys.readouterr().out


@pytest.mark.parametrize("source", [SEC, HKEX])
@pytest.mark.parametrize("whole_xml", [False, True])
def test_whole_bad_feed_is_failure_not_empty(replay, monkeypatch, capsys, source, whole_xml):
    _, _, invalid_rows = feed_variants(source)
    monkeypatch.setenv("SEC_USER_AGENT", SEC_UA)
    payload = b"<rss><channel><item>" if whole_xml else invalid_rows
    with pytest.raises(SystemExit) as error:
        replay.run(source, lambda request: httpx.Response(200, content=payload))
    assert error.value.code == 1
    message = capsys.readouterr().out
    assert f"fail {source}" in message and f"empty {source}" not in message
    if not whole_xml:
        assert "kept=0" in message and "rejected=1" in message
    assert replay.stored() == ({}, [], 0)


def test_batch_continues_to_other_new_feed_after_partial_result(replay, monkeypatch, capsys):
    mixed, _, _ = feed_variants(SEC)
    hkex = (FIXTURES / "hkex-regulatory.rss").read_bytes()
    catalog = news.ROOT / "sources.json"
    registered = json.loads(catalog.read_text(encoding="utf-8"))["sources"]
    selected = {source["id"]: source for source in registered if source["id"] in {SEC, HKEX}}
    catalog.write_text(json.dumps({"sources": [selected[SEC], selected[HKEX]]}), encoding="utf-8")
    monkeypatch.setattr(news, "EXTRA", [])
    monkeypatch.setenv("SEC_USER_AGENT", SEC_UA)

    def reply(request):
        url = str(request.url)
        assert url in {SEC_URL, HKEX_URL}
        return httpx.Response(200, content=mixed if url == SEC_URL else hkex)

    replay.run(None, reply)
    assert f"partial {SEC}" in capsys.readouterr().out
    rows, seen, count = replay.stored()
    assert count == len(seen) == 3
    assert {row["board"] for row in rows.values()} == {SEC, HKEX}


POLITICS = "cn-chinanews-politics"
IFANR = "rss-ifanr"
IFANR_URL = "https://www.ifanr.com/feed"


def index_rss(*entries):
    return ('<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/" '
            'xmlns:atom="http://www.w3.org/2005/Atom" '
            'xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>'
            '<title>离线订阅</title>' + "".join(entries) + '</channel></rss>').encode()


def index_item(url, date="Wed, 2 Dec 2026 09:01:18 +0000", title="同一标题", extra=""):
    return (f"<item><title>{escape(title)}</title><link>{escape(url)}</link>"
            f"{f'<pubDate>{date}</pubDate>' if date else ''}{extra}"
            "<description>这是一段不能存盘也不能进入训练的订阅摘要。</description>"
            "<content:encoded><![CDATA[这是一段也不能入库的订阅正文。]]></content:encoded></item>")


@pytest.mark.parametrize(("source", "endpoint", "first", "second", "date", "utc"), [
    (POLITICS, "https://www.chinanews.com.cn/rss/china.xml",
     "https://www.chinanews.com.cn/gn/2026/12-02/10740001.shtml",
     "https://www.chinanews.com.cn/gn/2026/12-02/10740002.shtml",
     "Wed, 2 Dec 2026 17:02:52 +0800", "2026-12-02 09:02:52"),
    (IFANR, IFANR_URL, "https://www.ifanr.com/1697001?utm_source=rss&utm_medium=rss&utm_campaign",
     "https://www.ifanr.com/1697002", "Wed, 02 Dec 2026 09:01:18 +0000", "2026-12-02 09:01:18"),
    ("rss-oschina-news", "https://www.oschina.net/news/rss",
     "https://www.oschina.net/news/100001/example-release?from=rss&lang=zh",
     "https://www.oschina.net/news/100002", "Wed, 2 Dec 2026 17:08:12 +0800", "2026-12-02 09:08:12"),
    ("rss-leiphone-industry", "https://www.leiphone.com/feed/categoryRss/name/industrynews",
     "https://www.leiphone.com/category/industrynews/ExampleA01.html?from=rss",
     "https://www.leiphone.com/category/industrynews/ExampleB02.html",
     "Wed, 2 Dec 2026 17:09:32 +0800", "2026-12-02 09:09:32"),
])
def test_domestic_index_versions_are_not_training_rows(replay, monkeypatch, capsys, source, endpoint,
                                                       first, second, date, utc):
    def run(*entries):
        def reply(request):
            assert str(request.url) == endpoint  # No article request.
            return httpx.Response(200, content=index_rss(*entries))
        replay.run(source, reply)

    initial = (index_item(first, date), index_item(second, date))
    run(*initial)
    rows, seen, count = replay.stored()
    assert count == len(seen) == 2
    assert {(r["board"], r["source"], r["url"], r["title"], r["text"], r["created_at"])
            for r in rows.values()} == {(source, "rss", url, "同一标题", "", utc) for url in (first, second)}
    run(*initial)
    assert replay.stored() == (rows, seen, count)
    assert f"unchanged {source}" in capsys.readouterr().out

    run(*initial, index_item(first, date, title="更正标题"))
    assert replay.stored()[2] == 3
    run(*initial, index_item(first, "Wed, 2 Dec 2026 09:03:00 +0000"))
    _, seen, count = replay.stored()
    assert len(seen) == count == 4
    revisions = set()
    for part in (replay.data / "parquet").rglob("*.parquet"):
        with pq.ParquetFile(part) as file:
            revisions.update((r["url"], r["title"], r["created_at"]) for r in file.read().to_pylist())
    assert revisions == {
        (first, "同一标题", utc), (second, "同一标题", utc),
        (first, "更正标题", utc), (first, "同一标题", "2026-12-02 09:03:00"),
    }

    monkeypatch.setattr(prepare, "SRC", replay.data / "parquet")
    monkeypatch.setattr(prepare, "DST", replay.data / "prepared")
    monkeypatch.setattr(prepare, "STATE", replay.data / "prep_state.db")
    monkeypatch.setattr(sys, "argv", ["prepare.py"])
    prepare.main()
    assert not list(prepare.DST.rglob("*.parquet"))
    with closing(sqlite3.connect(prepare.STATE)) as db:
        assert db.execute("SELECT count(*) FROM files").fetchone() == (3,)
        assert db.execute("SELECT count(*) FROM seen").fetchone() == (0,)


def test_domestic_index_mixed_feed_rejects_unverified_metadata_without_reserving_keys(replay, capsys):
    first = "https://www.ifanr.com/1697001"
    later = "https://www.ifanr.com/1697002"
    alternate = ("<dc:date>2026-12-02T09:01:18Z</dc:date>"
                 "<atom:updated>2026-12-02T09:01:18Z</atom:updated>")
    invalid = [
        index_item(later, date="", extra=alternate),
        index_item(later, date="Wed, 2 Dec 2026 09:01 +0000"),
        index_item(later, date="Wed, 31 Nov 2026 09:01:18 +0000"),
        index_item(later, date="Wed, 2 Dec 2026 09:01:18 +0060"),
        index_item(later, extra="<pubDate>Wed, 2 Dec 2026 09:02:18 +0000</pubDate>"),
        index_item(later, title="  "),
        index_item("", extra=f"<guid>{later}</guid>"),
        *(index_item(url) for url in (
            "http://www.ifanr.com/1697002", "https://www.ifanr.com/?from=rss", "/1697002",
            "https://www.ifanr.com/1697 002", "https://www.ifanr.com/category/news",
            "https://www.ifanr.com@elsewhere.invalid/1697002", "https://sub.ifanr.com/1697002",
        )),
    ]

    def run(*entries):
        replay.run(IFANR, lambda request: httpx.Response(200, content=index_rss(*entries)))

    with pytest.raises(SystemExit) as error:
        run(index_item(first), *invalid)
    assert error.value.code == 1
    assert f"partial {IFANR}: kept=1 valid=1 rejected={len(invalid)}" in capsys.readouterr().out
    rows, seen, count = replay.stored()
    assert set(rows) == {first} and len(seen) == count == 1

    run(index_item(later))
    rows, seen, count = replay.stored()
    assert set(rows) == {first, later} and len(seen) == count == 2


@pytest.mark.parametrize(("source", "endpoint", "valid", "invalid"), [
    ("rss-oschina-news", "https://www.oschina.net/news/rss",
     "https://www.oschina.net/news/100001/example-release",
     ("https://www.oschina.net/", "https://www.oschina.net/news",
      "https://www.oschina.net/question/100001", "https://www.oschina.net/news/example-release",
      "https://www.oschina.net/news/100001/extra/path",
      "http://www.oschina.net/news/100001/example-release",
      "https://outside.invalid/news/100001/example-release")),
    ("rss-leiphone-industry", "https://www.leiphone.com/feed/categoryRss/name/industrynews",
     "https://www.leiphone.com/category/industrynews/ExampleA01.html",
     ("https://www.leiphone.com/", "https://www.leiphone.com/category/industrynews",
      "https://www.leiphone.com/category/private/ExampleA01.html",
      "https://www.leiphone.com/category/industrynews/ExampleA01",
      "https://outside.invalid/category/industrynews/ExampleA01.html")),
])
def test_domestic_index_mixed_feed_rejects_outside_publisher_article_paths(replay, capsys,
                                                                          source, endpoint, valid, invalid):
    def reply(request):
        assert str(request.url) == endpoint
        return httpx.Response(200, content=index_rss(*(index_item(url) for url in (*invalid, valid))))

    with pytest.raises(SystemExit) as error:
        replay.run(source, reply)
    assert error.value.code == 1
    assert f"partial {source}: kept=1 valid=1 rejected={len(invalid)}" in capsys.readouterr().out
    rows, seen, count = replay.stored()
    assert set(rows) == {valid} and count == 1
    assert seen == [(rows[valid]["code"], source)]


@pytest.mark.parametrize(("status", "payload"), [
    (503, b"upstream unavailable"),
    (200, b"<html><title>Verification required</title></html>"),
    (200, b'<rss version="2.0"><channel><item>'),
    (200, b'<feed xmlns="http://www.w3.org/2005/Atom"><title>Atom</title></feed>'),
    (200, b'<rss version="2.0"><title>No channel</title></rss>'),
    (200, b'<!DOCTYPE rss [<!ENTITY headline "not an RSS field">]><rss version="2.0"><channel/></rss>'),
    (200, index_rss().replace(b' version="2.0"', b'', 1)),
    (200, index_rss().replace(b' version="2.0"', b' version="0.92"', 1)),
])
def test_domestic_index_invalid_feed_fails_but_valid_empty_is_healthy(replay, capsys, status, payload):
    with pytest.raises(SystemExit) as error:
        replay.run(IFANR, lambda request: httpx.Response(status, content=payload))
    assert error.value.code == 1
    assert f"fail {IFANR}" in capsys.readouterr().out
    assert replay.stored() == ({}, [], 0)
    health_path = replay.data / "health.json"
    assert json.loads(health_path.read_text())[IFANR]["empty"] == 1

    replay.run(IFANR, lambda request: httpx.Response(200, content=index_rss()))
    assert f"empty {IFANR}" in capsys.readouterr().out
    assert json.loads(health_path.read_text())[IFANR]["empty"] == 0


def test_domestic_index_recovers_published_part_before_replay(replay, monkeypatch, capsys):
    url = "https://www.ifanr.com/1697001"
    payload = index_rss(index_item(url))

    def reply(request):
        return httpx.Response(200, content=payload)

    def interrupt(*args):
        raise RuntimeError("interrupted before SQLite checkpoint")

    with monkeypatch.context() as crash:
        crash.setattr(news, "checkpoint_news", interrupt)
        with pytest.raises(RuntimeError, match="interrupted before SQLite checkpoint"):
            replay.run(IFANR, reply)
    rows, seen, count = replay.stored()
    assert set(rows) == {url} and seen == [] and count == 1

    replay.run(IFANR, reply)
    recovered, seen, count = replay.stored()
    assert recovered == rows and len(seen) == count == 1
    assert f"unchanged {IFANR}" in capsys.readouterr().out

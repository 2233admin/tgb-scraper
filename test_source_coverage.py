import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import httpx
import pyarrow.parquet as pq
import pytest

import news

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
        monkeypatch.setattr(sys, "argv", ["news.py", "--source", source])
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

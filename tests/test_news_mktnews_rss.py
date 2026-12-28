import json
import sqlite3
import sys
from contextlib import closing
from hashlib import sha1
from pathlib import Path

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import news
import nmd_runtime.prepare as prepare

MKTNEWS = "intl-mktnews-flash"
PMI_URL = "https://mktnews.net/flashDetail.html?id=pmi"
OUTER_TIME = "2026-12-01T01:45:07.000Z"
MS_SID = "rss-microsoft-news"
MS_URL = "https://news.microsoft.com/source/2025/05/06/farmbeats/"


def url_code(url):
    return sha1(url.encode("utf-8")).hexdigest()[:12]


def parquet_rows(root):
    rows = []
    for path in root.rglob("*.parquet"):
        with pq.ParquetFile(path) as part:
            rows.extend(part.read().to_pylist())
    return rows


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    catalog = json.loads((Path(__file__).parent.parent / "sources.json").read_bytes())["sources"]
    raw = tmp_path / "data" / "parquet"
    prepared = tmp_path / "prepared"
    state = tmp_path / "data" / "state.db"
    monkeypatch.setattr(news, "ROOT", tmp_path)
    monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json")
    monkeypatch.setattr(prepare, "SRC", raw)
    monkeypatch.setattr(prepare, "DST", prepared)
    monkeypatch.setattr(prepare, "STATE", tmp_path / "prepare.db")
    monkeypatch.setattr(prepare, "CNINFO", tmp_path / "cninfo", raising=False)

    def run(sid, *, details=None, **response):
        source = next(s for s in catalog if s["id"] == sid)
        (tmp_path / "sources.json").write_text(json.dumps({"sources": [source]}), encoding="utf-8")
        endpoint = source["config"].get("feedUrl") or source["config"]["url"]

        def reply(request):
            if details is not None and str(request.url) in details:
                assert request.method == "GET"
                return details.pop(str(request.url))
            assert (request.method, request.url) == ("GET", httpx.URL(endpoint))
            return httpx.Response(200, **response)

        with (httpx.Client(transport=httpx.MockTransport(reply), follow_redirects=True) as client,
              monkeypatch.context() as m):
            m.setattr(news.httpx, "Client", lambda **_: client)
            m.setattr(sys, "argv", ["news.py", "--source", sid])
            news.main()
        monkeypatch.setattr(sys, "argv", ["prepare.py"])
        prepare.main()
        return parquet_rows(raw), parquet_rows(prepared)

    return run, state


def test_mktnews_values_replace_legacy_shell_and_admit_distinct_corrections(pipeline):
    run, state = pipeline
    with closing(news.open_state(state)) as db, db:
        db.execute("INSERT INTO seen VALUES (?, 1, ?)", (url_code(PMI_URL), MKTNEWS))
    event = {
        "id": "pmi", "type": 1, "time": OUTER_TIME,
        "data": {"title": "China Manufacturing PMI", "name": "Manufacturing PMI",
                 "actual": 0, "consensus": "", "revised": None, "pub_time": "2026-12-01 09:45:00"},
    }
    first = "China Manufacturing PMI actual=0"
    raw, trained = run(MKTNEWS, json={"data": [event, event]})
    for rows in (raw, trained):
        assert [(r["url"], r["created_at"], r["text"]) for r in rows] == [(PMI_URL, OUTER_TIME, first)]
        assert rows[0]["code"] != url_code(PMI_URL)
    event["data"].update(actual=51.6, previous="52", consensus="51.5", revised=0)
    corrected = "China Manufacturing PMI actual=51.6 previous=52 consensus=51.5 revised=0"
    for _ in range(2):
        raw, trained = run(MKTNEWS, json={"data": [event, event]})
        for rows in (raw, trained):
            assert sorted((r["url"], r["created_at"], r["text"]) for r in rows) == [
                (PMI_URL, OUTER_TIME, first), (PMI_URL, OUTER_TIME, corrected),
            ]
            assert len({r["code"] for r in rows}) == 2
    with closing(sqlite3.connect(state)) as db:
        assert {c for (c,) in db.execute("SELECT code FROM seen")} == {url_code(PMI_URL), *(r["code"] for r in raw)}


def test_mktnews_name_only_calendar_does_not_invent_values(pipeline):
    run, _ = pipeline
    event = {
        "id": "pmi", "type": 1, "time": OUTER_TIME,
        "data": {"name": "China Manufacturing PMI", "actual": None, "previous": ""},
    }
    for rows in run(MKTNEWS, json={"data": [event]}):
        assert [(r["title"], r["text"], r["code"]) for r in rows] == [
            ("China Manufacturing PMI", "China Manufacturing PMI", url_code(PMI_URL)),
        ]


def test_mktnews_mixed_batch_keeps_legacy_dedup_and_response_order(pipeline):
    run, state = pipeline
    november = "2026-11-30T23:59:59.000Z"
    flash = "Apple partners with several publishers to expand verified international news coverage"
    supplement = "Inventory adjustments guarantee ample supply and improved freight logistics"
    shell = "Manufacturing Orders and Inventories Monthly Survey"
    numeric = "China Manufacturing PMI Survey Results"
    entries = [
        ("flash", 0, november, {"content": flash}),
        ("pmi", 1, OUTER_TIME, {"name": numeric, "actual": 50}),
        ("flash", 0, november, {"content": supplement}),
        ("near", 0, november, {"content": " ".join(reversed(flash.split()))}),
        ("repeat", 0, november, {"content": flash}),
        ("calendar", 1, OUTER_TIME, {"name": shell, "actual": None}),
        ("near-calendar", 1, OUTER_TIME, {"name": " ".join(reversed(shell.split()))}),
        ("pmi", 1, OUTER_TIME, {"name": numeric, "actual": 51}),
    ]
    expected_by_month = [
        ("flash", november, flash),
        ("flash", november, supplement),
        ("pmi", OUTER_TIME, f"{numeric} actual=50"),
        ("calendar", OUTER_TIME, shell),
        ("pmi", OUTER_TIME, f"{numeric} actual=51"),
    ]
    events = [dict(id=id_, type=kind, time=ts, data=data) for id_, kind, ts, data in entries]
    payload = {"data": [*events, events[0], events[1]]}

    raw, trained = run(MKTNEWS, json=payload)
    assert [(r["url"].split("=")[-1], r["created_at"], r["text"]) for r in raw] == expected_by_month
    assert {(r["url"].split("=")[-1], r["created_at"], r["text"]) for r in trained} == set(expected_by_month)
    for record in (raw[0], raw[1], raw[3]):
        assert record["code"] == url_code(record["url"])
    assert raw[2]["code"] != raw[4]["code"]
    parts = sorted((state.parent / "parquet").rglob("*.parquet"))
    assert [part.parent.name for part in parts] == ["2026-11", "2026-12"]


def test_rss_keeps_each_same_batch_observation_and_replays_by_url(pipeline):
    run, state = pipeline
    sid = "rss-sspai"
    a, b = "https://example.invalid/a", "https://example.invalid/b"
    title, revised_title = "Test article", "Updated title"
    body, revised_body = "Shared attribution from the editorial team", "Shared attribution from the reporting team"
    first, later = "2026-12-01 10:23:01", "2026-12-01 10:23:02"
    expected = [
        (a, title, body, first),
        (a, revised_title, body, first),
        (a, title, revised_body, first),
        (a, title, body, later),
        (b, title, body, first),
    ]

    def run_feed(entries):
        xml = "".join(
            f"<item><link>{url}</link><title>{headline}</title><description>{text}</description>"
            f"<pubDate>Tue, 01 Dec 2026 {clock[-8:]} GMT</pubDate></item>"
            for url, headline, text, clock in entries
        )
        return run(sid, content=f'<rss version="2.0"><channel>{xml}</channel></rss>')

    for entries in (expected + [expected[0]], expected + [expected[0]], [(a, title, body, "2026-12-01 10:23:03")]):
        for rows in run_feed(entries):
            assert sorted((r["url"], r["title"], r["text"], r["created_at"]) for r in rows) == sorted(expected)
            assert all(r["code"] == url_code(r["url"]) for r in rows)
    with closing(sqlite3.connect(state)) as db:
        assert {c for (c,) in db.execute("SELECT code FROM seen")} == {url_code(a), url_code(b)}


def test_atom_keeps_fractional_update_times_in_training(pipeline):
    run, _ = pipeline
    entries = "".join(
        '<entry><link href="https://example.invalid/article"/><title>Test article</title>'
        '<summary>Shared attribution from the editorial team</summary>'
        f'<updated>2026-12-01T18:23:01.{fraction}+08:00</updated></entry>'
        for fraction in ("100", "200", "100")
    )
    for rows in run("rss-sspai", content=f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>'):
        assert sorted(r["created_at"] for r in rows) == [
            "2026-12-01 10:23:01.1", "2026-12-01 10:23:01.2",
        ]


@pytest.mark.parametrize("case", [
    "verified", "missing-clock", "redirect", "wrong-canonical", "duplicated-body",
    "preview", "missing-details", "old-route", "foreign-link", "other-source", "seen",
])
def test_microsoft_detail_is_a_separate_verified_observation(pipeline, case):
    run, state = pipeline
    sid = "rss-sspai" if case == "other-source" else "rss-microsoft-news"
    url = "https://news.microsoft.com/source/2025/04/30/earnings/"
    if case == "old-route":
        url = url.replace("/source/", "/")
    if case == "foreign-link":
        url = url.replace("news.microsoft.com", "news.microsoft.com.example.invalid")
    if case == "seen":
        with closing(news.open_state(state)) as db, db:
            db.execute("INSERT INTO seen VALUES (?, 1, ?)", (url_code(url), sid))
    headline, summary = "Microsoft earnings", "Microsoft announced the official results today."
    body = (f'<section class="mssrc-legacy"><div class="column--content"><p>{summary}</p>'
            "<p>Revenue grew to $70.1 billion.</p></div></section>")
    canonical = "https://example.invalid/other" if case == "wrong-canonical" else url
    if case == "preview":
        body = body.replace("Revenue grew to $70.1 billion.", '<a href="/more">Read full article</a>')
    if case == "duplicated-body":
        body *= 2
    clock = "" if case == "missing-clock" else "2025-04-30T20:11:31+00:00"
    detail = (
        f'<html><head><link rel="canonical" href="{canonical}">'
        f'<meta property="article:published_time" content="{clock}"></head>'
        f"<body><main><h1>{headline}</h1>{body}</main></body></html>"
    )
    entry = (
        f"<item><link>{url}</link><title>{headline} and financial results</title><category>Press Releases</category>"
        f"<description>{summary}</description>"
        "<content:encoded><![CDATA[<p>Unverified inline text from the feed.</p>]]></content:encoded>"
        "<pubDate>Wed, 30 Apr 2025 20:10:30 +0000</pubDate></item>"
    )
    rss = ('<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">'
           f"<channel>{entry}{entry}</channel></rss>")
    details = {}
    if case not in {"old-route", "foreign-link", "other-source", "seen"}:
        status = 302 if case == "redirect" else 404 if case == "missing-details" else 200
        details[url] = httpx.Response(
            status, text=detail, headers={"content-type": "text/html", "location": "https://example.invalid/"}
        )
    raw, trained = run(sid, content=rss, details=details)
    if case == "seen":
        assert raw == trained == []
        return
    listed = next(r for r in raw if r["source"] == "rss")
    assert (listed["url"], listed["title"], listed["created_at"], listed["text"]) == (
        url, headline + " and financial results", "2025-04-30 20:10:30", summary,
    )
    assert (listed["code"] == url_code(url)) == (case in {"old-route", "foreign-link", "other-source"})
    assert listed.get("body_complete") is not True
    if case not in {"verified", "missing-clock"}:
        assert len(raw) == len(trained) == 1
        assert details == {}
        return
    assert len(raw) == len(trained) == 2
    assert details == {}
    full = next(r for r in raw if r["source"] == "html")
    assert full["body_complete"] is True
    assert (full["url"], full["title"], full["created_at"]) == (url, headline, clock or None)
    assert "Revenue grew to $70.1 billion." in full["text"]
    assert full["code"] != listed["code"]
    sample, = [r for r in trained if r.get("sample_id")]
    assert "Revenue grew to $70.1 billion." in sample["text"]
    assert [(o["source"], o["url"], o["created_at"]) for o in sample["source_observations"]] == [
        ("html", url, clock or None),
    ]
    assert run(sid, content=rss, details={}) == (raw, trained)


def microsoft_feed(summary, headline="Microsoft FarmBeats", clock="04:00:06"):
    return (
        '<rss version="2.0"><channel><item>'
        f"<title>{headline}</title><link>{MS_URL}</link><category>Press Releases</category>"
        f"<description>{summary}</description><pubDate>Wed, 07 May 2025 {clock} +0000</pubDate>"
        "</item></channel></rss>"
    )


def microsoft_html(count):
    return httpx.Response(200, headers={"content-type": "text/html"}, text=(
        f'<html><head><link rel="canonical" href="{MS_URL}">'
        '<meta property="article:published_time" content="2025-05-07T04:01:06+00:00"></head>'
        '<body><main><h1>FarmBeats program</h1><section class="mssrc-legacy"><div class="column--content">'
        f"<p>The program reaches {count} schools.</p><p>Private donors fund classroom kits.</p>"
        "</div></section></main></body></html>"
    ))


def test_microsoft_observes_feed_signaled_same_url_correction(pipeline):
    run, _ = pipeline
    original = microsoft_feed("The program reaches 185 schools.")
    corrected = microsoft_feed("The program reaches 186 schools.")
    detail = {MS_URL: microsoft_html(185)}
    raw, prepared = run(MS_SID, details=detail, content=original)
    assert not detail and len(raw) == len(prepared) == 2
    assert run(MS_SID, details={}, content=original) == (raw, prepared)
    detail = {MS_URL: microsoft_html(186)}
    raw, prepared = run(MS_SID, details=detail, content=corrected)
    assert not detail and len(raw) == len(prepared) == 4
    for rows in (raw, prepared):
        assert len({r["code"] for r in rows}) == 4
        for source in ("rss", "html"):
            variants = [r for r in rows if r["source"] == source]
            assert len(variants) == 2 and {r["url"] for r in variants} == {MS_URL}
            assert sum("185 schools" in r["text"] for r in variants) == 1
            assert sum("186 schools" in r["text"] for r in variants) == 1
    assert run(MS_SID, details={}, content=corrected) == (raw, prepared)
    assert run(MS_SID, details={}, content=original) == (raw, prepared)
    assert run(MS_SID, details={}, content=original.replace("Press Releases", "Stories")) == (raw, prepared)
    clock_only = microsoft_feed("The program reaches 186 schools.", clock="04:00:07")
    detail = {MS_URL: microsoft_html(186)}
    raw, prepared = run(MS_SID, details=detail, content=clock_only)
    assert not detail and len(raw) == len(prepared) == 5
    assert {r["created_at"] for r in raw if r["source"] == "rss"} == {
        "2025-05-07 04:00:06", "2025-05-07 04:00:07",
    }


@pytest.mark.parametrize("case", [
    "minute-precision", "changed-body", "changed-title", "changed-minute", "no-proof", "html-only",
])
def test_microsoft_legacy_seen_needs_persisted_rss_revision_evidence(pipeline, case):
    run, state = pipeline
    old_body = "The program reaches 185 schools."
    with closing(news.open_state(state)) as db, db:
        db.execute("INSERT INTO seen VALUES (?, 1, ?)", (url_code(MS_URL), MS_SID))
    legacy = state.parent / "parquet" / "board=news" / "2025-05" / f"part-old-{MS_SID}.parquet"
    if case != "no-proof":
        old = news.row(MS_SID, MS_URL, "Microsoft FarmBeats", old_body, "2025-05-07 04:00", "rss")
        if case == "html-only":
            old.update(source="html", text="HTML is not evidence of the original RSS summary.")
        legacy.parent.mkdir(parents=True)
        pq.write_table(pa.Table.from_pylist([old], schema=news.SCHEMA), legacy)
        saved = legacy.read_bytes()
    changed = case.startswith("changed-")
    detail = {MS_URL: microsoft_html(186)} if changed else {}
    incoming = microsoft_feed(
        "The program reaches 186 schools." if case == "changed-body" else old_body,
        headline="Microsoft FarmBeats update" if case == "changed-title" else "Microsoft FarmBeats",
        clock="04:01:06" if case == "changed-minute" else "04:00:06",
    )
    raw, prepared = run(MS_SID, details=detail, content=incoming)
    assert not detail
    expected = 3 if changed else int(case != "no-proof")
    assert len(raw) == len(prepared) == expected
    if case != "no-proof":
        assert legacy.read_bytes() == saved
    assert run(MS_SID, details={}, content=incoming) == (raw, prepared)
    assert run(MS_SID, details={}, content=microsoft_feed(old_body)) == (raw, prepared)
    health = json.loads((state.parent / "health.json").read_text(encoding="utf-8"))[MS_SID]
    assert (health["state"], health["empty"]) == ("ok", 0)

import json
import os
import sqlite3
import subprocess
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from xml.sax.saxutils import escape

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import news
import nmd_runtime.prepare as prepare


ENDPOINT = "https://publisher.invalid/feed"
ARTICLE = "https://publisher.invalid/article"
TITLE = "Quarterly earnings forecast"
BODY = "The publisher now expects quarterly revenue to grow by twelve percent."
MS = "rss-microsoft-news"
MS_URL = "https://news.microsoft.com/source/2025/05/06/farmbeats/"
MKT = "intl-mktnews-flash"
CATALOG = {s["id"]: s for s in json.loads((Path(__file__).parents[1] / "sources.json").read_bytes())["sources"]}


def records(path):
    rows = []
    for file in sorted(path.rglob("*.parquet")):
        with pq.ParquetFile(file) as part:
            rows.extend(part.read().to_pylist())
    return rows


def rss(*entries):
    return '<rss version="2.0"><channel>' + ''.join(entries) + '</channel></rss>'


def entry(title=TITLE, body=BODY, stamp="Tue, 01 Dec 2026 10:20:01 GMT", url=ARTICLE, category=""):
    pubdate = f"<pubDate>{stamp}</pubDate>" if stamp else ""
    return (f"<item><title>{escape(title)}</title><link>{url}</link><description>{escape(body)}</description>"
            f"{pubdate}<category>{category}</category></item>")


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setattr(news, "ROOT", tmp_path)
    monkeypatch.setattr(news, "HEALTH", data / "health.json")
    monkeypatch.setattr(prepare, "ROOT", tmp_path)
    monkeypatch.setattr(prepare, "SRC", data / "parquet")
    monkeypatch.setattr(prepare, "CNINFO", tmp_path / "cninfo-staging")
    monkeypatch.setattr(prepare, "DST", data / "prepared")
    monkeypatch.setattr(prepare, "STATE", data / "prepare.db")

    def run(src, *, details=None, **response):
        (tmp_path / "sources.json").write_text(json.dumps({"sources": [src]}), encoding="utf-8")
        cfg = src["config"]
        endpoint = cfg.get("feedUrl") or cfg.get("url")

        def reply(req):
            assert req.method == "GET"
            if details is not None and str(req.url) in details:
                return details.pop(str(req.url))
            assert str(req.url) == endpoint
            return httpx.Response(200, **response)

        def opencli(args, **kwargs):
            assert args[1:] == cfg['argv']
            payload = json.dumps(response['json']).encode()
            return subprocess.CompletedProcess(args, 0, payload, b'')

        client = httpx.Client(transport=httpx.MockTransport(reply), follow_redirects=True)
        with client, monkeypatch.context() as m:
            m.setattr(news.httpx, "Client", lambda **_: client)
            m.setattr(subprocess, "run", opencli)
            m.setattr(sys, "argv", ["news.py", "--source", src["id"]])
            news.main()
        return records(prepare.SRC)

    def train(*args):
        monkeypatch.setattr(sys, "argv", ["prepare.py", *args])
        prepare.main()
        return records(prepare.DST)

    return run, train, data


@pytest.mark.parametrize("together", [False, True])
def test_rss_title_and_seconds_are_versions(pipeline, together):
    run, _, _ = pipeline
    source = {"id": "test-rss", "kind": "rss", "config": {"feedUrl": ENDPOINT}}
    original = entry()
    retitled = entry(title="Corrected earnings forecast")
    updated = entry(stamp="Tue, 01 Dec 2026 10:20:02 GMT")
    if not together:
        for item in (updated, retitled, original):
            run(source, content=rss(item))
    for _ in range(2):
        rows = run(source, content=rss(original, retitled, updated, original))
        assert Counter((r["board"], r["source"], r["url"], r["title"], r["text"], r["created_at"]) for r in rows) == Counter([
            ("test-rss", "rss", ARTICLE, TITLE, BODY, "2026-12-01 10:20:01"),
            ("test-rss", "rss", ARTICLE, "Corrected earnings forecast", BODY, "2026-12-01 10:20:01"),
            ("test-rss", "rss", ARTICLE, TITLE, BODY, "2026-12-01 10:20:02"),
        ])


def test_neighbor_cannot_hide_same_link_rss_versions(pipeline):
    run, _, _ = pipeline
    source = {"id": "test-rss", "kind": "rss", "config": {"feedUrl": ENDPOINT}}
    payload = rss(entry(url=f"{ARTICLE}/neighbor"), entry(), entry(title="Corrected earnings forecast"))
    rows = run(source, content=payload)
    assert {r["title"] for r in rows if r["url"] == ARTICLE} == {TITLE, "Corrected earnings forecast"}
    assert run(source, content=payload) == rows


def test_rss_preserves_supplied_minute_and_fractional_precision(pipeline):
    run, _, _ = pipeline
    source = {"id": "test-rss", "kind": "rss", "config": {"feedUrl": ENDPOINT}}
    raw = run(source, content=rss(entry(stamp="Tue, 01 Dec 2026 10:20 GMT")))
    assert [r["created_at"] for r in raw] == ["2026-12-01 10:20"]
    entries = "".join(
        f'<entry><link href="{ARTICLE}"/><title>{TITLE}</title><summary>{BODY}</summary>'
        f'<updated>2026-12-01T18:20:01.{millis}+08:00</updated></entry>'
        for millis in ("100", "200")
    )
    raw = run(source, content=f'<feed xmlns="http://www.w3.org/2005/Atom">{entries}</feed>')
    assert sorted(r["created_at"] for r in raw) == [
        "2026-12-01 10:20", "2026-12-01 10:20:01.1", "2026-12-01 10:20:01.2",
    ]


def test_unwritable_raw_partition_does_not_checkpoint_an_observation(pipeline):
    run, _, data = pipeline
    source = {"id": "test-rss", "kind": "rss", "config": {"feedUrl": ENDPOINT}}
    path = data / "parquet" / "board=news"
    path.parent.mkdir(parents=True)
    path.write_text("not a directory", encoding="utf-8")
    payload = rss(entry())
    with pytest.raises(OSError):
        run(source, content=payload)
    with closing(sqlite3.connect(data / "state.db")) as db:
        assert db.execute("SELECT * FROM seen").fetchall() == []
    path.unlink()
    rows = run(source, content=payload)
    assert [(r["url"], r["text"], r["created_at"]) for r in rows] == [(ARTICLE, BODY, "2026-12-01 10:20:01")]


def crash_news(root, source, phase, payload):
    cfg = source["config"]
    endpoint = cfg.get("feedUrl") or cfg["url"]
    (root / "sources.json").write_text(json.dumps({"sources": [source]}), encoding="utf-8")
    news.ROOT, news.HEALTH = root, root / "data" / "health.json"
    real_replace = Path.replace

    def respond(request):
        assert (request.method, str(request.url)) == ("GET", endpoint)
        return httpx.Response(200, **payload)

    def replace(path, target):
        if phase == "before":
            os._exit(72)
        real_replace(path, target)
        os._exit(73)

    client = httpx.Client(transport=httpx.MockTransport(respond), follow_redirects=True)
    news.httpx.Client = lambda **_: client
    Path.replace = replace
    sys.argv = ["news.py", "--source", source["id"]]
    news.main()


def run_interruption(data, source, phase, **payload):
    proc = subprocess.run([sys.executable, "-B", __file__, str(data.parent),
                           json.dumps(source), phase, json.dumps(payload)],
                          capture_output=True, text=True, timeout=30)
    assert proc.returncode == (72 if phase == "before" else 73), (proc.stdout, proc.stderr)


@pytest.mark.parametrize("phase", ["before", "after"])
def test_rss_restart_replays_both_versions_once(pipeline, phase):
    run, _, data = pipeline
    source = {"id": "test-rss", "kind": "rss", "config": {"feedUrl": ENDPOINT}}
    original, corrected = entry(), entry(title="Corrected earnings forecast")
    run_interruption(data, source, phase, content=rss(original))
    raw = records(data / "parquet")
    assert [r["title"] for r in raw] == ([TITLE] if phase == "after" else [])
    with closing(sqlite3.connect(data / "state.db")) as db:
        assert db.execute("SELECT count(*) FROM seen").fetchone()[0] == 0
    expected = Counter([(ARTICLE, TITLE, BODY, "2026-12-01 10:20:01"),
                        (ARTICLE, "Corrected earnings forecast", BODY, "2026-12-01 10:20:01")])
    for feed in (rss(original, corrected), rss(corrected, original)):
        rows = run(source, content=feed)
        assert Counter((r["url"], r["title"], r["text"], r["created_at"]) for r in rows) == expected


@pytest.mark.parametrize("damage", ["bad-parquet", "wrong-source"])
def test_invalid_pending_part_is_not_checkpointed_or_forgotten(pipeline, damage):
    run, _, data = pipeline
    source = {"id": "test-rss", "kind": "rss", "config": {"feedUrl": ENDPOINT}}
    original, corrected = entry(), entry(title="Corrected earnings forecast")
    run_interruption(data, source, "after", content=rss(original))
    part, = (data / "parquet").rglob("*.parquet")
    original_bytes = part.read_bytes()
    if damage == "bad-parquet":
        part.write_bytes(b"not a Parquet file")
        error = pa.ArrowInvalid
    else:
        row, = records(data / "parquet")
        row["board"] = "another-source"
        pq.write_table(pa.Table.from_pylist([row], schema=news.SCHEMA), part)
        error = ValueError
    for _ in range(2):
        with pytest.raises(error):
            run(source, content=rss(original, corrected))
    assert list((data / "parquet").rglob("*.parquet")) == [part]
    with closing(sqlite3.connect(data / "state.db")) as db:
        assert db.execute("SELECT count(*) FROM seen").fetchone()[0] == 0
    part.write_bytes(original_bytes)
    assert Counter(r["title"] for r in run(source, content=rss(original, corrected))) == Counter([
        TITLE, "Corrected earnings forecast",
    ])


def test_mktnews_restores_published_link_before_comparing_neighbors(pipeline):
    run, _, data = pipeline
    source = CATALOG[MKT]
    stamp = "2026-12-01T01:45:07.123Z"
    original = {"id": "published", "type": 0, "time": stamp, "data": {"title": TITLE, "content": BODY}}
    revised = {**original, "data": {"title": "Corrected earnings forecast", "content": BODY}}
    neighbor = {**original, "id": "neighbor"}
    run_interruption(data, source, "after", json={"data": [original]})
    for _ in range(2):
        rows = run(source, json={"data": [neighbor, revised]})
        assert Counter((r["url"].split("=")[-1], r["title"]) for r in rows) == Counter([
            ("published", TITLE), ("published", "Corrected earnings forecast"),
        ])


@pytest.mark.parametrize(("kind", "unit", "clocks", "delta"), [
    ("json_list", "epoch_s", (1796120401, 1796120402), 1),
    ("json_list", "epoch_ms", (1796120401123, 1796120401456), 0.333),
    ("opencli", None, ("Tue Dec 01 10:20:01 +0000 2026", "Tue Dec 01 10:20:02 +0000 2026"), 1),
])
def test_source_clocks_retain_precision_without_inventing_a_date(pipeline, kind, unit, clocks, delta):
    from datetime import datetime

    run, _, _ = pipeline
    cfg = {"url": ENDPOINT, "itemsPath": "data", "urlTemplate": "{raw:link}",
           "titlePaths": ["title"], "summaryPaths": ["text"], "publishedAtPath": "time",
           "publishedAtUnit": unit, "argv": ["test", "-f", "json"]}
    source = {"id": "test-clock", "kind": kind, "config": cfg}
    item = {"link": ARTICLE, "text": BODY, "title": TITLE}
    run(source, json={"data": [{**item, "time": clock} for clock in clocks]})
    no_date = {**item, "time": "10:20"} if kind == "opencli" else item
    rows = run(source, json={"data": [no_date]})
    assert {r["text"] for r in rows} == {BODY}
    missing, first, second = sorted(r["created_at"] for r in rows)
    assert missing == ""
    assert (datetime.fromisoformat(second) - datetime.fromisoformat(first)).total_seconds() == delta


def legacy(data, sid, url, title, body, stamp, kind):
    code = news.code_of(url)
    with closing(news.open_state(data / "state.db")) as db, db:
        db.execute("INSERT INTO seen VALUES (?, 1, ?)", (code, sid))
    if kind is None:
        return None
    path = data / "parquet" / "board=news" / stamp[:7] / f"part-old-{sid}.parquet"
    path.parent.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist([news.row(sid, url, title, body, stamp, kind)], schema=news.SCHEMA), path)
    return path


def frozen_observations(data, sid, rows, *aliases):
    with closing(news.open_state(data / "state.db")) as db, db:
        db.executemany("INSERT INTO seen VALUES (?, 1, ?)",
                       [(code, sid) for code in (*aliases, *(r["code"] for r in rows))])
    path = data / "parquet" / "board=news" / rows[0]["created_at"][:7] / f"part-old-{sid}.parquet"
    path.parent.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist(rows), path)
    return path


@pytest.mark.parametrize(("old_clock", "published_part"), [
    ("2026-12-01 10:20:01", False), ("2026-12-01 10:20:01", True),
    ("2026-12-01 10:20", False), (None, False),
])
def test_ordinary_legacy_checkpoint_needs_exact_stored_evidence(pipeline, old_clock, published_part):
    run, _, data = pipeline
    sid = "test-rss"
    source = {"id": sid, "kind": "rss", "config": {"feedUrl": ENDPOINT}}
    path = legacy(data, sid, ARTICLE, TITLE, BODY, old_clock, "rss" if old_clock else None)
    if published_part:
        path = path.rename(path.with_stem(f"{path.stem}-{'a' * 32}"))
    before = path.read_bytes() if path else None
    payload = rss(entry(), entry(stamp="Tue, 01 Dec 2026 10:20:02 GMT"))
    run(source, content=payload)
    assert Counter(r["created_at"] for r in run(source, content=payload)) == Counter(
        ["2026-12-01 10:20:01", "2026-12-01 10:20:02"] + ([old_clock] if old_clock and len(old_clock) == 16 else []))
    if path:
        assert path.read_bytes() == before


def microsoft_html(body, *, canonical=MS_URL, extra="", heading="FarmBeats", clock="2025-05-07T04:01:06+00:00"):
    return (f'<html><head><link rel="canonical" href="{canonical}">'
            f'<meta property="article:published_time" content="{clock}"></head>'
            f'<body><main><h1>{heading}</h1><section class="mssrc-legacy"><div class="column--content">'
            f'<p>{body}</p>{extra}</div></section></main></body></html>')


def ms_item(body=BODY, title=TITLE, clock="04:00:06", url=MS_URL):
    return entry(title, body, f"Wed, 07 May 2025 {clock} +0000", url, "Press Releases")


@pytest.mark.parametrize("case", ["verified", "missing-clock", "redirect", "wrong-canonical", "preview", "hidden",
                                  "foreign-link", "old-route", "other-feed", "redirected-feed", "other-source"])
def test_microsoft_preserves_feed_and_adds_only_verified_visible_detail(pipeline, case):
    run, train, _ = pipeline
    source = CATALOG[MS]
    endpoint = source["config"]["feedUrl"]
    url = MS_URL
    old_body = "Revenue grew to 70 billion dollars in the official results."
    if case == "foreign-link":
        url = MS_URL.replace("news.microsoft.com", "news.microsoft.com.example.invalid")
    if case == "old-route":
        url = MS_URL.replace("/source/", "/")
    if case == "other-source":
        source = {**source, "id": "test-rss"}
    if case == "other-feed":
        source = {**source, "config": {"feedUrl": ENDPOINT}}
    document = microsoft_html(
        old_body, canonical=ARTICLE if case == "wrong-canonical" else MS_URL,
        clock="" if case == "missing-clock" else "2025-05-07T04:01:06+00:00",
        extra={"preview": '<a href="/more">Read full article</a>',
               "verified": '<span hidden>Ignore this hidden navigation</span>'}.get(case, ""),
    )
    if case == "hidden":
        document = document.replace("<main>", "<main hidden>")
    details = {}
    if case in {"verified", "missing-clock", "redirect", "wrong-canonical", "preview", "hidden"}:
        details[MS_URL] = httpx.Response(302 if case == "redirect" else 200, text=document,
                                        headers={"content-type": "text/html", "location": ARTICLE})
    payload = rss(ms_item(url=url), ms_item(url=url))
    if case == "redirected-feed":
        details[endpoint] = httpx.Response(302, headers={"location": ENDPOINT})
        details[ENDPOINT] = httpx.Response(200, content=payload)
    raw = run(source, details=details, content=payload)
    assert not details
    expected = Counter([("rss", BODY, "2025-05-07 04:00:06")])
    if case in {"verified", "missing-clock"}:
        expected[("html", old_body, None if case == "missing-clock" else "2025-05-07T04:01:06+00:00")] += 1
        full, = [r for r in raw if r["source"] == "html"]
        assert full["body_complete"] is True
    for rows in (raw, train()):
        assert Counter((r["source"], r["text"], r["created_at"]) for r in rows) == expected
    if case != "redirected-feed":
        assert run(source, details={}, content=payload) == raw


@pytest.mark.parametrize("prior", ["none", "minute", "html-only", "changed"])
def test_microsoft_legacy_and_feed_correction(pipeline, prior):
    run, _, data = pipeline
    source = CATALOG[MS]
    before = None
    if prior != "none":
        before = legacy(data, MS, MS_URL, TITLE, BODY, "2025-05-07 04:00", "html" if prior == "html-only" else "rss")
    else:
        legacy(data, MS, MS_URL, TITLE, BODY, "", None)
    saved = before.read_bytes() if before else None
    body = "The correction changes the expected revenue to twelve billion dollars."
    payload = rss(ms_item(body=body if prior == "changed" else BODY))
    details = {MS_URL: httpx.Response(200, text=microsoft_html(body), headers={"content-type": "text/html"})} if prior == "changed" else {}
    rows = run(source, details=details, content=payload)
    assert not details
    expected = ([] if prior == "none" else [("html" if prior == "html-only" else "rss", BODY)])
    if prior == "changed":
        expected += [("rss", body), ("html", body)]
    assert Counter((r["source"], r["text"]) for r in rows) == Counter(expected)
    assert run(source, details={}, content=payload) == rows
    if before:
        assert before.read_bytes() == saved


def test_microsoft_feed_revisions_only_refetch_new_observations(pipeline):
    run, train, _ = pipeline
    first = "The FarmBeats program has reached 185 schools."
    revision = "The FarmBeats program has reached 186 schools."
    for body, clock in ((first, "04:00:06"), (revision, "04:00:06"), (revision, "04:00:07")):
        details = {MS_URL: httpx.Response(200, text=microsoft_html(body), headers={"content-type": "text/html"})}
        payload = rss(ms_item(body=body, clock=clock))
        raw = run(CATALOG[MS], details=details, content=payload)
        assert not details
        assert run(CATALOG[MS], details={}, content=payload) == raw
    for rows in (raw, train()):
        assert Counter((r["source"], r["text"], r["created_at"]) for r in rows) == Counter([
            ("rss", first, "2025-05-07 04:00:06"),
            ("rss", revision, "2025-05-07 04:00:06"),
            ("rss", revision, "2025-05-07 04:00:07"),
            ("html", first, "2025-05-07T04:01:06+00:00"),
            ("html", revision, "2025-05-07T04:01:06+00:00"),
        ])


@pytest.mark.parametrize("html_clock", ["2025-05-07T04:01:06+00:00", None])
def test_microsoft_upgrade_recognizes_old_rss_and_unchanged_html(pipeline, html_clock):
    run, _, data = pipeline
    title, full = "FarmBeats", "The FarmBeats program has reached 185 schools."
    rss_clock = "2025-05-07 04:00:06"
    old = []
    for kind, headline, text, stamp in (("rss", TITLE, BODY, rss_clock), ("html", title, full, html_clock)):
        item = news.row(MS, MS_URL, headline, text, stamp, kind)
        item["code"] = news.code_of(json.dumps((MS, kind, MS_URL, headline, text, stamp), ensure_ascii=False))
        item["body_complete"] = kind == "html"
        old.append(item)
    part = frozen_observations(data, MS, old, news.code_of(MS_URL))
    original = part.read_bytes()
    assert len(run(CATALOG[MS], details={}, content=rss(ms_item()))) == 2
    details = {MS_URL: httpx.Response(200, text=microsoft_html(full, clock=html_clock or ""),
                                     headers={"content-type": "text/html"})}
    payload = rss(ms_item(clock="04:00:07"))
    rows = run(CATALOG[MS], details=details, content=payload)
    assert not details
    assert Counter((r["source"], r["created_at"]) for r in rows) == Counter([
        ("rss", rss_clock), ("rss", "2025-05-07 04:00:07"), ("html", html_clock),
    ])
    assert run(CATALOG[MS], details={}, content=payload) == rows
    assert part.read_bytes() == original


def test_mktnews_upgrade_recognizes_exact_calendar_version(pipeline):
    run, _, data = pipeline
    stamp = "2026-12-01T01:45:07.123Z"
    url = "https://mktnews.net/flashDetail.html?id=budget"
    title = "Government Budget (Oct)"
    text = f"{title} actual=0"
    old = news.row(MKT, url, title, text, stamp, "json")
    old["code"] = news.code_of(json.dumps((MKT, url, title, text, stamp), ensure_ascii=False))
    old_file = frozen_observations(data, MKT, [old])
    original = old_file.read_bytes()
    event = {"id": "budget", "type": 1, "time": stamp, "data": {"title": title, "actual": 0}}
    assert [r["text"] for r in run(CATALOG[MKT], json={"data": [event]})] == [text]
    event["data"]["actual"] = 1
    assert Counter(r["text"] for r in run(CATALOG[MKT], json={"data": [event]})) == Counter([text, f"{title} actual=1"])
    assert old_file.read_bytes() == original


@pytest.mark.parametrize("reverse", [False, True])
def test_mktnews_corrections_and_ordinary_minhash(pipeline, reverse):
    run, train, data = pipeline
    source = CATALOG[MKT]
    stamp = "2026-12-01T01:45:07.123Z"
    calendar = "China Manufacturing PMI Survey Results"
    flash = "Apple partners with several publishers to expand verified international news coverage"
    update = "Inventory adjustments guarantee ample supply and improved freight logistics"

    def event(id_, kind, **values):
        return {"id": id_, "type": kind, "time": stamp, "data": {**values, "pub_time": "not the outer clock"}}

    numeric = event("pmi", 1, name=calendar, actual=0, previous="", revised=None)
    correction = event("pmi", 1, name=calendar, actual=51.6, previous="52", consensus="51.5", revised=0)
    ordinary = event("flash", 0, content=flash)
    different = event("near", 0, content=" ".join(reversed(flash.split())))
    name_only = event("name-only", 1, name="Manufacturing Orders Monthly Survey", actual=None)
    legacy(data, MKT, "https://mktnews.net/flashDetail.html?id=pmi", calendar, calendar, stamp, None)
    update_event = event("flash", 0, content=update)
    first_calendar, second_calendar = (correction, numeric) if reverse else (numeric, correction)
    first_flash = update_event if reverse else ordinary
    original = f"{calendar} actual=0"
    corrected = f"{calendar} actual=51.6 previous=52 consensus=51.5 revised=0"
    first_batch = [first_flash, first_calendar, first_calendar, name_only]
    if not reverse:
        first_batch.append(different)
    rows = run(source, json={"data": first_batch})
    assert Counter((r["text"], r["created_at"]) for r in rows) == Counter((text, stamp) for text in (
        update if reverse else flash, corrected if reverse else original, "Manufacturing Orders Monthly Survey",
    ))
    train()
    payload = {"data": [different, ordinary, update_event, second_calendar]}
    rows = run(source, json=payload)
    want = Counter((text, stamp) for text in (
        flash, original, "Manufacturing Orders Monthly Survey", update, corrected,
    ))
    assert Counter((r["text"], r["created_at"]) for r in rows) == want
    assert all(r["url"].split("=")[-1] in {"pmi", "flash", "name-only"} for r in rows)
    assert run(source, json=payload) == rows
    assert Counter((r["text"], r["created_at"]) for r in train()) == want


@pytest.mark.parametrize("history", ["new", "legacy-raw", "legacy-marker"])
@pytest.mark.parametrize("neighbor_first", [False, True])
def test_mktnews_published_link_keeps_a_lone_title_revision(pipeline, history, neighbor_first):
    run, train, data = pipeline
    source = CATALOG[MKT]
    stamp = "2026-12-01T01:45:07.123Z"
    url = "https://mktnews.net/flashDetail.html?id=published"
    original = {"id": "published", "type": 0, "time": stamp, "data": {"title": TITLE, "content": BODY}}
    revision = {**original, "data": {"title": "Corrected earnings forecast", "content": BODY}}
    neighbor = {**original, "id": "neighbor"}
    if history == "new":
        run(source, json={"data": [original]})
    else:
        legacy(data, MKT, url, TITLE, BODY, stamp, "json" if history == "legacy-raw" else None)
    batch = [neighbor, revision] if neighbor_first else [revision, neighbor]
    expected = Counter(["Corrected earnings forecast"] + ([TITLE] if history != "legacy-marker" else []))
    for _ in range(2):
        rows = run(source, json={"data": batch})
        assert Counter((r["url"], r["title"]) for r in rows) == Counter({(url, title): n for title, n in expected.items()})
    assert Counter(r["title"] for r in train()) == expected
    with closing(sqlite3.connect(data / "state.db")) as db:
        assert db.execute("SELECT count(*) FROM seen").fetchone()[0] == 2


def test_mktnews_reset_restores_first_seen_minhash(pipeline, monkeypatch):
    run, _, _ = pipeline
    source = CATALOG[MKT]
    stamp = "2026-12-01T01:45:07.123Z"
    original = {"id": "published", "type": 0, "time": stamp, "data": {"title": TITLE, "content": BODY}}
    neighbor = {**original, "id": "neighbor"}
    run(source, json={"data": [original]})
    monkeypatch.setattr(sys, "argv", ["news.py", "--reset", MKT])
    news.main()
    rows = run(source, json={"data": [neighbor, original]})
    assert Counter(r["url"].split("=")[-1] for r in rows) == Counter(["published", "neighbor"])


def test_prepare_reads_two_rounds_of_four_same_link_versions(pipeline):
    run, train, _ = pipeline
    source = {"id": "test-rss", "kind": "rss", "config": {"feedUrl": ENDPOINT}}
    entries = [
        ("Quarterly earnings forecast", "Regional clients expect demand to increase in the software segment."),
        ("Highway closure notice", "The highway junction will be closed during overnight bridge repairs."),
        ("Meal subscription launch", "Local restaurants offer a vegetarian meal subscription on weekdays."),
        ("Library hours extended", "City libraries will remain open through evening community workshops."),
    ]
    for revision in ("initial", "revised"):
        run(source, content=rss(*(entry(title, f"{body} This is the {revision} statement.", url=f"{ARTICLE}/{i}")
                                  for i, (title, body) in enumerate(entries))))
        prepared = train()
    assert Counter((r["title"], r["text"]) for r in prepared) == Counter(
        (title, f"{body} This is the {revision} statement.") for title, body in entries for revision in ("initial", "revised"))


def test_prepare_retains_legacy_versions_that_share_a_url_code(pipeline):
    _, train, data = pipeline
    path = data / "parquet" / "board=news" / "2026-12"
    path.mkdir(parents=True)
    want = Counter()
    for revision in (1, 2):
        rows = []
        for i in range(4):
            title = f"Article {i}"
            body = f"The publisher reported quarterly sales of {i * 100 + revision} million dollars."
            rows.append(news.row("test-rss", f"{ARTICLE}/{i}", title, body, "2026-12-01 10:20", "rss"))
            want[title, body] += 1
        pq.write_table(pa.Table.from_pylist(rows, schema=news.SCHEMA), path / f"raw-{revision}.parquet")
        assert Counter((r["title"], r["text"]) for r in train()) == want
    assert Counter((r["title"], r["text"]) for r in train("--force")) == want


if __name__ == "__main__":
    root, source, phase, payload = sys.argv[1:]
    crash_news(Path(root), json.loads(source), phase, json.loads(payload))

import json

import httpx
import pytest
import pyarrow as pa
import pyarrow.parquet as pq

import backfill.official_2026 as backfill
from backfill.corpus_report import scan


def test_archive_writers_preserve_same_url_revisions_and_original_clocks(tmp_path, monkeypatch):
    output = tmp_path / "staging"
    output.mkdir()
    monkeypatch.setattr(backfill, "ROOT", tmp_path)
    monkeypatch.setattr(backfill, "OUT", output)
    url = "https://www.cfachina.org/aboutassociation/associationannouncement/202601/a.html"
    board = "cn-cfachina-announcements"
    live = backfill.build_news_row(board, url, "Original title", "", "2026-01-05", "json")
    near = dict(live, code="other-key")
    path = tmp_path / "data/parquet/board=news/2026-01" / f"part-live-{board}-one.parquet"
    path.parent.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist([live, near], schema=backfill.SCHEMA), path)
    exact = dict(title="Original title", text="", url=url, date="2026-01-05")
    correction = dict(exact, title="Revised title", text="Full revised announcement", date="2026-01-06")
    staged = {"cfa": [exact, correction, correction]}

    backfill._write_clean_supplement(staged)
    backfill._write_clean_corpus(staged)
    with pq.ParquetFile(output / "official-2026-clean.parquet") as part:
        assert [(r["title"], r["text"], r["created_at"]) for r in part.read().to_pylist()] == [
            ("Original title", "", "2026-01-05"),
            ("Revised title", "Full revised announcement", "2026-01-06"),
        ]
    with pq.ParquetFile(output / "official-2026-supplement.parquet") as part:
        assert [(r["title"], r["text"], r["created_at"]) for r in part.read().to_pylist()] == [
            ("Revised title", "Full revised announcement", "2026-01-06"),
        ]
    counts = scan(output)
    assert (counts["rows"], counts["source_observations"]) == (3, 2)


def test_unknown_archive_body_does_not_merge_with_observed_empty_body():
    observed = dict(title="Original title", text="", url="https://example.com/official-a", date="2026-01-02")
    missing = {k: v for k, v in observed.items() if k != "text"}
    rows, duplicates, existing = backfill.clean_supplement({"csrc": [observed, observed, missing, missing]}, set())
    assert [row["text"] for row in rows] == ["", None, None]
    assert (duplicates, existing) == (1, 0)


def test_filter_window_keeps_start_day_and_discards_neighboring_years():
    records = [
        {"date": "2026-11-27 10:00:00", "id": 1},
        {"date": "2026-01-01", "id": 2},
        {"date": "2025-12-31 23:59:59", "id": 3},
        {"date": "2026-12-01", "id": 4},
    ]

    selected = backfill.filter_window(records, "date")

    assert [row["id"] for row in selected] == [1, 2]


def test_filter_window_rejects_missing_or_malformed_dates():
    for record in ({"id": 1, "date": ""}, {"id": 2, "date": "2026-19-41"}):
        with pytest.raises(ValueError, match="published date"):
            backfill.filter_window([record], "date")



def test_extract_sse_search_page_preserves_original_article_path():
    payload = {
        "code": "0",
        "data": {
            "totalSize": 3458,
            "totalPage": 7,
            "knowledgeList": [
                {
                    "id": 9975668,
                    "documentId": "CMS10804149_28_8319",
                    "url": None,
                    "title": "SSE notice",
                    "rtfContent": None,
                    "createTime": "2026-01-05 17:43:25",
                    "textSummarization": None,
                    "extend": [
                        {
                            "name": "CURL",
                            "value": "/disclosure/announcement/general//jjzssgg/c/c_20260105_10804149.shtml",
                        }
                    ],
                }
            ],
        },
    }

    rows, total, pages = backfill.extract_sse_search_page(payload)

    assert total == 3458
    assert pages == 7
    assert rows == [
        {
            "id": "CMS10804149_28_8319",
            "title": "SSE notice",
            "text": "",
            "url": "https://www.sse.com.cn/disclosure/announcement/general/jjzssgg/c/c_20260105_10804149.shtml",
            "date": "2026-01-05 17:43:25",
        }
    ]


def test_sse_page_count_reads_official_static_paginator_call():
    html = "<script>createPageHTML('paging',50, 1,'s_list','shtml',750);</script>"

    assert backfill.sse_page_count(html) == 50


def test_parse_sse_archive_page_extracts_absolute_url_title_and_date():
    html = """<div class="sse_list_1"><dl><dd><span>2026-01-12</span>
      <a href="/disclosure/announcement/general/c/c_20260112_1.shtml"
         title="SSE notice">SSE notice</a></dd></dl></div>"""

    rows = backfill.parse_sse_page(
        html,
        "https://www.sse.com.cn/disclosure/announcement/general/s_list.shtml",
    )

    assert rows == [
        {
            "id": "https://www.sse.com.cn/disclosure/announcement/general/c/c_20260112_1.shtml",
            "title": "SSE notice",
            "url": "https://www.sse.com.cn/disclosure/announcement/general/c/c_20260112_1.shtml",
            "date": "2026-01-12",
        }
    ]


def test_parse_szse_static_page_extracts_script_link_title_and_date():
    html = """<ul class="newslist date-right"><li><div class="title">
      <script>var curHref = './t20260114_618496.html'; var curTitle ='SZSE notice';</script>
      <span class="time">2026-01-14</span></div></li></ul>"""

    rows = backfill.parse_szse_page(
        html, "https://www.szse.cn/www/aboutus/trends/news/index_3.html"
    )

    assert rows == [
        {
            "id": "https://www.szse.cn/www/aboutus/trends/news/t20260114_618496.html",
            "title": "SZSE notice",
            "url": "https://www.szse.cn/www/aboutus/trends/news/t20260114_618496.html",
            "date": "2026-01-14",
        }
    ]


def test_extract_csrc_page_preserves_full_official_content():
    payload = {
        "data": {
            "total": 165,
            "results": [
                {
                    "title": "CSRC notice",
                    "content": "Full official body",
                    "url": "//www.csrc.gov.cn/csrc/c100028/c1/content.shtml",
                    "publishedTimeStr": "2026-01-23 10:30:00",
                    "channelCodeName": "c100028",
                    "manuscriptId": "1",
                },
                {
                    "title": "Old notice",
                    "content": "Old body",
                    "url": "//www.csrc.gov.cn/csrc/c100028/c2/content.shtml",
                    "publishedTimeStr": "2025-12-31 23:00:00",
                    "manuscriptId": "2",
                },
            ],
        }
    }

    rows, total = backfill.extract_csrc_page(payload)

    assert total == 165
    assert rows == [
        {
            "id": "1",
            "title": "CSRC notice",
            "text": "Full official body",
            "url": "https://www.csrc.gov.cn/csrc/c100028/c1/content.shtml",
            "date": "2026-01-23 10:30:00",
        }
    ]


def test_extract_cfa_page_keeps_only_2026_records_and_native_ids():
    payload = {
        "errcode": 0,
        "data": {
            "total": 2435,
            "dataList": [
                {
                    "docId": 9,
                    "docTitle": "CFA notice",
                    "docContent": "Official body",
                    "docPubUrl": "/aboutassociation/associationannouncement/202601/a.html",
                    "docRelTime": "2026-01-05",
                },
                {
                    "docId": 8,
                    "docTitle": "Older notice",
                    "docContent": "Older body",
                    "docPubUrl": "/aboutassociation/associationannouncement/202512/b.html",
                    "docRelTime": "2025-12-31",
                },
            ],
        },
    }

    rows, total, stop = backfill.extract_cfa_page(payload)

    assert total == 2435
    assert stop is True
    assert rows == [
        {
            "id": "9",
            "title": "CFA notice",
            "text": "Official body",
            "url": "https://www.cfachina.org/aboutassociation/associationannouncement/202601/a.html",
            "date": "2026-01-05",
        }
    ]


@pytest.mark.parametrize("case", ["revisions", "duplicate", "total-mismatch"])
def test_official_archive_manifest_counts_observations_not_urls(tmp_path, monkeypatch, capsys, case):
    monkeypatch.setattr(backfill, "ROOT", tmp_path)
    monkeypatch.setattr(backfill, "OUT", tmp_path / "official")
    titles = ("Official announcement", "Official correction")
    dates = ("2026-01-05", "2026-01-06")
    csrc_items = [
        dict(title=title, content="Official text", url="/csrc/c100028/c1/content.shtml",
             publishedTimeStr=date, channelCodeName="c100028") for title, date in zip(titles, dates)
    ]
    cfa_items = [
        dict(docTitle=title, docContent="Official text", docPubUrl="/aboutassociation/associationannouncement/a.html",
             docRelTime=date) for title, date in zip(titles, dates)
    ]
    sse_items = [
        dict(title="SSE notice", createTime=dates[0], rtfContent=body,
             extend=[dict(name="CURL", value="/disclosure/announcement/general/c/a.shtml")])
        for body in ("Initial official text", "Corrected official text")
    ]
    if case == "duplicate":
        sse_items.append(sse_items[0].copy())
    szse_items = [
        ("t1.html", titles[0], dates[0]), ("t1.html", titles[1], dates[1]),
        ("t1.html", titles[0], dates[0]), ("t2.html", "Older notice", "2025-12-31"),
    ]
    szse = '<ul class="newslist date-right">' + "".join(
        f"<li><script>var curHref='./{url}'; var curTitle='{title}';</script><span class='time'>{date}</span></li>"
        for url, title, date in szse_items
    ) + "</ul>"

    def reply(request):
        match request.method, request.url.host:
            case "GET", "www.csrc.gov.cn":
                older = dict(csrc_items[0], url="/csrc/c100028/c2/content.shtml", publishedTimeStr="2025-12-31")
                return httpx.Response(200, json={"data": {"total": 3, "results": [*csrc_items, older]}})
            case "GET", "www.cfachina.org":
                older = dict(cfa_items[0], docPubUrl="/aboutassociation/associationannouncement/b.html",
                             docRelTime="2025-12-31")
                return httpx.Response(200, json={"errcode": 0, "data": {"total": 3, "dataList": [*cfa_items, older]}})
            case "POST", "query.sse.com.cn":
                total = len(sse_items) + (case == "total-mismatch")
                return httpx.Response(200, json={
                    "code": "0", "data": {"totalSize": total, "totalPage": 1, "knowledgeList": sse_items},
                })
            case "GET", "www.szse.cn":
                return httpx.Response(200, text=szse)
            case _:
                pytest.fail(f"Unexpected archive request: {request.method} {request.url}")

    client = httpx.Client
    monkeypatch.setattr(backfill.httpx, "Client", lambda **kwargs: client(transport=httpx.MockTransport(reply), **kwargs))
    backfill.main()
    stdout = capsys.readouterr().out
    manifest = json.loads((backfill.OUT / "manifest.json").read_text(encoding="utf-8"))
    counts = {name: result["duplicate_rows"] for name, result in manifest["sources"].items()}
    print(f"{case}: status={manifest['status']}, duplicates={counts}, SSE mismatch={'SSE staging mismatch:' in stdout}")
    assert counts == {"csrc": 0, "cfa": 0, "sse": int(case == "duplicate"), "szse": 0}
    assert manifest["status"] == ("complete" if case == "revisions" else "partial")
    assert ("SSE staging mismatch:" in stdout) == (case != "revisions")
    assert manifest["sources"]["sse"]["search_total_matches_staged"] == (case != "total-mismatch")
    for name, result in manifest["sources"].items():
        assert result["unique_urls"] == 1 and result["pages"][0]["duplicate_rows"] == counts[name]
    for name in ("clean_supplement", "clean_corpus"):
        result = manifest[name]
        assert (result["rows"], result["staged_records"], result["unique_urls"], result["duplicate_rows"]) == (9, 9, 4, 0)

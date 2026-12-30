import json
import runpy
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

import backfill.cninfo as backfill


def test_board_of_maps_security_prefixes():
    assert backfill.board_of("600519") == "cn-sse-announcements"
    assert backfill.board_of("688001") == "cn-sse-announcements"
    assert backfill.board_of("000001") == "cn-szse-announcements"
    assert backfill.board_of("300750") == "cn-szse-announcements"
    assert backfill.board_of("430047") == "cn-bjse-announcements"
    assert backfill.board_of("999999") == "cn-cninfo-announcement"


def test_parse_announcement_builds_absolute_pdf_url_and_day():
    item = {
        "announcementId": "1225694301",
        "secCode": "600525",
        "announcementTitle": "关于<em>终止</em>发行公告",
        "announcementTime": 1795795200000,
        "adjunctUrl": "finalpage/2026-11-27/1225694225.PDF",
    }
    parsed = backfill.parse_announcement(item)
    assert parsed["id"] == "1225694301"
    assert parsed["url"] == "http://static.cninfo.com.cn/finalpage/2026-11-27/1225694225.PDF"
    assert parsed["title"] == "关于终止发行公告"
    assert parsed["board"] == "cn-sse-announcements"
    assert parsed["day"].startswith("2026-11-2")


def test_parse_announcement_skips_incomplete_hits():
    assert backfill.parse_announcement({"secCode": "600519"}) is None
    assert backfill.parse_announcement(
        {"announcementId": "1", "secCode": "600519", "adjunctUrl": "a.pdf",
         "announcementTime": 1795795200000}
    )["title"] == ""


def test_query_announcements_posts_the_date_window(monkeypatch):
    seen = {}

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"totalAnnouncement": 7, "announcements": []}

    class FakeClient:
        def post(self, url, data=None, headers=None):
            seen["url"] = url
            seen["data"] = data
            return FakeResponse()

    payload = backfill.query_announcements(FakeClient(), "2026-11-01", "2026-11-29", page=3)
    assert payload["totalAnnouncement"] == 7
    assert seen["data"]["seDate"] == "2026-11-01~2026-11-29"
    assert seen["data"]["pageNum"] == 3


def test_fetch_batch_drops_announcements_without_text(monkeypatch):
    monkeypatch.setattr(
        backfill, "extract_text", lambda url, timeout=180: "body" if "good" in url else ""
    )
    items = [
        {"id": "1", "url": "http://x/good.pdf", "title": "t", "board": "b", "day": "2026-11-27",
         "code": "600000"},
        {"id": "2", "url": "http://x/bad.pdf", "title": "t", "board": "b", "day": "2026-11-27",
         "code": "600001"},
    ]
    rows = backfill.fetch_batch(items, workers=1)
    assert len(rows) == 1
    assert rows[0]["created_at"] == "2026-11-27"
    assert rows[0]["text"] == "body"
    assert rows[0]["uid"] == "600000"


def test_staged_ids_reads_existing_rows(tmp_path):
    import pyarrow as pa
    import pyarrow.parquet as pq

    from nmd_runtime.scrape import SCHEMA

    folder = tmp_path / "2026-11"
    folder.mkdir()
    row = {
        "code": "abc", "url": "u", "board": "b", "title": "t", "floor": 1, "uid": "",
        "author": "", "created_at": "2026-11-27", "text": "x", "n_img": 0, "source": "pdf",
    }
    pq.write_table(pa.Table.from_pylist([row], schema=SCHEMA), folder / "part-1.parquet")
    assert backfill.staged_ids(tmp_path) == {"abc"}


def test_fetch_within_stops_at_the_deadline_and_keeps_finished_chunks(monkeypatch, tmp_path):
    clock = {"now": 0.0}

    def fake_fetch_batch(items, workers=4):
        clock["now"] += 1.0
        return [
            {"code": item["id"], "url": item["url"], "board": "b", "title": "t", "floor": 1,
             "uid": item["code"], "author": "", "created_at": item["day"], "text": "body",
             "n_img": 0, "source": "pdf"}
            for item in items
        ]

    monkeypatch.setattr(backfill, "fetch_batch", fake_fetch_batch)
    monkeypatch.setattr(backfill.time, "monotonic", lambda: clock["now"])

    items = [
        {"id": str(index), "url": f"http://x/{index}.pdf", "title": "t", "board": "b",
         "day": "2026-11-27", "code": "600000"}
        for index in range(backfill.CHUNK_SIZE * 3)
    ]
    rows, attempted, written = backfill.fetch_within(items, workers=1, deadline=2.0, outdir=tmp_path)

    assert attempted == backfill.CHUNK_SIZE * 2
    assert len(rows) == backfill.CHUNK_SIZE * 2
    assert len(written) == 2
    assert backfill.staged_ids(tmp_path) == {str(i) for i in range(backfill.CHUNK_SIZE * 2)}


@pytest.mark.parametrize("failure", ["timeout", "cannot launch", "nonzero", "blank"])
def test_extract_text_reports_bounded_pdf_failure(monkeypatch, capsys, failure):
    url = "http://static.cninfo.com.cn/finalpage/2026-11-27/1225694225.PDF"
    detail = b"extractor detail \xff\n" + b"x" * 5000 + b"omitted tail"

    def failed_extractor(args, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired(args, kwargs["timeout"], stderr=detail)
        if failure == "cannot launch":
            raise OSError("cannot start executable " + "x" * 5000 + "omitted tail")
        return subprocess.CompletedProcess(
            args, 7 if failure == "nonzero" else 0, stdout=b" \n\t", stderr=detail
        )

    monkeypatch.setattr(backfill.subprocess, "run", failed_extractor)

    assert backfill.extract_text(url, timeout=2) == ""
    captured = capsys.readouterr()
    assert captured.out == ""
    assert url in captured.err
    assert failure in captured.err.lower()
    expected_detail = (
        "cannot start executable" if failure == "cannot launch" else "extractor detail \ufffd"
    )
    assert expected_detail in captured.err
    if failure == "nonzero":
        assert captured.err.startswith(f"pagesift nonzero exit 7: {url}: ")
    if failure == "timeout":
        assert captured.err.startswith(f"pagesift timeout after 2s: {url}: ")
    assert "omitted tail" not in captured.err
    assert len(captured.err) < 1400


def test_extract_text_preserves_successful_markdown(monkeypatch, capsys):
    body = "# 公告\n\n正文\n"
    monkeypatch.setattr(
        backfill.subprocess, "run",
        lambda args, **kwargs: subprocess.CompletedProcess(
            args, 0, stdout=body.encode("utf-8"), stderr=b""
        ),
    )
    assert backfill.extract_text("http://static.cninfo.com.cn/document.PDF") == body
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("ids", "expected_status", "attempted", "extracted"),
    [
        (["bad"], 1, 1, 0),
        ([], 0, 0, 0),
        (["prior"], 0, 0, 0),
        (["bad", "good"], 0, 2, 1),
        (["good"], 0, 1, 1),
    ],
)
def test_cli_retains_manifest_and_prior_parquet_offline(
    monkeypatch, tmp_path, capsys, ids, expected_status, attempted, extracted
):
    # Copy outside the repo so the real CLI's ROOT and default staging stay isolated.
    script = tmp_path / "backfill" / "cninfo.py"
    script.parent.mkdir(parents=True)
    shutil.copyfile(backfill.__file__, script)
    out = tmp_path / "data" / "staging" / "cninfo"
    prior = backfill.write_rows(
        [{"code": "prior", "url": "u", "board": "b", "title": "t", "floor": 1,
          "uid": "", "author": "", "created_at": "2026-11-27", "text": "prior body",
          "n_img": 0, "source": "pdf"}],
        out,
    )
    original = prior.read_bytes()
    hits = [
        {"announcementId": item_id, "secCode": "600519", "announcementTitle": "公告",
         "announcementTime": 1795795200000, "adjunctUrl": f"finalpage/{item_id}.PDF"}
        for item_id in ids
    ]
    real_client = httpx.Client
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200, json={"totalAnnouncement": len(hits), "announcements": hits}
        )
    )
    monkeypatch.setattr(
        httpx, "Client", lambda **kwargs: real_client(transport=transport, **kwargs)
    )

    def offline_extractor(args, **kwargs):
        good = args[2].endswith("/good.PDF")
        return subprocess.CompletedProcess(
            args, 0 if good else 7, stdout=b"body" if good else b"",
            stderr=b"" if good else b"fixture extractor failure",
        )

    monkeypatch.setattr(subprocess, "run", offline_extractor)
    monkeypatch.setattr(
        sys, "argv", [str(script), "--start", "2026-11-01", "--end", "2026-11-29",
                      "--pages", "1", "--workers", "1"]
    )
    status = 0
    try:
        runpy.run_path(str(script), run_name="__main__")
    except SystemExit as exc:
        status = exc.code

    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    captured = capsys.readouterr()
    assert json.loads(captured.out) == manifest
    assert manifest["attempted"] == attempted
    assert manifest["extracted"] == extracted
    assert manifest["failed"] == attempted - extracted
    assert manifest["failed_ids"] == (["bad"] if "bad" in ids else [])
    assert len(manifest["paths"]) == extracted
    assert prior.read_bytes() == original
    assert backfill.staged_ids(out) == ({"prior", "good"} if extracted else {"prior"})
    assert all(Path(path).is_relative_to(out) for path in manifest["paths"])
    assert status == expected_status


def test_cli_stages_each_announcement_once_and_retries_only_failures(monkeypatch, tmp_path):
    script = tmp_path / "backfill" / "cninfo.py"
    script.parent.mkdir(parents=True)
    shutil.copyfile(backfill.__file__, script)
    out = tmp_path / "data" / "staging" / "cninfo"
    pages = {1: ["good", "good", "retry"], 2: ["good", "retry"], 3: []}

    def listing(request):
        page = int(parse_qs(request.content.decode())["pageNum"][0])
        return httpx.Response(200, json={"announcements": [
            {"announcementId": item_id, "secCode": "600519", "announcementTitle": "公告",
             "announcementTime": 1795795200000, "adjunctUrl": f"finalpage/{item_id}.PDF"}
            for item_id in pages[page]
        ]})

    real_client = httpx.Client
    transport = httpx.MockTransport(listing)
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
    monkeypatch.setattr(backfill.time, "sleep", lambda _: None)
    retry_ready = False

    def extract(args, **kwargs):
        body = b"full text" if retry_ready or args[2].endswith("/good.PDF") else b""
        return subprocess.CompletedProcess(args, 0, stdout=body, stderr=b"")

    monkeypatch.setattr(subprocess, "run", extract)
    monkeypatch.setattr(sys, "argv", [
        str(script), "--start", "2026-11-01", "--end", "2026-11-29",
        "--pages", "3", "--limit", "4", "--workers", "1",
    ])

    def run_cli():
        with pytest.raises(SystemExit) as exc:
            runpy.run_path(str(script), run_name="__main__")
        assert exc.value.code == 0
        return json.loads((out / "manifest.json").read_text(encoding="utf-8"))

    def staged_rows():
        return sorted(
            (row["code"], row["text"])
            for path in out.rglob("*.parquet")
            for row in backfill.pq.read_table(path, columns=["code", "text"]).to_pylist()
        )

    first = run_cli()
    assert first["attempted"] == 2
    assert first["failed_ids"] == ["retry"]
    assert staged_rows() == [("good", "full text")]

    retry_ready = True
    second = run_cli()
    assert second["attempted"] == 1
    assert second["failed_ids"] == []
    assert staged_rows() == [("good", "full text"), ("retry", "full text")]

    third = run_cli()
    assert third["attempted"] == 0
    assert staged_rows() == [("good", "full text"), ("retry", "full text")]

import backfill.cninfo as _cninfo_mod


def test_backfill_cninfo_parse_announcement_uses_cst_not_host_tz():
    # 2026-11-26 16:30:00 UTC == 2026-11-27 00:30:00 +08:00 (CST)
    from datetime import datetime, timezone
    ts_ms = int(datetime(2026, 11, 26, 16, 30, 0, tzinfo=timezone.utc).timestamp() * 1000)
    parsed = _cninfo_mod.parse_announcement({
        "announcementId": "1225999001",
        "secCode": "600519",
        "adjunctUrl": "finalpage/2026-11-27/1225999001.PDF",
        "announcementTitle": "<em>测试</em>公告",
        "announcementTime": ts_ms,
    })
    assert parsed is not None
    assert parsed["day"] == "2026-11-27"
    assert parsed["title"] == "测试公告"

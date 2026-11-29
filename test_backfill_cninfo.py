import backfill_cninfo as backfill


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

    from scrape import SCHEMA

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

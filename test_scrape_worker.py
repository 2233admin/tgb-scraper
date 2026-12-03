from pathlib import Path
import sys

import httpx
import pyarrow.parquet as pq
import pytest

import scrape
import worker


def make_row(code: str = "code-1") -> dict:
    return {
        "code": code,
        "url": f"https://www.tgb.cn/a/{code}",
        "board": "bbs",
        "title": "title",
        "floor": 1,
        "uid": "uid",
        "author": "author",
        "created_at": "2026-12-03 10:00",
        "text": "text",
        "n_img": 0,
        "source": "html",
    }


def test_run_board_records_the_board_with_each_seen_row(tmp_path, monkeypatch):
    db = scrape.open_state(tmp_path / "state.db")
    monkeypatch.setattr(scrape, "list_codes", lambda *args, **kwargs: ["code-1"])
    monkeypatch.setattr(scrape, "fetch_one", lambda *args, **kwargs: [make_row()])

    scrape.run_board(
        "bbs",
        1,
        object(),
        scrape.Limiter(0),
        db,
        tmp_path,
        1,
    )

    assert db.execute("SELECT code, floor, board FROM seen").fetchall() == [
        ("code-1", 1, "bbs")
    ]
    assert list((tmp_path / "data" / "parquet" / "board=bbs").rglob("*.parquet"))


def test_flush_keeps_both_batches_when_called_twice_in_one_second(tmp_path, monkeypatch):
    monkeypatch.setattr(scrape.time, "strftime", lambda *args: "20261203-190000")

    first_path = scrape.flush([make_row("code-1")], tmp_path)[0]
    second_path = scrape.flush([make_row("code-2")], tmp_path)[0]

    assert first_path != second_path
    assert pq.read_table(first_path).column("code").to_pylist() == ["code-1"]


def test_flush_does_not_publish_a_partial_part_file(tmp_path, monkeypatch):
    def fail_after_partial_write(table, path, **kwargs):
        Path(path).write_bytes(b"partial parquet")
        raise OSError("interrupted")

    monkeypatch.setattr(scrape.pq, "write_table", fail_after_partial_write)

    with pytest.raises(OSError, match="interrupted"):
        scrape.flush([make_row()], tmp_path)

    assert not list(tmp_path.rglob("part-*.parquet"))


def test_list_codes_raises_a_transport_failure():
    def unavailable(url, timeout):
        request = httpx.Request("GET", url)
        raise httpx.ConnectError("board unavailable", request=request)

    class Client:
        get = staticmethod(unavailable)

    with pytest.raises(httpx.ConnectError, match="board unavailable"):
        scrape.list_codes("bbs", 1, Client(), scrape.Limiter(0))


def test_list_codes_keeps_a_404_as_an_empty_board():
    class Client:
        def get(self, url, timeout):
            request = httpx.Request("GET", url)
            return httpx.Response(404, request=request)

    assert scrape.list_codes("bbs", 1, Client(), scrape.Limiter(0)) == []


def test_worker_stops_after_five_consecutive_empty_pages(tmp_path, monkeypatch):
    db = scrape.open_state(tmp_path / "state.db")
    db.execute("CREATE TABLE cursor(board TEXT PRIMARY KEY, next_page INT)")
    db.execute("INSERT INTO cursor VALUES ('bbs', 1)")
    db.commit()
    claimed_pages = []

    def claim_page(db, board):
        claimed_pages.append(len(claimed_pages) + 1)
        return worker.Claim(len(claimed_pages), f"token-{len(claimed_pages)}")

    monkeypatch.setattr(worker, "open_state", lambda path: db)
    monkeypatch.setattr(worker, "claim", claim_page)
    monkeypatch.setattr(worker, "list_codes", lambda *args, **kwargs: [])
    monkeypatch.setattr(worker, "finish_page", lambda *args, **kwargs: (0, 0))
    monkeypatch.setattr(sys, "argv", ["worker.py", "--board", "bbs", "--anon", "--max-pages", "6"])

    worker.main()

    assert claimed_pages == [1, 2, 3, 4, 5]

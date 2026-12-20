from pathlib import Path
import sys

import httpx
import pyarrow.parquet as pq
import pytest

import nmd_runtime.scrape as scrape
import nmd_runtime.worker as worker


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


def test_list_codes_keeps_a_404_as_an_empty_board():
    class Client:
        def get(self, url, timeout):
            request = httpx.Request("GET", url)
            return httpx.Response(404, request=request)

    assert scrape.list_codes("bbs", 1, Client(), scrape.Limiter(0)) == []



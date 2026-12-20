import sys
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import nmd_runtime.prepare as prepare
from nmd_runtime.scrape import SCHEMA


@pytest.fixture
def run_prepare(tmp_path, monkeypatch):
    monkeypatch.setattr(prepare, "SRC", tmp_path / "parquet")
    monkeypatch.setattr(prepare, "CNINFO", tmp_path / "staging" / "cninfo", raising=False)
    monkeypatch.setattr(prepare, "DST", tmp_path / "prepared")
    monkeypatch.setattr(prepare, "STATE", tmp_path / "prep_state.db")

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["prepare.py", *args])
        prepare.main()
        return [
            row
            for file in sorted(prepare.DST.rglob("*.parquet"))
            for row in pq.read_table(file).to_pylist()
        ]

    return run


def write_input(path, code, text, *, floor=1, board="bbs", source="html"):
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "code": code, "url": f"https://example.com/{code}", "board": board,
        "title": "测试标题", "floor": floor, "uid": "", "author": "",
        "created_at": "2026-11-27", "text": text, "n_img": 0, "source": source,
    }
    pq.write_table(pa.Table.from_pylist([row], schema=SCHEMA), path)


def test_two_batches_in_the_same_second_both_remain_readable(run_prepare, monkeypatch):
    monkeypatch.setattr(prepare, "time", SimpleNamespace(strftime=lambda _: "20261127-120000"))
    write_input(prepare.SRC / "first.parquet", "first", "第一批需要完整保留的正文。")
    run_prepare()
    write_input(prepare.SRC / "second.parquet", "second", "第二批也需要完整保留的正文。")

    assert sorted(row["code"] for row in run_prepare()) == ["first", "second"]


def test_forced_replay_keeps_only_one_copy_of_each_floor(run_prepare, monkeypatch):
    stamps = iter(["20261127-120000", "20261127-120001"])
    monkeypatch.setattr(prepare, "time", SimpleNamespace(strftime=lambda _: next(stamps)))
    write_input(prepare.SRC / "original.parquet", "thread", "这是原帖的完整正文。")
    run_prepare()
    write_input(prepare.SRC / "reply.parquet", "thread", "这是不同楼层的完整回复。", floor=2)

    assert sorted((row["code"], row["floor"]) for row in run_prepare("--force")) == [
        ("thread", 1), ("thread", 2),
    ]


def test_cninfo_pdf_is_kept_but_listing_on_same_board_is_not(run_prepare):
    board = "cn-sse-announcements"
    write_input(prepare.SRC / "listing.parquet", "list-hash", "测试公司（600000）",
                board=board, source="json")
    body = "董事会审议通过本次关于投资事项的议案。"
    write_input(prepare.CNINFO / "pdf.parquet", "1225689542", body, board=board, source="pdf")

    assert [(row["code"], row["text"]) for row in run_prepare()] == [("1225689542", body)]

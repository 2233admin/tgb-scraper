import sqlite3
import sys
from collections import Counter
from contextlib import closing
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import prepare


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    src, dst, state = (tmp_path / name for name in ("raw", "prepared", "state.db"))
    monkeypatch.setattr(prepare, "SRC", src)
    monkeypatch.setattr(prepare, "DST", dst)
    monkeypatch.setattr(prepare, "STATE", state)
    monkeypatch.setattr(prepare, "time", SimpleNamespace(strftime=lambda _: "20261125-120000"))

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["prepare.py", *args])
        prepare.main()

    return src, dst, state, run


def raw_row(**overrides):
    return {"code": "article", "floor": 1, "board": "feed-a", "source": "rss",
            "url": "https://example.invalid/a?ref=origin", "created_at": "2026-11-25 10:01:02.003",
            "title": "News title", "text": "Release details [draft]", **overrides}


def write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), path)


def stored_rows(dst):
    rows = []
    for path in dst.rglob("*.parquet"):
        with pq.ParquetFile(path) as part:
            rows.extend(part.read().to_pylist())
    return rows


def test_preserves_news_content_and_observation_boundaries(isolated):
    src, dst, _, run = isolated
    base = raw_row()
    distinct = [
        base, raw_row(text="Release details [final]"), raw_row(title="Revised title"),
        raw_row(board="feed-b"), raw_row(source="html"),
        raw_row(url="https://example.invalid/a?ref=other"),
        raw_row(created_at="2026-11-25 10:01:02.004"),
    ]
    write_rows(src / "board=news" / "one.parquet", distinct + [
        raw_row(code="other-collector-code", title=" News\n title ", text="Release\t details [draft] "),
        raw_row(),
    ])
    run()
    run("--force")
    columns = ("board", "source", "url", "created_at", "title")
    rows = stored_rows(dst)
    assert Counter(tuple(r[k] for k in columns) for r in rows) == Counter(
        tuple(r[k] for k in columns) for r in distinct
    )
    assert {r["text"] for r in rows} == {"Release details"}
    assert len({r["content_sha256"] for r in rows}) == 3


def test_missing_news_metadata_and_legacy_state_do_not_hide_new_content(isolated):
    src, dst, state, run = isolated
    old = raw_row(text="Legacy body already stored")
    old.pop("url")
    write_rows(dst / "2026-11" / "legacy.parquet", [old])
    raw_old = src / "board=news" / "legacy.parquet"
    write_rows(raw_old, [raw_row(text=old["text"])])
    st = raw_old.stat()
    with closing(sqlite3.connect(state)) as db, db:
        db.execute("CREATE TABLE files(path TEXT PRIMARY KEY, mtime REAL, size INT)")
        db.execute("INSERT INTO files VALUES (?, ?, ?)", (str(raw_old), st.st_mtime, st.st_size))
        db.execute("CREATE TABLE seen(code TEXT PRIMARY KEY)")
        db.execute("INSERT INTO seen VALUES (?)", (old["code"],))
    missing = raw_row(text="New content with incomplete metadata")
    del missing["url"], missing["created_at"]
    write_rows(src / "board=news" / "new.parquet", [
        missing, missing, dict(missing, text="Revised content with incomplete metadata"),
    ])
    run()
    rows = stored_rows(dst)
    assert Counter((r.get("url"), r["created_at"], r["text"]) for r in rows) == Counter([
        (None, old["created_at"], old["text"]),
        (None, None, missing["text"]),
        (None, None, "Revised content with incomplete metadata"),
    ])
    with pq.ParquetFile(dst / "2026-11" / "legacy.parquet") as part:
        assert "url" not in part.schema_arrow.names


def test_non_news_keeps_code_floor_identity_and_existing_cleanup(isolated):
    src, dst, _, run = isolated
    base = raw_row(board="news", text="Forum body [draft] https://example.invalid/inside")
    write_rows(src / "board=bbs" / "one.parquet", [base, dict(base, floor=2)])
    run()
    write_rows(src / "board=bbs" / "two.parquet", [
        dict(base, text="changed forum text"), dict(base, floor=3),
    ])
    run("--force")
    assert sorted((r["floor"], r["text"]) for r in stored_rows(dst)) == [
        (1, "Forum body"), (2, "Forum body"), (3, "Forum body"),
    ]


def test_failed_part_write_leaves_checkpoint_available_for_retry(isolated, monkeypatch):
    src, dst, state, run = isolated
    write_rows(src / "board=news" / "one.parquet", [raw_row()])

    def partial_write(table, path, **kwargs):
        path.write_bytes(b"partial")
        raise OSError("failed part write")

    with monkeypatch.context() as m:
        m.setattr(pq, "write_table", partial_write)
        with pytest.raises(OSError, match="failed part write"):
            run()
    assert not any(p.is_file() for p in dst.rglob("*"))
    with closing(sqlite3.connect(state)) as db:
        assert db.execute("SELECT COUNT(*) FROM files").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM seen").fetchone() == (0,)
    run()
    assert [(r["code"], r["url"]) for r in stored_rows(dst)] == [("article", raw_row()["url"])]

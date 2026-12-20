import sqlite3
import sys
from collections import Counter
from contextlib import closing
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import nmd_runtime.prepare as prepare


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    src, dst, state = (tmp_path / name for name in ("raw", "prepared", "state.db"))
    monkeypatch.setattr(prepare, "SRC", src)
    monkeypatch.setattr(prepare, "CNINFO", tmp_path / "cninfo", raising=False)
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
    src, dst, _, run = isolated
    write_rows(src / "board=news" / "one.parquet", [raw_row()])

    def partial_write(table, path, **kwargs):
        path.write_bytes(b"partial")
        raise OSError("failed part write")

    with monkeypatch.context() as m:
        m.setattr(pq, "write_table", partial_write)
        with pytest.raises(OSError, match="failed part write"):
            run()
    assert not any(p.is_file() for p in dst.rglob("*"))
    run()
    assert [(r["code"], r["url"]) for r in stored_rows(dst)] == [("article", raw_row()["url"])]


def test_complete_sample_adds_late_source_in_place_without_cleaning_identity(isolated):
    src, dst, _, run = isolated
    folder = src / "board=news"
    first = raw_row(text="Official body [13.9]\r\nSecond paragraph", body_complete=True)
    late = dict(first, code="late", board="feed-b", source="html", url="https://example.invalid/b",
                created_at="2026-12-02 01:02:03", text=" Official body [13.9]\nSecond paragraph ")
    write_rows(folder / "first.parquet", [first])
    run()
    part, = dst.rglob("part-complete-*.parquet")
    initial, = stored_rows(dst)
    assert initial["sample_id"]
    assert initial["title"] == first["title"]
    assert initial["text"] == "Official body [13.9]\nSecond paragraph"
    assert initial["source_observations"][0]["observation_key"] != initial["sample_id"]
    changed = [
        dict(first, text=first["text"].replace("[13.9]", "[14.2]")),
        dict(first, title="Official news summary revised"),
        dict(first, code="missing", url="https://example.invalid/unknown", body_complete=False),
        dict(first, code="unknown", url="https://example.invalid/legacy", body_complete=None),
    ]
    write_rows(folder / "late.parquet", [late, late, *changed])
    run()
    run("--force")
    rows = stored_rows(dst)
    samples = {row["sample_id"]: row for row in rows if row.get("sample_id")}
    assert len(rows) == 5 and len(samples) == 3
    assert {row["text"] for row in samples.values()} == {
        "Official body [13.9]\nSecond paragraph", "Official body [14.2]\nSecond paragraph",
    }
    current = samples[initial["sample_id"]]
    assert current["url"] == first["url"]
    assert [(o["board"], o["source"], o["url"], o["created_at"]) for o in current["source_observations"]] == [
        tuple(first[k] for k in ("board", "source", "url", "created_at")),
        tuple(late[k] for k in ("board", "source", "url", "created_at")),
    ]
    assert len({o["observation_key"] for o in current["source_observations"]}) == 2
    assert part.is_file()
    assert {r["url"] for r in rows if not r.get("sample_id")} == {r["url"] for r in changed[-2:]}


@pytest.mark.parametrize("late", [False, True])
def test_completed_parquet_is_authority_after_checkpoint_rollback(isolated, monkeypatch, late):
    src, dst, _, run = isolated
    first = raw_row(text="A verifiably complete official announcement", body_complete=True)
    path = src / "board=news" / "sample.parquet"
    write_rows(path, [first])
    if late:
        run()
        path = path.with_name("late.parquet")
        write_rows(path, [dict(first, board="feed-b", url="https://example.invalid/late")])
    connect = sqlite3.connect

    class AbortCommit(sqlite3.Connection):
        def __exit__(self, exc_type, *exc):
            if exc_type is None:
                self.rollback()
                raise OSError("checkpoint commit interrupted")
            return super().__exit__(exc_type, *exc)

    with monkeypatch.context() as m:
        m.setattr(sqlite3, "connect", lambda *args, **kwargs: connect(*args, factory=AbortCommit, **kwargs))
        with pytest.raises(OSError, match="checkpoint commit interrupted"):
            run()
    part, = dst.rglob("part-complete-*.parquet")
    before = part.read_bytes()
    run()
    row, = stored_rows(dst)
    assert [o["board"] for o in row["source_observations"]] == (["feed-a", "feed-b"] if late else ["feed-a"])
    assert list(dst.rglob("part-complete-*.parquet")) == [part]
    assert part.read_bytes() == before

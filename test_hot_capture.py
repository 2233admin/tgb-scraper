import json
from copy import deepcopy

import pytest

import acquisition_cache
import hot_crawler as hot


@pytest.fixture
def captures(monkeypatch):
    calls = []

    def capture(db_path, source, rows, *, stage, scope="", error=None):
        calls.append((db_path, source, stage, scope, deepcopy(rows), error))
        return "receipt"

    monkeypatch.setattr(acquisition_cache, "capture", capture)
    monkeypatch.setattr(hot, "last_trading_day", lambda: "2026-12-01")
    return calls


def test_capture_keeps_records_lost_in_mapping_and_merge(tmp_path, monkeypatch, captures):
    raw = [{"id": 7, "title": "first", "rank": 1}, {"id": 9, "rank": 2},
           {"id": 7, "title": "first", "rank": 1}, {"id": 7, "title": "last"}]
    payload = {"entries": raw, "data": [], "request": {"headers": {"X-Private": "fixture"}}}
    monkeypatch.setattr(hot, "run_opencli", lambda *_: payload)
    job = hot.Job(id="feed", argv=["feed"], board="board", fields={"title": "title"},
                  records="entries", key="id")

    result = hot.run_job(job, tmp_path)

    assert captures == [(tmp_path / "acquisition-cache.sqlite3", "hot:feed", "opencli_records",
                         "", raw, None)]
    assert (result["records"], result["rows"]) == (4, 3)
    assert [r["title"] for r in hot.load_rows("board", tmp_path)] == ["last"]


@pytest.mark.parametrize("workers", [1, 3])
def test_each_keyword_attempt_has_its_own_outcome(tmp_path, monkeypatch, captures, workers):
    words = ["decode", "missing", "nonrecords", "empty", "good", "good"]

    def run(argv, timeout):
        word = argv[-1]
        if word == "decode":
            raise json.JSONDecodeError("private detail", "private response", 0)
        if word == "missing":
            return {"data": {"unexpected": []}, "request": {"headers": {"X-Private": "fixture"}}}
        if word == "nonrecords":
            return [None, "not a record"]
        if word == "empty":
            return {"data": []}
        return {"items": [None, {"title": word}]}

    monkeypatch.setattr(hot, "run_opencli", run)
    job = hot.Job(id="search", argv=["search", "{keyword}"], board="board",
                  fields={"title": "title"}, keywords=words)
    result = hot.run_job(job, tmp_path, keyword_workers=workers)

    assert all(c[:3] == (tmp_path / "acquisition-cache.sqlite3", "hot:search", "opencli_records")
               for c in captures)
    assert sorted((c[3:] for c in captures), key=lambda c: c[0]) == [
        ("decode", None, "JSONDecodeError"), ("empty", [], None),
        ("good", [{"title": "good"}], None), ("good", [{"title": "good"}], None),
        ("missing", None, "ValueError"), ("nonrecords", None, "ValueError"),
    ]
    assert set(result["errors"]) == {"decode", "missing", "nonrecords"}
    assert result["rows_per_keyword"] == {"empty": 0, "good": 1}
    assert result["rows"] == 2


@pytest.mark.parametrize("fails_in", ["render_argv", "run_opencli", "build_rows"])
def test_default_store_captures_only_acquisition_outcome(monkeypatch, captures, fails_in):
    def fail(*args, **kwargs):
        raise RuntimeError("private failure detail")

    monkeypatch.setattr(hot, "run_opencli", lambda *_: [{"id": 7}])
    monkeypatch.setattr(hot, fails_in, fail)
    job = hot.Job(id="plain", argv=["plain"], board="board")
    with pytest.raises(RuntimeError, match="private failure detail"):
        hot.run_job(job)

    prefix = (hot.STORE.parent / "acquisition-cache.sqlite3", "hot:plain", "opencli_records", "")
    if fails_in == "render_argv":
        assert captures == []
    elif fails_in == "run_opencli":
        assert captures == [(*prefix, None, "RuntimeError")]
    else:
        assert captures == [(*prefix, [{"id": 7}], None)]


@pytest.mark.parametrize("selector,payload,expected", [
    ("data", {"data": None, "items": [{"title": "B"}]}, None),
    ("entries", {"data": [{"title": "B"}]}, None),
    ("entries", [{"title": "B"}], None),
    ("data", {"items": [{"title": "B"}], "result": []}, None),
    ("data", {"data": [], "items": [{"title": "B"}]}, []),
    ("entries", {"entries": [{"title": "A"}], "items": [{"title": "B"}]}, [{"title": "A"}]),
    ("data", {"items": [{"title": "A"}]}, [{"title": "A"}]),
    ("data", [{"title": "A"}], [{"title": "A"}]),
])
def test_capture_does_not_substitute_sibling_list(tmp_path, monkeypatch, selector, payload, expected):
    monkeypatch.setattr(hot, "last_trading_day", lambda: "2026-12-01")
    monkeypatch.setattr(hot, "run_opencli", lambda *_: payload)
    job = hot.Job(id="wire", argv=["wire", "{keyword}"], board="wire", records=selector,
                  fields={"title": "title"}, keywords=["copper"])
    result = hot.run_job(job, tmp_path)
    db = tmp_path / "acquisition-cache.sqlite3"
    batch, = acquisition_cache.recent(db, "hot:wire")
    saved = acquisition_cache.replay(db, batch["id"])
    outcome = "error" if expected is None else ("captured" if expected else "empty")
    assert (saved["scope"], saved["outcome"], saved["rows"]) == ("copper", outcome, expected)
    assert ("copper" in result["errors"]) == (expected is None)
    assert [r["title"] for r in hot.load_rows("wire", tmp_path)] == [r["title"] for r in (expected or [])]

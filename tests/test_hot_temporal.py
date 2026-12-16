"""Temporal evidence for the two verified flash jobs (offline, no production calls).

Only the jobs that opt in with a configured UTC offset are journaled. These
tests use the real run_job/observe_rows/save_rows path on a temp store with a
stubbed opencli payload — no mocked journal, no echoed spy.
"""
import hashlib
import json
import sqlite3
from pathlib import Path

import hot_crawler as hot
import hot_rows as mapping
from news_temporal import TIME_FIELDS, publication

FLASH_IDS = {"eastmoney-kuaixun", "sinafinance-news"}


def _sina_job(**overrides):
    base = dict(
        id="sinafinance-news",
        argv=["sinafinance", "news"],
        board="cn-sina-flash",
        fields={"title": "content", "text": "content", "date": "time",
                "uid": "id", "url": "url"},
        key="id",
        date="source",
        timezone="+08:00",
    )
    base.update(overrides)
    return hot.Job(**base)


def _payload():
    return {"data": [
        {"content": "首条", "time": "2026-11-29 19:50:30",
         "id": "u1", "url": "https://example/1"},
        {"content": "次条", "time": "2026-11-29 19:51:05",
         "id": "u2", "url": "https://example/2"},
    ]}


def _db_texts(db_path):
    """Every stored value in the observation log, as strings."""
    connection = sqlite3.connect(db_path)
    try:
        texts = set()
        for table in ("news_time_state", "news_time_versions"):
            for row in connection.execute(f"select * from {table}"):
                texts.update(str(value) for value in row)
        return texts
    finally:
        connection.close()


def _digest(board, scope, key):
    return hashlib.sha1(f"{board}|{scope}|{key}".encode("utf-8")).hexdigest()[:12]


def test_only_two_verified_flash_jobs_opt_in():
    payload = json.loads((Path(hot.__file__).parent / "crawlers.json").read_text(encoding="utf-8"))
    zoned = {job["id"] for job in payload["jobs"] if job.get("timezone") == "+08:00"}
    assert zoned == FLASH_IDS


def test_origin_key_qualification_uses_raw_record():
    job = _sina_job()
    both = {"content": "t", "time": "2026-11-29 19:50:30",
            "id": "u1", "url": "https://example/1"}
    assert mapping._origin_key_for(job, both) == "id:u1"  # upstream id wins over url
    assert mapping._origin_key_for(job, {"content": "t", "url": "https://example/2"}) == \
        "url:https://example/2"
    assert mapping._origin_key_for(job, {"content": "t", "url": "/relative/path"}) is None
    assert mapping._origin_key_for(job, {"content": "t"}) is None  # no code/title fallback


def test_origin_key_captured_before_keyword_uid_assignment():
    job = hot.Job(id="kw", argv=["x"], board="b", fields={"title": "title", "url": "url"},
                  key="url", date="source", timezone="+08:00", keywords=["白银"])
    rows = mapping.build_rows([{"title": "t", "url": "https://example/9"}], job, scope="白银")
    rows[0]["uid"] = "白银"  # what _run_keyword does after build_rows
    assert rows[0]["_origin_key"] == "url:https://example/9"


def test_legacy_membership_comes_from_the_shard(tmp_path):
    assert hot._existing_codes("cn-sina-flash", tmp_path) == set()
    row = {"code": "c1", "url": "", "board": "cn-sina-flash", "title": "t", "floor": 1,
           "uid": "", "author": "", "created_at": "2026-11-29 19:50", "text": "x",
           "n_img": 0, "source": "s"}
    hot.save_rows([row], "cn-sina-flash", tmp_path)
    assert hot._existing_codes("cn-sina-flash", tmp_path) == {"c1"}


def test_two_runs_journal_distinct_ids_and_upgrade_legacy(tmp_path, monkeypatch):
    job = _sina_job(board="cn-sina-flash")
    legacy_code = _digest(job.board, "", "u1")
    legacy = {"code": legacy_code, "url": "https://example/1", "board": job.board,
              "title": "旧", "floor": 1, "uid": "u1", "author": "",
              "created_at": "2026-11-29 19:50", "text": "旧文", "n_img": 0,
              "source": "sinafinance"}
    hot.save_rows([legacy], job.board, tmp_path)
    before = hot.load_rows(job.board, tmp_path)
    assert len(before) == 1
    assert all(before[0][name] is None for name in TIME_FIELDS)  # old shard: no evidence

    monkeypatch.setattr(hot, "run_opencli", lambda argv, timeout=180: _payload())
    first = hot.run_job(job, store=tmp_path)
    assert first["rows"] == 2
    second = hot.run_job(job, store=tmp_path)
    assert second["rows"] == 2

    stored = {row["uid"]: row for row in hot.load_rows(job.board, tmp_path)}
    assert set(stored) == {"u1", "u2"}  # distinct source ids, distinct rows
    assert stored["u1"]["created_at"] == "2026-11-29 19:50"  # legacy clock kept, not reinvented

    assert json.loads(stored['u1']['published_at_raw']) == '2026-11-29 19:50:30'
    assert stored['u1']['published_at'] == '2026-11-29T11:50:30+00:00'
    assert stored['u1']['first_seen_at'] is None  # missing historical receipt
    assert stored['u2']['first_seen_at'] is not None  # new since tracking began
    for row in stored.values():
        assert row['first_fetched_at'] is None and row['last_fetched_at'] is None
        assert not any(key.startswith("_") for key in row)

    texts = _db_texts(tmp_path / "observations.sqlite3")
    assert "hot:sinafinance-news" in texts
    assert "id:u1" in texts and "id:u2" in texts  # both distinct ids journaled


def test_no_journaling_when_only_fallback_key(tmp_path, monkeypatch):
    job = _sina_job(board="cn-sina-nokey")
    monkeypatch.setattr(hot, "run_opencli",
                        lambda argv, timeout=180: {"data": [{"content": "无名"}]})
    result = hot.run_job(job, store=tmp_path)
    assert result["rows"] == 1  # corpus still keeps the row
    stored = hot.load_rows(job.board, tmp_path)
    assert len(stored) == 1
    assert all(stored[0][name] is None for name in TIME_FIELDS)
    assert not (tmp_path / "observations.sqlite3").exists()  # never journaled


def test_unrelated_job_gets_no_clocks(tmp_path):
    feed = hot.Job(id="feed", argv=["xiaohongshu", "feed"], board="cn-feed",
                   fields={"title": "title"}, key="id", date="now")
    rows = mapping.build_rows([{"id": "abc", "title": "笔记"}], feed)
    assert rows[0]["created_at"] != ""
    assert not any(name in rows[0] for name in TIME_FIELDS)
    assert "_origin_key" not in rows[0] and "_observed_at" not in rows[0]

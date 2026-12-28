"""Tests for the read-only, scope-aware hot observation catalog (ported cleanly from PR #7)."""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from hot.observation_catalog import inventory

ROOT = Path(__file__).resolve().parent.parent


def test_scope_and_missing(tmp_path):
    config = tmp_path / "jobs.json"
    config.write_text(json.dumps({"jobs": [{"id": "search", "keywords": ["a", "b", "c"]}]}), encoding="utf-8")
    db = tmp_path / "cache.sqlite"
    assert all(r["state"] == "registered_unobserved" for r in inventory(config, db))
    assert not db.exists()
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE batches(id,source,scope,stage,captured_at,outcome,count,sha256)")
        conn.executemany(
            "INSERT INTO batches VALUES (?,?,?,?,?,?,?,?)",
            [
                ("1", "hot:search", "a", "opencli_records", "2026-01-01", "captured", 2, "hash"),
                ("2", "hot:search", "a", "opencli_records", "2026-01-02", "error", None, None),
                ("3", "hot:search", "b", "opencli_records", "2026-01-02", "empty", 0, "empty"),
                ("4", "hot:search", "c", "other", "2026-01-02", "captured", 1, "hash"),
            ],
        )
    before = db.read_bytes()
    a, b, c = inventory(config, db)
    assert db.read_bytes() == before
    assert a["state"] == "attempt_failed"
    assert a["last_nonempty"]["id"] == "1"
    assert b["state"] == "observed_empty"
    assert c["state"] == "registered_unobserved"
    assert all(r["historical_coverage"] == "unknown" for r in (a, b, c))


def test_duplicate_job_id_rejected_and_default_scope(tmp_path):
    bad = tmp_path / "dup.json"
    bad.write_text(json.dumps({"jobs": [{"id": "x"}, {"id": "x"}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate job id"):
        inventory(bad, tmp_path / "missing.db")

    ok = tmp_path / "single.json"
    ok.write_text(json.dumps({"jobs": [{"id": "toutiao-hot", "board": "toutiao", "market": "unscoped"}]}), encoding="utf-8")
    rows = inventory(ok, tmp_path / "missing.db")
    assert len(rows) == 1
    assert rows[0]["source"] == "hot:toutiao-hot"
    assert rows[0]["scope"] == ""


def test_cli_filters_and_optional_store_projection(tmp_path):
    config = tmp_path / "jobs.json"
    config.write_text(
        json.dumps({"jobs": [{"id": "board-a", "board": "b_a", "keywords": ["k1", "k2"]}]}),
        encoding="utf-8",
    )
    store = tmp_path / "hot"
    (store / "b_a").mkdir(parents=True)
    (store / "b_a" / "meta.json").write_text(
        json.dumps({"schema_version": "hot-board/1", "board": "b_a", "row_count": 7}),
        encoding="utf-8",
    )
    rows = inventory(config, tmp_path / "absent.db", store=store)
    assert all(r["projection"]["row_count"] == 7 for r in rows)

    proc = subprocess.run(
        [
            sys.executable, "-B", "-m", "hot.observation_catalog",
            "--config", str(config),
            "--db", str(tmp_path / "absent.db"),
            "--store", str(store),
            "--source", "hot:board-a",
            "--scope", "k2",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout)
    assert len(payload["rows"]) == 1
    assert payload["rows"][0]["scope"] == "k2"
    assert payload["rows"][0]["projection"]["schema_version"] == "hot-board/1"

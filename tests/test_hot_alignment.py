"""Tests for Item 6 (hot-crawler SSoT alignment & omnifs projection) and D7 (timestamp_inferred)."""
from __future__ import annotations

import json
import sqlite3
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import hot.crawler as hc
import hot.rows as hot_rows
import nmd_runtime.crawler_jobs as cj
import nmd_runtime.knowledge as knowledge
import tools.sync_hot_jobs as sync_hot_jobs

ROOT = Path(__file__).resolve().parent.parent


def test_hot_schema_has_29_columns_matching_hot_crawler():
    expected = [
        "code", "url", "board", "title", "floor", "uid", "author", "created_at",
        "text", "n_img", "source",
        "likes", "comments", "shares", "plays",
        "close", "volume", "amount", "hold_num", "ratio", "change",
        "kind", "source_at",
        "total_tokens", "input_price", "output_price", "cached_price", "context_window",
        "timestamp_inferred",
    ]
    assert list(hc.HOT_SCHEMA.names) == expected
    assert len(hc.HOT_SCHEMA.names) == 29
    assert hc.HOT_SCHEMA.field("timestamp_inferred").type == pa.bool_()


def test_timestamp_inferred_for_date_hint_date_in_url_and_post_merge(tmp_path):
    xhs_job = hc.Job(
        id="xhs-test",
        argv=["xiaohongshu", "search"],
        board="xhs_test",
        fields={"title": "title", "text": "text", "url": "url", "date_hint": "published_at", "likes": "likes"},
        key="id",
        date="source",
        kind="post",
    )
    rows_hint = hc.build_rows(
        [{"id": "n1", "title": "Note 1", "text": "body", "url": "https://xhs/1", "published_at": "2026-12-20 10:00", "likes": 12}],
        xhs_job,
    )
    assert len(rows_hint) == 1
    assert rows_hint[0]["source_at"] is None
    assert rows_hint[0]["created_at"] == "2026-12-20 10:00"
    assert rows_hint[0]["timestamp_inferred"] is True

    url_job = hc.Job(
        id="url-date-test",
        argv=["site", "list"],
        board="url_test",
        fields={"title": "title", "url": "url"},
        key="url",
        date="source",
        date_in_url=True,
        kind="snapshot",
    )
    rows_url = hc.build_rows(
        [{"title": "Article", "url": "https://example.invalid/2026-12-25/post.html"}],
        url_job,
    )
    assert rows_url[0]["source_at"] is None
    assert rows_url[0]["created_at"] == "2026-12-25"
    assert rows_url[0]["timestamp_inferred"] is True

    # Post merge preserves existing source_at and engagement counters when an update drops them.
    post_job = hc.Job(
        id="post-merge",
        argv=["douyin", "search"],
        board="post_merge",
        fields={"title": "title", "text": "text", "url": "url", "date": "time", "likes": "likes"},
        key="id",
        date="source",
        kind="post",
    )
    first = hc.build_rows(
        [{"id": "p1", "title": "T", "text": "B", "url": "https://dy/1", "time": "2026-12-21 09:00", "likes": 50}],
        post_job,
    )
    assert first[0]["timestamp_inferred"] is False
    hc.save_rows(first, "post_merge", tmp_path)

    update_sparse = hc.build_rows(
        [{"id": "p1", "title": "T", "text": "B2", "url": "https://dy/1", "time": "", "likes": ""}],
        post_job,
    )
    hc.save_rows(update_sparse, "post_merge", tmp_path)
    loaded = hc.load_rows("post_merge", tmp_path)
    assert len(loaded) == 1
    assert loaded[0]["source_at"] == "2026-12-21 09:00"
    assert loaded[0]["likes"] == 50
    assert loaded[0]["timestamp_inferred"] is False


def test_legacy_23_column_parquet_reads_and_merges_cleanly(tmp_path):
    legacy_schema = pa.schema(list(hc.HOT_SCHEMA)[:23])
    board_dir = tmp_path / "legacy_board"
    board_dir.mkdir(parents=True)
    legacy_row = {name: (1 if name == "floor" else 0 if name == "n_img" else "old" if pa.types.is_string(legacy_schema.field(name).type) else None) for name in legacy_schema.names}
    legacy_row["code"] = "legacy000001"
    legacy_row["board"] = "legacy_board"
    legacy_row["created_at"] = "2026-11-01 08:00"
    pq.write_table(pa.Table.from_pylist([legacy_row], schema=legacy_schema), board_dir / "rows.parquet")

    read_back = hc.load_rows("legacy_board", tmp_path)
    assert len(read_back) == 1
    assert read_back[0]["timestamp_inferred"] is False
    assert read_back[0]["total_tokens"] is None


def test_layered_job_loading_and_hot_rows_list_key(tmp_path):
    pub = tmp_path / "pub.json"
    priv = tmp_path / "priv.json"
    pub.write_text(json.dumps({"jobs": [{"id": "a", "argv": ["x"], "board": "ba", "timezone": "+08:00"}]}), encoding="utf-8")
    priv.write_text(json.dumps({"jobs": [{"id": "b", "argv": ["y"], "board": "bb", "kind": "post"}]}), encoding="utf-8")
    layered = hc.load_job_layers(pub, priv)
    assert [j.id for j in layered] == ["a", "b"]
    assert layered[0].timezone == "+08:00"
    assert [j.id for j in cj.load_job_layers(pub, priv)] == ["a", "b"]

    dup = tmp_path / "dup.json"
    dup.write_text(json.dumps({"jobs": [{"id": "a", "argv": ["z"], "board": "bc"}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate job id"):
        hc.load_job_layers(pub, dup)

    with pytest.raises(ValueError, match="invalid timezone"):
        hc.Job(id="badtz", argv=["x"], board="btz", timezone="-00:00")

    list_key_job = cj.Job(
        id="eastmoney-holders",
        argv=["eastmoney", "holders"],
        board="em_holders",
        fields={"title": "name", "date": "report_date", "uid": "code"},
        key=["rank", "name"],
        date="source",
    )
    out = hot_rows.build_rows(
        [{"rank": "1", "name": "Holder A", "report_date": "2026-09-30", "code": "600030"}],
        list_key_job,
    )
    assert len(out) == 1
    assert out[0]["title"] == "Holder A"


def test_run_job_emits_projection_callback_and_projected_http_endpoint(tmp_path, monkeypatch):
    seen_callbacks = []

    def fake_opencli(argv, timeout=180):
        return {"data": [{"id": "1", "title": "Flash", "time": "2026-12-28 10:00"}]}

    monkeypatch.setattr(hc, "run_opencli", fake_opencli)
    job = hc.Job(
        id="em-kx",
        argv=["eastmoney", "kuaixun"],
        board="em_kx",
        fields={"title": "title", "date": "time"},
        key="id",
        date="source",
        market="china",
        timezone="+08:00",
    )
    res = hc.run_job(
        job,
        store=tmp_path,
        on_records=lambda j, kw, recs, err: seen_callbacks.append((j.id, kw, len(recs or []), err)),
    )
    assert res["status"] == "success"
    assert seen_callbacks == [("em-kx", "", 1, None)]

    meta_path = tmp_path / "em_kx" / "meta.json"
    assert meta_path.is_file()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["schema_version"] == "hot-board/2"
    assert meta["compat_version"] == "hot-board/1"
    assert meta["board"] == "em_kx"
    assert meta["job_id"] == "em-kx"
    assert meta["timezone"] == "+08:00"
    assert meta["row_count"] == 1
    assert meta["inferred_timestamp_rows"] == 0
    assert meta["rows_parquet_sha256"]

    cfg = tmp_path / "crawlers.json"
    hc.write_jobs([job], cfg)
    server = ThreadingHTTPServer(("127.0.0.1", 0), hc.make_handler(hc.Registry(cfg), tmp_path))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/api/v1/projected", timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        assert payload["count"] == 1
        assert payload["boards"][0]["board"] == "em_kx"
    finally:
        server.shutdown()
        thread.join()


def test_sync_hot_jobs_check_and_drift_detection(tmp_path):
    pub = tmp_path / "pub.json"
    priv = tmp_path / "priv.json"
    out = tmp_path / "crawlers.json"
    pub.write_text(json.dumps({"jobs": [{"id": "pub1", "board": "b_pub1", "argv": ["a"]}]}), encoding="utf-8")
    priv.write_text(json.dumps({"jobs": [{"id": "priv1", "board": "b_priv1", "argv": ["b"]}]}), encoding="utf-8")

    assert sync_hot_jobs.main(["--hot-crawler", str(pub), "--private", str(priv), "--output", str(out), "--sync"]) == 0
    assert sync_hot_jobs.main(["--hot-crawler", str(pub), "--private", str(priv), "--output", str(out), "--check"]) == 0

    # Mutate output -> --check must fail with exit 1
    drifted = json.loads(out.read_text(encoding="utf-8"))
    drifted["jobs"][0]["argv"] = ["mutated"]
    out.write_text(json.dumps(drifted), encoding="utf-8")
    assert sync_hot_jobs.main(["--hot-crawler", str(pub), "--private", str(priv), "--output", str(out), "--check"]) == 1


def test_knowledge_d7_inferred_timestamp_excluded_and_legacy_migrated():
    # Legacy DB without timestamp_inferred column auto-migrates on knowledge.init(db)
    db = sqlite3.connect(":memory:")
    db.executescript(
        """
        CREATE TABLE observation (
            id TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            item TEXT NOT NULL,
            revision TEXT NOT NULL,
            origin TEXT,
            first_seen_at INTEGER NOT NULL,
            available_at INTEGER,
            UNIQUE (source, item, revision)
        ) STRICT;
        """
    )
    knowledge.init(db)
    cols = {r[1] for r in db.execute("PRAGMA table_info(observation)").fetchall()}
    assert "timestamp_inferred" in cols

    obs_inf = knowledge.observe(
        db,
        batch_id="b1",
        ordinal=0,
        source="xhs",
        item="n1",
        revision="r1",
        seen_us=10,
        available_us=10,
        timestamp_inferred=True,
    )
    knowledge.adjudicate(db, {"type": "node", "id": "post:1", "kind": "event"}, now_us=20)
    knowledge.adjudicate(
        db,
        {
            "type": "claim",
            "id": "cl1",
            "subject": "post:1",
            "predicate": "tone",
            "scope": "primary",
            "target": None,
            "value": "hot",
            "valid_from": 5,
            "valid_to": 100,
            "method": "reported",
            "rule_version": "r/1",
        },
        now_us=20,
    )
    knowledge.adjudicate(
        db,
        {"type": "evidence", "claim": "cl1", "observation": obs_inf, "locator": "title", "stance": "supports", "linked_at": 12},
        now_us=20,
    )
    knowledge.adjudicate(
        db,
        {"type": "decision", "claim": "cl1", "known_at": 15, "verdict": "accept", "reviewer": "ed"},
        now_us=20,
    )
    assert knowledge.query(db, valid_at=50, as_of=20) == []

    # Same material with conflicting timestamp_inferred raises ValueError
    with pytest.raises(ValueError, match="different origin or timestamps"):
        knowledge.observe(
            db,
            batch_id="b2",
            ordinal=0,
            source="xhs",
            item="n1",
            revision="r1",
            seen_us=10,
            available_us=10,
            timestamp_inferred=False,
        )
    db.close()


def test_thin_host_delegates_core_types_to_hot_crawler_package():
    import hot_crawler
    import hot_crawler.schema as hc_schema

    assert hc.HOT_SCHEMA is hc_schema.HOT_SCHEMA
    assert hc.Job is hot_crawler.Job
    assert hc.BodyStore is hot_crawler.BodyStore
    assert hc.GrantPolicy is hot_crawler.GrantPolicy
    assert hc.OfflineReadView is hot_crawler.OfflineReadView


def test_thin_host_body_store_replay_grants_and_offline_view(tmp_path, monkeypatch):
    store = tmp_path / "hot"
    bs = hc.BodyStore(store)
    telemetry = hc.MemoryTelemetrySink()

    # Session job denied under public policy with zero side effects
    priv_job = hc.Job(
        id="priv-session",
        argv=["taoguba", "hot"],
        board="priv_board",
        fields={"title": "t", "text": "b"},
        needs=hc.JobNeeds(auth="session"),
    )
    called = []
    monkeypatch.setattr(hc, "run_opencli", lambda *a, **kw: called.append(1))
    with pytest.raises(hc.GrantDeniedError):
        hc.run_job(priv_job, store=store, grant_policy=hc.GrantPolicy(allow_session=False), telemetry=telemetry)
    assert called == []
    assert not (store / "priv_board").exists()

    # Live run captures raw payload in BodyStore and materializes full hot-board/2 tree
    pub_job = hc.Job(
        id="pub-demo",
        argv=["eastmoney", "hot"],
        board="pub_board",
        records="data",
        fields={"title": "title", "text": "text", "date": "date"},
        key="title",
        date="source",
    )
    raw_payload = {"data": [{"title": "Headline A", "text": "Body A", "date": "2026-12-28 09:30"}]}
    monkeypatch.setattr(hc, "run_opencli", lambda *a, **kw: raw_payload)
    res = hc.run_job(
        pub_job,
        store=store,
        grant_policy=hc.GrantPolicy(allow_session=False),
        body_store=bs,
        telemetry=telemetry,
    )
    assert res["status"] == "success"
    body_sha = res["body_sha256"]
    assert bs.exists(body_sha)

    # Strict read-only OfflineReadView reads meta, latest.jsonl, by_date/index.json without PyArrow
    view = hc.OfflineReadView(store, body_store=bs)
    meta = view.read_board_meta("pub_board")
    assert meta["schema_version"] == "hot-board/2"
    assert meta["body_sha256"] == body_sha
    latest = view.read_latest_jsonl("pub_board")
    assert len(latest) == 1 and latest[0]["title"] == "Headline A"
    by_date = view.read_by_date("pub_board")
    assert by_date["dates"]["2026-12-28"]["verified"] == 1

    # Replay into a fresh store with ZERO network/opencli calls
    monkeypatch.setattr(hc, "run_opencli", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("no network")))
    replay_store = tmp_path / "replay_hot"
    rep = hc.replay_from_body_store(pub_job, body_sha, store=replay_store, body_store=bs, telemetry=telemetry)
    assert rep["status"] == "success"
    assert rep["rows"] == 1
    assert hc.load_rows("pub_board", store=replay_store)[0]["title"] == "Headline A"

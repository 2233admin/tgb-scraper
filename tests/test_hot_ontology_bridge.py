"""End-to-end tests for hot/ontology_bridge.py closed loop & Review Queue."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3

import pytest

from hot.ontology_bridge import (
    bridge_hot_batch,
    export_accepted_graph_jsonl,
    list_review_queue,
    resolve_review_item,
)
from newsroom.governance import CoverageLedger
from nmd_runtime import knowledge


def _mem_db() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    knowledge.init(db)
    return db


def test_bridge_closed_loop_ingest_review_adjudicate_and_export(tmp_path: Path) -> None:
    db = _mem_db()
    ledger = CoverageLedger(tmp_path)
    ledger.register_expected("hot_news", ["batch-001"])

    t0 = 1775009400000000  # UTC microseconds
    rows = [
        {
            "source": "cls",
            "board": "cls_telegraph",
            "code": "item-100",
            "url": "https://cls.test/100",
            "title": "宁德时代（300750）发布2026年一季度业绩预告",
            "text": "公告显示，宁德时代（300750）预计净利润增长25%。",
            "published_at": "2026-04-01T09:30:00+08:00",
            "fetched_at": "2026-04-01T09:31:00+08:00",
            "timestamp_inferred": False,
        }
    ]
    sem_results = [
        {
            "ordinal": 0,
            "status": "labeled",
            "label": "disclosure",
            "quote": "公告显示，宁德时代（300750）预计净利润增长25%。",
            "field": "text",
            "start": 0,
            "end": 26,
            "rule": "prompt-sha-v1",
        }
    ]

    summary = bridge_hot_batch(
        db,
        batch_id="batch-001",
        dataset="hot_news",
        rows=rows,
        now_us=t0,
        governance_root=tmp_path,
        gate_mode="block",
        coverage_ledger=ledger,
        unit_key="batch-001",
        semantics_results=sem_results,
        commit=True,
    )

    assert summary.quarantined is False
    assert summary.gate_verdict == "usable"
    assert summary.observations_recorded == 1
    assert summary.inferred_timestamp_observations == 0
    # 3 candidate claims: expression_type + mentions_security(300750) + reported_name(宁德时代)
    assert summary.claims_queued == 3

    # Before human review, bitemporal as_of query MUST return 0 accepted claims!
    assert knowledge.query(db, valid_at=t0, as_of=t0) == []

    # Review queue surfaces all 3 pending_review claims with as_of_eligible_support=1.
    queue = list_review_queue(db, as_of_us=t0, valid_at_us=t0)
    assert len(queue) == 3
    assert all(item.queue_reason == "pending_review" for item in queue)
    assert all(item.as_of_eligible_support == 1 for item in queue)

    # Human reviewer accepts all 3 claims at t1 > t0.
    t1 = t0 + 1_000_000
    for item in queue:
        resolve_review_item(
            db,
            claim_id=item.claim_id,
            verdict="accept",
            reviewer="analyst:alice",
            known_at_us=t1,
            now_us=t1,
            commit=True,
        )

    # Queue is now empty; as_of query at t1 returns all 3 accepted claims;
    # as_of query at t0 STILL returns 0 (strict bitemporal no-lookahead!).
    assert list_review_queue(db, as_of_us=t1, valid_at_us=t1) == []
    assert knowledge.query(db, valid_at=t1, as_of=t0) == []
    accepted = knowledge.query(db, valid_at=t1, as_of=t1)
    assert len(accepted) == 3
    assert all(c["status"] == "accepted" for c in accepted)

    # Export to ontology-kg compatible typed JSONL graph.
    out_jsonl = tmp_path / "graph_export.jsonl"
    export_meta = export_accepted_graph_jsonl(
        db, valid_at_us=t1, as_of_us=t1, output_path=out_jsonl
    )
    assert export_meta["claims_projected"] == 3
    assert export_meta["entities_exported"] == 2  # doc + security:300750
    assert export_meta["relations_exported"] == 1  # mentions_security
    exported_ops = [json.loads(line)["op"] for line in out_jsonl.read_text(encoding="utf-8").splitlines()]
    assert exported_ops.count("create") == 2
    assert exported_ops.count("relate") == 1

    # Re-running bridge on identical batch is idempotent (no duplicate claims/decisions).
    summary_replay = bridge_hot_batch(
        db,
        batch_id="batch-001",
        dataset="hot_news",
        rows=rows,
        now_us=t1,
        governance_root=tmp_path,
        gate_mode="block",
        semantics_results=sem_results,
        commit=True,
    )
    assert summary_replay.observations_recorded == 1
    assert summary_replay.claims_queued == 0
    ledger.close()


def test_bridge_quarantines_hard_contradiction_into_event_occurrence_only(tmp_path: Path) -> None:
    db = _mem_db()
    ledger = CoverageLedger(tmp_path)
    ledger.register_expected("hot_news", ["bad-batch"])
    t0 = 1775009400000000

    # Duplicate canonical URL triggers hard contradiction in newsroom PublicationGate.
    bad_rows = [
        {"source": "cls", "url": "https://cls.test/dup", "title": "A", "published_at": "2026-04-01T09:30:00+08:00"},
        {"source": "cls", "url": "https://cls.test/dup", "title": "B", "published_at": "2026-04-01T09:31:00+08:00"},
    ]
    summary = bridge_hot_batch(
        db,
        batch_id="bad-batch",
        dataset="hot_news",
        rows=bad_rows,
        now_us=t0,
        governance_root=tmp_path,
        gate_mode="block",
        coverage_ledger=ledger,
        unit_key="bad-batch",
        commit=True,
    )
    assert summary.quarantined is True
    assert summary.gate_action == "blocked_quarantined"
    assert summary.observations_recorded == 0
    assert summary.claims_queued == 0
    assert summary.quarantine_dir is not None

    # No observations or claims were fabricated; only an operational occurrence was recorded.
    assert db.execute("SELECT COUNT(*) FROM observation").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM assertion").fetchone()[0] == 0
    occ = db.execute("SELECT id, category FROM occurrence WHERE id = ?", (summary.run_occurrence_id,)).fetchone()
    assert occ == ("run:bad-batch", "quarantined_batch")
    plan = ledger.plan("hot_news")
    assert len(plan.retry_error) == 1
    ledger.close()


def test_bridge_preserves_timestamp_inferred_exclusion_in_as_of(tmp_path: Path) -> None:
    db = _mem_db()
    t0 = 1775009400000000
    rows = [
        {
            "source": "weibo",
            "code": "wb-1",
            "url": "https://weibo.test/1",
            "title": "比亚迪（002594）销量快报",
            "text": "比亚迪（002594）单月销量超30万辆",
            "timestamp_inferred": True,
        }
    ]
    summary = bridge_hot_batch(
        db,
        batch_id="inferred-batch",
        dataset="hot_news",
        rows=rows,
        now_us=t0,
        governance_root=tmp_path,
        gate_mode="block",
        commit=True,
    )
    # Coverage-only finding -> allowed_unproven_coverage_only, NOT blocked.
    assert summary.quarantined is False
    assert summary.gate_verdict == "unproven"
    assert summary.observations_recorded == 1
    assert summary.inferred_timestamp_observations == 1
    assert summary.claims_queued >= 1

    queue = list_review_queue(db, as_of_us=t0, valid_at_us=t0)
    assert queue[0].as_of_eligible_support == 0
    assert queue[0].inferred_timestamp_support == 1

    # Even if a reviewer accepts it, ontology/as_of.sql strictly excludes timestamp_inferred=1!
    t1 = t0 + 100
    resolve_review_item(
        db,
        claim_id=queue[0].claim_id,
        verdict="accept",
        reviewer="analyst:bob",
        known_at_us=t1,
        now_us=t1,
        commit=True,
    )
    assert knowledge.query(db, valid_at=t1, as_of=t1) == []


def test_review_queue_surfaces_disputed_conflicts_and_withdraw_resolves(tmp_path: Path) -> None:
    db = _mem_db()
    t0 = 1775009400000000
    t1 = t0 + 1000
    t2 = t0 + 2000

    # Two independent sources report conflicting labels for the same document slot.
    rows1 = [
        {
            "source": "src_a",
            "code": "same-doc",
            "url": "https://a.test/1",
            "title": "某公司传闻",
            "text": "市场传闻某公司拟并购重组",
            "published_at": "2026-04-01T10:00:00+08:00",
            "fetched_at": "2026-04-01T10:01:00+08:00",
        }
    ]
    s1 = bridge_hot_batch(
        db,
        batch_id="b1",
        dataset="hot_news",
        rows=rows1,
        now_us=t0,
        governance_root=tmp_path,
        gate_mode="block",
        extract_literal_facts=False,
        semantics_results=[
            {"ordinal": 0, "status": "labeled", "label": "rumor", "quote": "市场传闻某公司拟并购重组", "field": "text", "start": 0, "end": 12, "rule": "r1"}
        ],
        commit=True,
    )
    # Second observation on same doc node with conflicting value "disclosure"
    rows2 = [
        {
            "source": "src_a",
            "code": "same-doc",
            "url": "https://a.test/1?rev=2",
            "title": "某公司澄清公告",
            "text": "公告称某公司正式披露并购重组",
            "published_at": "2026-04-01T10:00:00+08:00",
            "fetched_at": "2026-04-01T10:05:00+08:00",
        }
    ]
    s2 = bridge_hot_batch(
        db,
        batch_id="b2",
        dataset="hot_news",
        rows=rows2,
        now_us=t0 + 100,
        governance_root=tmp_path,
        gate_mode="block",
        extract_literal_facts=False,
        semantics_results=[
            {"ordinal": 0, "status": "labeled", "label": "disclosure", "quote": "公告称某公司正式披露并购重组", "field": "text", "start": 0, "end": 14, "rule": "r1"}
        ],
        commit=True,
    )
    c1, c2 = s1.claim_ids[0], s2.claim_ids[0]
    assert c1 != c2

    # Accept both -> slot becomes disputed in as_of.sql -> Review Queue surfaces both as disputed_slot!
    for cid in (c1, c2):
        resolve_review_item(db, claim_id=cid, verdict="accept", reviewer="editor", known_at_us=t1, now_us=t1, commit=True)

    q_disputed = list_review_queue(db, as_of_us=t1, valid_at_us=t1)
    assert {q.claim_id for q in q_disputed} == {c1, c2}
    assert all(q.queue_reason == "disputed_slot" for q in q_disputed)

    # Reviewer withdraws the superseded rumor claim c1 -> dispute resolves cleanly.
    resolve_review_item(db, claim_id=c1, verdict="withdraw", reviewer="lead_editor", known_at_us=t2, now_us=t2, commit=True)
    assert list_review_queue(db, as_of_us=t2, valid_at_us=t2) == []
    final_hits = knowledge.query(db, valid_at=t2, as_of=t2)
    assert len(final_hits) == 1
    assert final_hits[0]["id"] == c2
    assert final_hits[0]["status"] == "accepted"
    assert final_hits[0]["value"] == "disclosure"


def test_bridge_skips_disputed_semantic_items_and_enforces_proof_required(tmp_path: Path) -> None:
    db = _mem_db()
    t0 = 1775009400000000
    rows = [
        {
            "source": "cls",
            "code": "amb-1",
            "url": "https://cls.test/amb1",
            "title": "模糊消息",
            "text": "业内人士讨论行业趋势",
            "published_at": "2026-04-01T10:00:00+08:00",
        }
    ]
    summary = bridge_hot_batch(
        db,
        batch_id="amb-batch",
        dataset="hot_news",
        rows=rows,
        now_us=t0,
        governance_root=tmp_path,
        gate_mode="block",
        extract_literal_facts=False,
        semantics_results=[{"ordinal": 0, "status": "review", "reason": "disputed"}],
        commit=True,
    )
    assert summary.observations_recorded == 1
    assert summary.claims_queued == 0
    assert summary.semantic_disputed_skipped == 1

    # Direct proof_required trigger check: accepting a claim with zero evidence must raise IntegrityError.
    knowledge.adjudicate(db, {"type": "node", "id": "doc:unbacked", "kind": "document"}, now_us=t0)
    knowledge.adjudicate(
        db,
        {
            "type": "claim",
            "id": "claim:unbacked",
            "subject": "doc:unbacked",
            "predicate": "expression_type",
            "scope": "test",
            "target": None,
            "value": "disclosure",
            "valid_from": t0,
            "valid_to": None,
            "method": "reported",
            "rule_version": "test/v1",
        },
        now_us=t0,
    )
    with pytest.raises(sqlite3.IntegrityError, match="acceptance requires available evidence"):
        resolve_review_item(
            db,
            claim_id="claim:unbacked",
            verdict="accept",
            reviewer="editor",
            known_at_us=t0,
            now_us=t0,
        )

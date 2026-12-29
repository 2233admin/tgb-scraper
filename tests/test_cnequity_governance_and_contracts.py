"""Offline verification for CNEquity-inspired governance & schema contracts in tgb-scraper."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from newsroom.governance import (
    CoverageLedger,
    build_schema_contract,
    diff_schema_contracts,
    evaluate_publication_gate,
)

ROOT = Path(__file__).resolve().parent.parent


def test_tgb_coverage_ledger_known_lost_and_offline_plan(tmp_path: Path) -> None:
    with CoverageLedger(tmp_path) as ledger:
        assert ledger.register_expected("cninfo_daily", ["2025-01-01", "2025-01-02", "2025-01-03"]) == 3
        ledger.record_attempt("cninfo_daily", "2025-01-02", "ok", observed_rows=120)
        assert not ledger.record_attempt("cninfo_daily", "2025-01-01", "empty", observed_rows=0, detail="holiday", confirmation_window=2).promoted_to_known_lost
        assert ledger.record_attempt("cninfo_daily", "2025-01-01", "empty", observed_rows=0, detail="holiday", confirmation_window=2).promoted_to_known_lost

        plan = ledger.plan("cninfo_daily")
        assert plan.expected_total == 3
        assert plan.covered_total == 1
        assert plan.known_lost_total == 1
        assert plan.actionable_gap_total == 1
        assert [g.unit_key for g in plan.pending_never_attempted] == ["2025-01-03"]


def test_tgb_publication_gate_quarantine_vs_coverage_only(tmp_path: Path) -> None:
    cand = tmp_path / "batch.jsonl"
    cand.write_text('{"url":"u1"}\n', encoding="utf-8")

    bad = [
        {"url": "https://cninfo/1", "title": "Notice A", "published_at": "not-a-date"},
        {"url": "https://cninfo/1", "title": "Notice A dup", "published_at": "2025-06-20T09:00:00Z"},
    ]
    blocked = evaluate_publication_gate(
        "newsroom_article", bad, lake_root=tmp_path, mode="block", candidate_artifact=cand
    )
    assert blocked.verdict == "failing"
    assert blocked.action == "blocked_quarantined"
    assert blocked.contradiction_count == 2
    assert (Path(blocked.quarantine_dir) / "quarantine_audit_report.json").is_file()

    sparse = [{"url": "https://cninfo/2", "title": "Valid", "published_at": "2025-06-20T09:00:00Z", "timestamp_inferred": True}]
    unproven = evaluate_publication_gate(
        "newsroom_article", sparse, lake_root=tmp_path, mode="block", min_expected_rows=5
    )
    assert unproven.verdict == "unproven"
    assert unproven.contradiction_count == 0
    assert unproven.action == "allowed_unproven_coverage_only"


def test_tgb_committed_schema_contract_matches_live() -> None:
    committed = json.loads((ROOT / "contracts" / "schema_v1.json").read_text(encoding="utf-8"))
    live = build_schema_contract("v1")
    diff = diff_schema_contracts(committed, live)
    assert diff["compatible"] is True
    assert diff["breaking_count"] == 0
    assert committed["sha256"] == live["sha256"]

    broken = copy.deepcopy(live)
    broken["schemas"]["cninfo_announcement"]["columns"].pop()
    bad_diff = diff_schema_contracts(committed, broken)
    assert bad_diff["compatible"] is False
    assert bad_diff["breaking_count"] == 1

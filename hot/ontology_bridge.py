"""Bridge hot-crawler / governance outputs into the six-domain bitemporal ontology.

Closes the loop between:
1. ``hot-crawler`` / ``hot.series`` normalized batches and ``hot.facts`` / ``hot.semantics``
   evidence-grounded extractions.
2. ``newsroom.governance`` pre-commit ``PublicationGate`` (off/shadow/block + _quarantine/)
   and three-state ``CoverageLedger`` (Expected / Covered / Attempted / known_lost).
3. ``nmd_runtime.knowledge`` (``ontology/contract.sql`` + ``ontology/as_of.sql``) append-only
   six-domain ontology (node, occurrence, observation, assertion, evidence, decision).

Contract invariants strictly preserved:
- Append-only: never UPDATEs or DELETEs any ontology table.
- No fabrication: quarantined or empty batches are logged as operational ``occurrence``
  events (``kind='event'``), never fabricated into observations or claims.
- No silent promotion: automated literal/semantic extractions enter with
  ``method='reported'`` or ``method='measured'`` only when bound to a verbatim locator
  and receive an initial ``decision(verdict='review')`` — never auto-``accept``ed.
- No look-ahead leakage: ``timestamp_inferred=True`` observations preserve their flag so
  ``ontology/as_of.sql`` excludes them from bitemporal accepted answers.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Sequence

from hot.facts import FACT_RULE, literal_facts
from newsroom.governance import (
    CoverageLedger,
    PublicationGateReport,
    evaluate_publication_gate,
)
from nmd_runtime import knowledge

__all__ = [
    "BridgeBatchSummary",
    "ReviewQueueItem",
    "bridge_hot_batch",
    "export_accepted_graph_jsonl",
    "list_review_queue",
    "resolve_review_item",
]

_NODE_KEY_CLEAN = re.compile(r"[^A-Za-z0-9._:/-]+")


def _utc_now_us() -> int:
    return int(datetime.now(timezone.utc).timestamp() * 1_000_000)


def _parse_iso_to_us(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return value if value >= 0 else None
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return int(dt.astimezone(timezone.utc).timestamp() * 1_000_000)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    raw = text.replace("Z", "+00:00").replace("/", "-")
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    us = int(dt.astimezone(timezone.utc).timestamp() * 1_000_000)
    return us if us >= 0 else None


def _safe_node_id(scope: str, key: str) -> str:
    clean_scope = _NODE_KEY_CLEAN.sub("_", scope.strip()).strip(":")
    clean_key = _NODE_KEY_CLEAN.sub("_", key.strip()).strip(":")
    if not clean_scope:
        clean_scope = "entity"
    if not clean_key:
        clean_key = sha256(key.encode("utf-8", "replace")).hexdigest()[:16]
    return f"{clean_scope}:{clean_key}"


def _claim_id(
    subject: str,
    predicate: str,
    scope: str,
    target: str | None,
    value: str | None,
    valid_from: int,
    rule_version: str,
) -> str:
    payload = [subject, predicate, scope, target, value, valid_from, rule_version]
    digest = sha256(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()[:24]
    return f"claim:{digest}"


def _ensure_node(db: sqlite3.Connection, node_id: str, kind: str, now_us: int) -> bool:
    row = db.execute("SELECT kind FROM node WHERE id = ?", (node_id,)).fetchone()
    if row is not None:
        if row[0] != kind:
            raise ValueError(f"node {node_id!r} already exists with kind {row[0]!r} != {kind!r}")
        return False
    knowledge.adjudicate(db, {"type": "node", "id": node_id, "kind": kind}, now_us=now_us)
    return True


def _ensure_occurrence(
    db: sqlite3.Connection,
    occ_id: str,
    category: str,
    happened_at: int | None,
    now_us: int,
) -> bool:
    _ensure_node(db, occ_id, "event", now_us)
    row = db.execute("SELECT category FROM occurrence WHERE id = ?", (occ_id,)).fetchone()
    if row is not None:
        return False
    knowledge.adjudicate(
        db,
        {
            "type": "occurrence",
            "id": occ_id,
            "category": category,
            "happened_at": happened_at,
        },
        now_us=now_us,
    )
    return True


def _ensure_candidate_claim(
    db: sqlite3.Connection,
    *,
    subject: str,
    subject_kind: str,
    predicate: str,
    scope: str,
    target: str | None,
    target_kind: str | None,
    value: str | None,
    valid_from: int,
    valid_to: int | None,
    method: str,
    rule_version: str,
    observation_id: str,
    locator: str,
    linked_at: int,
    reviewer: str,
    now_us: int,
) -> tuple[str, bool]:
    """Insert node(s), assertion, supporting evidence, and initial 'review' decision idempotently."""
    _ensure_node(db, subject, subject_kind, now_us)
    if target is not None:
        if not target_kind:
            raise ValueError("target_kind is required when target is set")
        _ensure_node(db, target, target_kind, now_us)

    cid = _claim_id(subject, predicate, scope, target, value, valid_from, rule_version)
    created_claim = False
    exists = db.execute("SELECT 1 FROM assertion WHERE id = ?", (cid,)).fetchone()
    if exists is None:
        knowledge.adjudicate(
            db,
            {
                "type": "claim",
                "id": cid,
                "subject": subject,
                "predicate": predicate,
                "scope": scope,
                "target": target,
                "value": value,
                "valid_from": valid_from,
                "valid_to": valid_to,
                "method": method,
                "rule_version": rule_version,
            },
            now_us=now_us,
        )
        created_claim = True

    ev_exists = db.execute(
        "SELECT 1 FROM evidence WHERE claim = ? AND observation = ? AND locator = ?",
        (cid, observation_id, locator),
    ).fetchone()
    if ev_exists is None:
        knowledge.adjudicate(
            db,
            {
                "type": "evidence",
                "claim": cid,
                "observation": observation_id,
                "locator": locator,
                "stance": "supports",
                "linked_at": linked_at,
            },
            now_us=now_us,
        )

    dec_exists = db.execute("SELECT 1 FROM decision WHERE claim = ?", (cid,)).fetchone()
    if dec_exists is None:
        knowledge.adjudicate(
            db,
            {
                "type": "decision",
                "claim": cid,
                "known_at": linked_at,
                "verdict": "review",
                "reviewer": reviewer,
            },
            now_us=now_us,
        )
    return cid, created_claim


@dataclass
class BridgeBatchSummary:
    batch_id: str
    dataset: str
    gate_mode: str
    gate_verdict: str
    gate_action: str
    quarantined: bool
    quarantine_dir: str | None = None
    run_occurrence_id: str = ""
    rows_input: int = 0
    observations_recorded: int = 0
    inferred_timestamp_observations: int = 0
    claims_queued: int = 0
    semantic_disputed_skipped: int = 0
    observation_ids: list[str] = field(default_factory=list)
    claim_ids: list[str] = field(default_factory=list)


@dataclass
class ReviewQueueItem:
    claim_id: str
    queue_reason: str  # "disputed_slot" | "pending_review" | "unreviewed"
    subject: str
    predicate: str
    scope: str
    target: str | None
    value: str | None
    valid_from: int
    valid_to: int | None
    method: str
    rule_version: str
    latest_verdict: str | None
    latest_known_at: int | None
    latest_reviewer: str | None
    supporting_observations: int
    opposing_observations: int
    as_of_eligible_support: int
    inferred_timestamp_support: int
    observation_ids: list[str] = field(default_factory=list)
    locators: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def bridge_hot_batch(
    db: sqlite3.Connection,
    *,
    batch_id: str,
    dataset: str,
    rows: Sequence[dict[str, Any]],
    now_us: int | None = None,
    governance_root: Path | str | None = None,
    gate_mode: str = "block",
    min_expected_rows: int | None = None,
    coverage_ledger: CoverageLedger | None = None,
    unit_key: str | None = None,
    confirmation_window: int = 3,
    semantics_results: Sequence[dict[str, Any]] | None = None,
    extract_literal_facts: bool = True,
    bridge_reviewer: str = "bridge:hot-ontology-v1",
    commit: bool = False,
) -> BridgeBatchSummary:
    """Gate and bridge one hot-crawler / newsroom batch into the six-domain ontology.

    When ``gate_mode='block'`` detects a hard contradiction, rows are quarantined and
    only an append-only ``occurrence(category='quarantined_batch')`` is recorded.
    Valid observations are ingested via ``knowledge.observe()`` and evidence-bound
    literal/semantic candidates are queued with ``decision(verdict='review')``.
    """
    knowledge.init(db)
    clock_us = _utc_now_us() if now_us is None else now_us
    if isinstance(clock_us, bool) or not isinstance(clock_us, int) or clock_us < 0:
        raise ValueError("now_us must be an int of UTC microseconds >= 0")

    lake_root = Path(governance_root) if governance_root is not None else Path(".")
    gate_report: PublicationGateReport = evaluate_publication_gate(
        dataset,
        rows,
        lake_root=lake_root,
        mode=gate_mode,
        min_expected_rows=min_expected_rows,
    )
    quarantined = gate_report.action == "blocked_quarantined"
    ledger_unit = unit_key or batch_id

    run_occ_id = _safe_node_id("run", batch_id)
    summary = BridgeBatchSummary(
        batch_id=batch_id,
        dataset=dataset,
        gate_mode=gate_report.mode,
        gate_verdict=gate_report.verdict,
        gate_action=gate_report.action,
        quarantined=quarantined,
        quarantine_dir=gate_report.quarantine_dir,
        run_occurrence_id=run_occ_id,
        rows_input=len(rows),
    )

    if quarantined:
        _ensure_occurrence(db, run_occ_id, "quarantined_batch", clock_us, clock_us)
        if coverage_ledger is not None:
            coverage_ledger.record_attempt(
                dataset,
                ledger_unit,
                "error",
                observed_rows=len(rows),
                expected_rows=min_expected_rows,
                source="hot-ontology-bridge",
                detail=f"publication_gate_blocked:{gate_report.quarantine_dir}",
                confirmation_window=confirmation_window,
            )
        if commit:
            db.commit()
        return summary

    if not rows:
        _ensure_occurrence(db, run_occ_id, "empty_batch", clock_us, clock_us)
        if coverage_ledger is not None:
            coverage_ledger.record_attempt(
                dataset,
                ledger_unit,
                "empty",
                observed_rows=0,
                expected_rows=min_expected_rows,
                source="hot-ontology-bridge",
                detail="empty_batch",
                confirmation_window=confirmation_window,
            )
        if commit:
            db.commit()
        return summary

    _ensure_occurrence(db, run_occ_id, "ingested_batch", clock_us, clock_us)

    # Index optional semantic results by (batch_id, ordinal) or positional ordinal.
    sem_by_ordinal: dict[int, dict[str, Any]] = {}
    if semantics_results:
        for idx, sem in enumerate(semantics_results):
            ord_val = sem.get("ordinal", idx)
            if isinstance(ord_val, int):
                sem_by_ordinal[ord_val] = sem

    for ordinal, rec in enumerate(rows):
        source_name = str(rec.get("source") or dataset).strip() or dataset
        item_key = str(
            rec.get("code") or rec.get("announcement_id") or rec.get("url") or f"row-{ordinal}"
        ).strip()
        title = str(rec.get("title") or "").strip()
        text = str(rec.get("text") or "").strip()
        url = str(rec.get("url") or "").strip()
        origin = str(rec.get("origin") or rec.get("board") or source_name).strip() or None
        revision = str(
            rec.get("revision")
            or rec.get("sha256")
            or sha256(
                json.dumps(
                    [item_key, title, text, url, rec.get("published_at") or rec.get("created_at")],
                    ensure_ascii=False,
                ).encode("utf-8")
            ).hexdigest()[:16]
        )

        seen_us = _parse_iso_to_us(
            rec.get("first_seen_at") or rec.get("fetched_at") or rec.get("observed_at")
        )
        if seen_us is None or seen_us > clock_us:
            seen_us = clock_us
        avail_us = _parse_iso_to_us(rec.get("available_at"))
        if avail_us is None:
            avail_us = max(seen_us, clock_us)
        elif avail_us < seen_us:
            avail_us = seen_us

        ts_inferred = bool(rec.get("timestamp_inferred", False))
        obs_id = knowledge.observe(
            db,
            batch_id=batch_id,
            ordinal=ordinal,
            source=source_name,
            item=item_key,
            revision=revision,
            seen_us=seen_us,
            available_us=avail_us,
            origin=origin,
            timestamp_inferred=ts_inferred,
        )
        summary.observations_recorded += 1
        summary.observation_ids.append(obs_id)
        if ts_inferred:
            summary.inferred_timestamp_observations += 1

        # Business time (valid_from): use explicit published_at/created_at when available,
        # otherwise observed seen_us (never fabricating future dates).
        pub_us = _parse_iso_to_us(
            rec.get("published_at") or rec.get("announce_date") or rec.get("created_at")
        )
        valid_from_us = pub_us if pub_us is not None else seen_us
        doc_node_id = _safe_node_id("doc", f"{source_name}/{item_key}")

        # 1) Optional semantic classification (hot.semantics.clean_batch output)
        sem = sem_by_ordinal.get(ordinal)
        if sem is not None:
            sem_status = sem.get("status")
            sem_label = sem.get("label")
            sem_quote = sem.get("quote")
            sem_field = str(sem.get("field") or "text")
            sem_start = sem.get("start")
            sem_end = sem.get("end")
            if (
                sem_status == "labeled"
                and isinstance(sem_label, str)
                and sem_label.strip()
                and isinstance(sem_quote, str)
                and sem_quote.strip()
                and isinstance(sem_start, int)
                and isinstance(sem_end, int)
                and sem_end > sem_start
            ):
                locator = f"{sem_field}[{sem_start}:{sem_end}]"
                sem_rule = str(sem.get("rule") or "semantics")[:16]
                cid, created = _ensure_candidate_claim(
                    db,
                    subject=doc_node_id,
                    subject_kind="document",
                    predicate="expression_type",
                    scope=f"semantics:{dataset}",
                    target=None,
                    target_kind=None,
                    value=sem_label.strip(),
                    valid_from=valid_from_us,
                    valid_to=None,
                    method="reported",
                    rule_version=f"semantics/{sem_rule}",
                    observation_id=obs_id,
                    locator=locator,
                    linked_at=clock_us,
                    reviewer=bridge_reviewer,
                    now_us=clock_us,
                )
                if created:
                    summary.claims_queued += 1
                    summary.claim_ids.append(cid)
            elif sem_status == "review":
                summary.semantic_disputed_skipped += 1

        # 2) Literal evidence-bound facts from title/text via hot.facts.literal_facts
        if extract_literal_facts:
            target_field = "text" if text else "title"
            body = text if text else title
            if body:
                facts = literal_facts(body, 0, len(body))
                codes = [f for f in facts if f["kind"] == "code"]
                companies = [f for f in facts if f["kind"] == "company"]
                # Link document -> security node for explicit A-share codes
                for fact in codes:
                    sec_node = _safe_node_id("security", fact["raw"])
                    locator = f"{target_field}[{fact['start']}:{fact['end']}]"
                    cid, created = _ensure_candidate_claim(
                        db,
                        subject=doc_node_id,
                        subject_kind="document",
                        predicate="mentions_security",
                        scope=f"literal:{fact['raw']}",
                        target=sec_node,
                        target_kind="security",
                        value=None,
                        valid_from=valid_from_us,
                        valid_to=None,
                        method="reported",
                        rule_version=f"facts/{FACT_RULE}",
                        observation_id=obs_id,
                        locator=locator,
                        linked_at=clock_us,
                        reviewer=bridge_reviewer,
                        now_us=clock_us,
                    )
                    if created:
                        summary.claims_queued += 1
                        summary.claim_ids.append(cid)

                # If both a company name and a single security code appear, queue name link
                if len(codes) == 1 and companies:
                    sec_node = _safe_node_id("security", codes[0]["raw"])
                    comp = companies[0]
                    locator = f"{target_field}[{comp['start']}:{comp['end']}]"
                    cid, created = _ensure_candidate_claim(
                        db,
                        subject=sec_node,
                        subject_kind="security",
                        predicate="reported_name",
                        scope=f"literal:{dataset}",
                        target=None,
                        target_kind=None,
                        value=comp["raw"],
                        valid_from=valid_from_us,
                        valid_to=None,
                        method="reported",
                        rule_version=f"facts/{FACT_RULE}",
                        observation_id=obs_id,
                        locator=locator,
                        linked_at=clock_us,
                        reviewer=bridge_reviewer,
                        now_us=clock_us,
                    )
                    if created:
                        summary.claims_queued += 1
                        summary.claim_ids.append(cid)

    if coverage_ledger is not None:
        outcome = "partial" if (min_expected_rows and len(rows) < min_expected_rows) else "ok"
        coverage_ledger.record_attempt(
            dataset,
            ledger_unit,
            outcome,
            observed_rows=len(rows),
            expected_rows=min_expected_rows,
            source="hot-ontology-bridge",
            detail=gate_report.action,
            confirmation_window=confirmation_window,
        )

    if commit:
        db.commit()
    return summary


def list_review_queue(
    db: sqlite3.Connection,
    *,
    as_of_us: int | None = None,
    valid_at_us: int | None = None,
    include_disputed: bool = True,
) -> list[ReviewQueueItem]:
    """Return actionable ontology review items (disputed slots, 'review' verdicts, unreviewed)."""
    knowledge.init(db)
    cutoff = _utc_now_us() if as_of_us is None else as_of_us
    if isinstance(cutoff, bool) or not isinstance(cutoff, int) or cutoff < 0:
        raise ValueError("as_of_us must be an int of UTC microseconds >= 0")

    disputed_ids: set[str] = set()
    if include_disputed:
        v_at = cutoff if valid_at_us is None else valid_at_us
        for hit in knowledge.query(db, valid_at=v_at, as_of=cutoff):
            if hit["status"] == "disputed":
                disputed_ids.add(hit["id"])

    rows = db.execute(
        """
        SELECT a.id, a.subject, a.predicate, a.scope, a.target, a.value,
               a.valid_from, a.valid_to, a.method, a.rule_version,
               (SELECT d.verdict FROM decision d
                WHERE d.claim = a.id AND d.known_at <= ?
                ORDER BY d.known_at DESC LIMIT 1) AS latest_verdict,
               (SELECT d.known_at FROM decision d
                WHERE d.claim = a.id AND d.known_at <= ?
                ORDER BY d.known_at DESC LIMIT 1) AS latest_known_at,
               (SELECT d.reviewer FROM decision d
                WHERE d.claim = a.id AND d.known_at <= ?
                ORDER BY d.known_at DESC LIMIT 1) AS latest_reviewer
        FROM assertion a
        ORDER BY a.id
        """,
        (cutoff, cutoff, cutoff),
    ).fetchall()

    items: list[ReviewQueueItem] = []
    for row in rows:
        (
            cid,
            subject,
            predicate,
            scope,
            target,
            value,
            valid_from,
            valid_to,
            method,
            rule_version,
            latest_verdict,
            latest_known_at,
            latest_reviewer,
        ) = row

        if cid in disputed_ids:
            reason = "disputed_slot"
        elif latest_verdict == "review":
            reason = "pending_review"
        elif latest_verdict is None:
            reason = "unreviewed"
        else:
            continue

        ev_rows = db.execute(
            """
            SELECT e.observation, e.locator, e.stance, e.linked_at,
                   o.available_at, o.timestamp_inferred
            FROM evidence e
            JOIN observation o ON o.id = e.observation
            WHERE e.claim = ? AND e.linked_at <= ?
            ORDER BY e.linked_at, e.observation, e.locator
            """,
            (cid, cutoff),
        ).fetchall()

        sup_obs = {r[0] for r in ev_rows if r[2] == "supports"}
        opp_obs = {r[0] for r in ev_rows if r[2] == "opposes"}
        eligible_sup = {
            r[0]
            for r in ev_rows
            if r[2] == "supports" and r[4] <= cutoff and r[5] == 0
        }
        inferred_sup = {
            r[0]
            for r in ev_rows
            if r[2] == "supports" and r[5] == 1
        }
        items.append(
            ReviewQueueItem(
                claim_id=cid,
                queue_reason=reason,
                subject=subject,
                predicate=predicate,
                scope=scope,
                target=target,
                value=value,
                valid_from=valid_from,
                valid_to=valid_to,
                method=method,
                rule_version=rule_version,
                latest_verdict=latest_verdict,
                latest_known_at=latest_known_at,
                latest_reviewer=latest_reviewer,
                supporting_observations=len(sup_obs),
                opposing_observations=len(opp_obs),
                as_of_eligible_support=len(eligible_sup),
                inferred_timestamp_support=len(inferred_sup),
                observation_ids=sorted(sup_obs | opp_obs),
                locators=[r[1] for r in ev_rows],
            )
        )

    priority = {"disputed_slot": 0, "pending_review": 1, "unreviewed": 2}
    items.sort(key=lambda x: (priority[x.queue_reason], x.latest_known_at or 0, x.claim_id))
    return items


def resolve_review_item(
    db: sqlite3.Connection,
    *,
    claim_id: str,
    verdict: str,
    reviewer: str,
    known_at_us: int,
    now_us: int | None = None,
    additional_evidence: dict[str, Any] | None = None,
    commit: bool = False,
) -> dict[str, Any]:
    """Adjudicate one queued ontology claim via ``knowledge.adjudicate()``.

    Preserves ``ontology/contract.sql`` triggers (``proof_required`` and ``decision_order``).
    Optionally attaches additional supporting or opposing evidence before deciding.
    """
    knowledge.init(db)
    clock_us = known_at_us if now_us is None else now_us
    if additional_evidence is not None:
        ev = dict(additional_evidence)
        ev["type"] = "evidence"
        ev["claim"] = claim_id
        knowledge.adjudicate(db, ev, now_us=clock_us)

    knowledge.adjudicate(
        db,
        {
            "type": "decision",
            "claim": claim_id,
            "known_at": known_at_us,
            "verdict": verdict,
            "reviewer": reviewer,
        },
        now_us=clock_us,
    )
    if commit:
        db.commit()
    return {
        "claim_id": claim_id,
        "verdict": verdict,
        "reviewer": reviewer,
        "known_at_us": known_at_us,
    }


def export_accepted_graph_jsonl(
    db: sqlite3.Connection,
    *,
    valid_at_us: int,
    as_of_us: int,
    output_path: Path | str,
    include_disputed: bool = False,
) -> dict[str, Any]:
    """Project bitemporal accepted claims into an ``ontology-kg``-compatible typed JSONL graph.

    Only claims returned by ``knowledge.query(db, valid_at_us, as_of_us)`` are emitted
    (guarantees ``timestamp_inferred = 0``, ``method != 'inferred'``, and cutoff-safe evidence).
    """
    rows = knowledge.query(db, valid_at=valid_at_us, as_of=as_of_us)
    selected = [
        r for r in rows if include_disputed or r["status"] == "accepted"
    ]
    node_ids: set[str] = set()
    for r in selected:
        node_ids.add(r["subject"])
        if r["target"] is not None:
            node_ids.add(r["target"])

    node_kinds: dict[str, str] = {}
    if node_ids:
        placeholders = ",".join("?" for _ in node_ids)
        for nid, kind in db.execute(
            f"SELECT id, kind FROM node WHERE id IN ({placeholders})",
            tuple(sorted(node_ids)),
        ).fetchall():
            node_kinds[nid] = kind

    # Group scalar attributes per entity and emit target-links as typed relations.
    entity_props: dict[str, dict[str, Any]] = {nid: {} for nid in sorted(node_ids)}
    relations: list[dict[str, Any]] = []

    for r in selected:
        ev_obs = [e["observation"] for e in r["evidence"]]
        if r["target"] is not None:
            relations.append(
                {
                    "op": "relate",
                    "from": r["subject"],
                    "rel": r["predicate"],
                    "to": r["target"],
                    "properties": {
                        "claim_id": r["id"],
                        "scope": r["scope"],
                        "status": r["status"],
                        "observations": r["observations"],
                        "origins": r["origins"],
                        "evidence_observations": ev_obs,
                        "valid_at_us": valid_at_us,
                        "as_of_us": as_of_us,
                    },
                }
            )
        else:
            entity_props[r["subject"]][r["predicate"]] = {
                "value": r["value"],
                "claim_id": r["id"],
                "scope": r["scope"],
                "status": r["status"],
                "evidence_observations": ev_obs,
            }

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for nid in sorted(node_ids):
        lines.append(
            json.dumps(
                {
                    "op": "create",
                    "entity": {
                        "id": nid,
                        "type": node_kinds.get(nid, "entity"),
                        "properties": entity_props.get(nid, {}),
                    },
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
    for rel in relations:
        lines.append(json.dumps(rel, ensure_ascii=False, sort_keys=True))

    out.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return {
        "output_path": str(out),
        "valid_at_us": valid_at_us,
        "as_of_us": as_of_us,
        "entities_exported": len(node_ids),
        "relations_exported": len(relations),
        "claims_projected": len(selected),
    }

"""Append-only ontology ingestion, human review, and bitemporal queries.

Thin transactional layer over ``ontology/contract.sql`` (the schema) and
``ontology/as_of.sql`` (the cutoff query). Every function takes the caller's
``sqlite3.Connection`` and leaves unrelated tables alone, so the ontology can
live in a database that already holds acquisition caches and other state.

Only :func:`init` commits. :func:`observe`, :func:`adjudicate` and
:func:`query` never commit, so a caller can wrap a whole batch in one
transaction and roll it back on error.
"""

from __future__ import annotations

from hashlib import sha256
import json
import re
import sqlite3
from pathlib import Path

__all__ = ["init", "observe", "adjudicate", "query"]


_ROOT = Path(__file__).resolve().parents[1]
_CONTRACT_PATH = _ROOT / "ontology" / "contract.sql"
_AS_OF_PATH = _ROOT / "ontology" / "as_of.sql"

_RECEIPTS_SQL = """CREATE TABLE IF NOT EXISTS ingest_receipt (
    batch_id TEXT NOT NULL CHECK (length(trim(batch_id)) > 0),
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    source TEXT NOT NULL CHECK (length(trim(source)) > 0),
    item TEXT NOT NULL CHECK (length(trim(item)) > 0),
    revision TEXT NOT NULL CHECK (length(trim(revision)) > 0),
    observation TEXT NOT NULL REFERENCES observation,
    PRIMARY KEY (batch_id, ordinal)
) STRICT;
CREATE TRIGGER IF NOT EXISTS ingest_receipt_no_update BEFORE UPDATE ON ingest_receipt
BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER IF NOT EXISTS ingest_receipt_no_delete BEFORE DELETE ON ingest_receipt
BEGIN SELECT RAISE(ABORT, 'append only'); END;
"""

_METHODS = ("reported", "measured")
_STANCES = ("supports", "opposes")
_VERDICTS = ("accept", "reject", "withdraw", "review")
_TYPES = ("node", "occurrence", "claim", "evidence", "decision")


def _nonblank(name, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(name + " must be a non-blank string")
    return value


def _us(name, value):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(name + " must be an int of UTC microseconds")
    if value < 0:
        raise ValueError(name + " must be >= 0")
    return value


def _node_id(value):
    _nonblank("id", value)
    if value.find(":") < 1 or value.endswith(":"):
        raise ValueError("node id must read '<scope>:<key>', colon required")
    return value


def init(db: sqlite3.Connection) -> None:
    """Create the ontology tables idempotently, then commit.

    Reuses ``ontology/contract.sql`` plus a private ``ingest_receipt``
    table that keeps receipt identity ``(batch_id, ordinal)`` apart from
    material identity. Safe to call repeatedly and safe alongside other
    tables. Call before opening a transaction: setting up the schema
    commits, everything else in this module does not.
    """
    db.execute("PRAGMA foreign_keys = ON")
    text = _CONTRACT_PATH.read_text(encoding="utf-8")
    text = re.sub(r"CREATE\s+TABLE\s+", "CREATE TABLE IF NOT EXISTS ",
                  text, flags=re.IGNORECASE)
    text = re.sub(r"CREATE\s+TRIGGER\s+", "CREATE TRIGGER IF NOT EXISTS ",
                  text, flags=re.IGNORECASE)
    text = re.sub(r"CREATE\s+(UNIQUE\s+)?INDEX\s+",
                  r"CREATE \1INDEX IF NOT EXISTS ", text,
                  flags=re.IGNORECASE)
    db.executescript(text)
    cols = {row[1] for row in db.execute("PRAGMA table_info(observation)").fetchall()}
    if "timestamp_inferred" not in cols:
        db.execute(
            "ALTER TABLE observation ADD COLUMN timestamp_inferred"
            " INTEGER NOT NULL DEFAULT 0 CHECK (timestamp_inferred IN (0, 1))"
        )
    db.executescript(_RECEIPTS_SQL)
    db.commit()


def observe(db: sqlite3.Connection, *, batch_id: str, ordinal: int,
            source: str, item: str, revision: str,
            seen_us: int, available_us: int,
            origin: str | None = None,
            timestamp_inferred: bool = False) -> str:
    """File one ingest receipt; return the observation id. No commit.

    The observation id is derived from the material triple
    ``(source, item, revision)``: re-ingesting the same material under a
    different receipt returns the same id and records the extra receipt.
    Repeating a receipt ``(batch_id, ordinal)`` with the same triple is a
    harmless retry and returns the existing id. Anything else that reuses
    an identity for different content -- same receipt pointing at another
    triple, or the same triple with a different origin or timestamps --
    raises ValueError and writes nothing.
    """
    db.execute("PRAGMA foreign_keys = ON")
    _nonblank("batch_id", batch_id)
    if isinstance(ordinal, bool) or not isinstance(ordinal, int) or ordinal < 0:
        raise ValueError("ordinal must be an int >= 0")
    _nonblank("source", source)
    _nonblank("item", item)
    _nonblank("revision", revision)
    _us("seen_us", seen_us)
    _us("available_us", available_us)
    if available_us < seen_us:
        raise ValueError("available_us must be >= seen_us")
    if origin is not None:
        _nonblank("origin", origin)
    if not isinstance(timestamp_inferred, bool):
        raise ValueError("timestamp_inferred must be a bool")
    inferred_flag = int(timestamp_inferred)

    hit = db.execute(
        "SELECT source, item, revision, observation FROM ingest_receipt"
        " WHERE batch_id = ? AND ordinal = ?",
        (batch_id, ordinal)).fetchone()
    if hit is not None:
        if (hit[0], hit[1], hit[2]) != (source, item, revision):
            raise ValueError("receipt (batch_id, ordinal) already filed"
                             " for a different material")
        return hit[3]

    obs_id = "obs:" + sha256(json.dumps([source, item, revision]).encode()).hexdigest()
    row = db.execute(
        "SELECT origin, first_seen_at, available_at, timestamp_inferred FROM observation"
        " WHERE source = ? AND item = ? AND revision = ?",
        (source, item, revision)).fetchone()
    if row is not None:
        if (
            row[0] != origin
            or row[1] != seen_us
            or row[2] != available_us
            or row[3] != inferred_flag
        ):
            raise ValueError("material already observed with"
                             " different origin or timestamps")
    else:
        db.execute(
            "INSERT INTO observation"
            "(id, source, item, revision, origin, first_seen_at, available_at, timestamp_inferred)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (obs_id, source, item, revision, origin,
             seen_us, available_us, inferred_flag),
        )
    db.execute("INSERT INTO ingest_receipt VALUES (?, ?, ?, ?, ?, ?)",
               (batch_id, ordinal, source, item, revision, obs_id))
    return obs_id


def adjudicate(db: sqlite3.Connection, record: dict, now_us: int) -> None:
    """Record one raw human declaration. No commit.

    Exact input -- one dict per call, ``type`` picks the shape::

        {"type": "node", "id": "issuer:17", "kind": "issuer"}
        {"type": "occurrence", "id": "policy:cut",
         "category": "rate-change", "happened_at": 12}
        {"type": "claim", "id": "c", "subject": "policy:cut",
         "predicate": "cut_bp", "scope": "primary",
         "target": None, "value": "50",
         "valid_from": 10, "valid_to": 90,
         "method": "reported", "rule_version": "rules/1"}
        {"type": "evidence", "claim": "c", "observation": "<observe() id>",
         "locator": "title", "stance": "supports", "linked_at": 3}
        {"type": "decision", "claim": "c", "known_at": 5,
         "verdict": "accept", "reviewer": "editor"}

    Rules: ``happened_at`` and ``valid_to`` may be None (unknown business
    time stays an observation; it is never invented). A claim carries
    exactly one of ``target`` (a node id) or ``value`` (a scalar).
    ``method`` is ``reported`` or ``measured`` only: model labels such as
    ``inferred`` are rejected, never promoted. ``locator`` names the
    position inside the observation (for example ``title``). ``verdict``
    includes ``withdraw``; withdrawals stay in history. Knowledge times
    (``linked_at``, ``known_at``) beyond the trusted write clock
    ``now_us`` are rejected: importing older material must not backdate
    the knowledge clock. Contract violations (foreign keys, proof and
    ordering triggers, append-only guards) surface as
    ``sqlite3.IntegrityError``.
    """
    db.execute("PRAGMA foreign_keys = ON")
    if not isinstance(record, dict):
        raise ValueError("record must be a dict with a 'type' key")
    _us("now_us", now_us)
    kind = record.get("type")

    if kind == "node":
        db.execute("INSERT INTO node VALUES (?, ?)",
                   (_node_id(record.get("id")),
                    _nonblank("kind", record.get("kind"))))
    elif kind == "occurrence":
        happened = record.get("happened_at")
        if happened is not None:
            _us("happened_at", happened)
        db.execute("INSERT INTO occurrence VALUES (?, ?, ?)",
                   (_node_id(record.get("id")),
                    _nonblank("category", record.get("category")),
                    happened))
    elif kind == "claim":
        target = record.get("target")
        value = record.get("value")
        if (target is None) == (value is None):
            raise ValueError("claim needs exactly one of target or value")
        if target is not None:
            _node_id(target)
        if value is not None:
            _nonblank("value", value)
        method = record.get("method")
        if method not in _METHODS:
            raise ValueError("method must be 'reported' or 'measured';"
                             " model labels are never promoted")
        valid_from = _us("valid_from", record.get("valid_from"))
        valid_to = record.get("valid_to")
        if valid_to is not None:
            _us("valid_to", valid_to)
            if valid_to <= valid_from:
                raise ValueError("valid_to must be > valid_from")
        db.execute("INSERT INTO assertion VALUES"
                   " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (_nonblank("id", record.get("id")),
                    _node_id(record.get("subject")),
                    _nonblank("predicate", record.get("predicate")),
                    _nonblank("scope", record.get("scope")),
                    target, value, valid_from, valid_to, method,
                    _nonblank("rule_version", record.get("rule_version"))))
    elif kind == "evidence":
        linked_at = _us("linked_at", record.get("linked_at"))
        if linked_at > now_us:
            raise ValueError("linked_at is beyond the trusted write clock")
        stance = record.get("stance")
        if stance not in _STANCES:
            raise ValueError("stance must be 'supports' or 'opposes'")
        db.execute("INSERT INTO evidence VALUES (?, ?, ?, ?, ?)",
                   (_nonblank("claim", record.get("claim")),
                    _nonblank("observation", record.get("observation")),
                    _nonblank("locator", record.get("locator")),
                    stance, linked_at))
    elif kind == "decision":
        known_at = _us("known_at", record.get("known_at"))
        if known_at > now_us:
            raise ValueError("known_at is beyond the trusted write clock")
        verdict = record.get("verdict")
        if verdict not in _VERDICTS:
            raise ValueError("verdict must be one of " + "/".join(_VERDICTS))
        db.execute("INSERT INTO decision VALUES (?, ?, ?, ?)",
                   (_nonblank("claim", record.get("claim")),
                    known_at, verdict,
                    _nonblank("reviewer", record.get("reviewer"))))
    else:
        raise ValueError("record['type'] must be one of "
                         + "/".join(_TYPES))
    return None


def query(db: sqlite3.Connection, valid_at: int, as_of: int) -> list[dict]:
    """Read-only bitemporal lookup. No commit and no writes.

    Reuses ``ontology/as_of.sql``: only claims whose business interval
    covers ``valid_at`` (left-closed, right-open) and whose latest
    decision at ``as_of`` is ``accept`` appear, with evidence cut off at
    ``as_of`` on both clocks (``linked_at`` and the observation's
    ``available_at``). Each dict carries the claim, its ``accepted`` or
    ``disputed`` status, counts, and the cutoff-safe evidence rows with
    their observation ids.
    """
    _us("valid_at", valid_at)
    _us("as_of", as_of)
    sql = _AS_OF_PATH.read_text(encoding="utf-8")
    rows = db.execute(sql, {"valid_at": valid_at, "as_of": as_of}).fetchall()
    out = []
    for claim_id, observations, origins, status in rows:
        found = db.execute(
            "SELECT subject, predicate, scope, target, value"
            " FROM assertion WHERE id = ?", (claim_id,)).fetchone()
        links = db.execute(
            "SELECT e.observation, e.locator, e.stance, e.linked_at,"
            " o.origin, o.available_at FROM evidence e"
            " JOIN observation o ON o.id = e.observation"
            " WHERE e.claim = ? AND e.linked_at <= ?"
            " AND o.available_at <= ? AND o.timestamp_inferred = 0"
            " ORDER BY e.linked_at, e.observation, e.locator",
            (claim_id, as_of, as_of)).fetchall()
        out.append({
            "id": claim_id,
            "subject": found[0],
            "predicate": found[1],
            "scope": found[2],
            "target": found[3],
            "value": found[4],
            "observations": observations,
            "origins": origins,
            "status": status,
            "evidence": [{
                "observation": link[0],
                "locator": link[1],
                "stance": link[2],
                "linked_at": link[3],
                "origin": link[4],
                "available_at": link[5],
            } for link in links],
        })
    return out

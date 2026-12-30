-- Standalone conformance model. Run only in an empty SQLite database.
-- All instants are UTC epoch microseconds. No process or host time defaults.
PRAGMA foreign_keys = ON;
PRAGMA recursive_triggers = ON;

CREATE TABLE node (
    id TEXT PRIMARY KEY CHECK (instr(id, ':') > 1 AND substr(id, -1) <> ':'),
    kind TEXT NOT NULL CHECK (length(trim(kind)) > 0)
) STRICT;

CREATE TABLE occurrence (
    id TEXT PRIMARY KEY REFERENCES node,
    category TEXT NOT NULL CHECK (length(trim(category)) > 0),
    happened_at INTEGER
) STRICT;
CREATE TRIGGER event_kind BEFORE INSERT ON occurrence
WHEN (SELECT kind FROM node WHERE id = NEW.id) <> 'event'
BEGIN SELECT RAISE(ABORT, 'occurrence requires an event node'); END;

CREATE TABLE observation (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL CHECK (length(trim(source)) > 0),
    item TEXT NOT NULL CHECK (length(trim(item)) > 0),
    revision TEXT NOT NULL CHECK (length(trim(revision)) > 0),
    origin TEXT CHECK (length(trim(origin)) > 0),
    first_seen_at INTEGER NOT NULL,
    available_at INTEGER CHECK (available_at >= first_seen_at),
    timestamp_inferred INTEGER NOT NULL DEFAULT 0 CHECK (timestamp_inferred IN (0, 1)),
    UNIQUE (source, item, revision)
) STRICT;

-- One slot is single-valued. For a set of links, scope includes role and target.
CREATE TABLE assertion (
    id TEXT PRIMARY KEY,
    subject TEXT NOT NULL REFERENCES node,
    predicate TEXT NOT NULL CHECK (length(trim(predicate)) > 0),
    scope TEXT NOT NULL CHECK (length(trim(scope)) > 0),
    target TEXT REFERENCES node,
    value TEXT CHECK (length(trim(value)) > 0),
    valid_from INTEGER NOT NULL,
    valid_to INTEGER CHECK (valid_to > valid_from),
    method TEXT NOT NULL CHECK (method IN ('reported', 'measured', 'inferred')),
    rule_version TEXT NOT NULL CHECK (length(trim(rule_version)) > 0),
    CHECK ((target IS NULL) <> (value IS NULL))
) STRICT;
CREATE INDEX slot_lookup ON assertion(subject, predicate, scope, valid_from);
CREATE INDEX link_lookup ON assertion(target, predicate) WHERE target IS NOT NULL;

CREATE TABLE evidence (
    claim TEXT NOT NULL REFERENCES assertion,
    observation TEXT NOT NULL REFERENCES observation,
    locator TEXT NOT NULL CHECK (length(trim(locator)) > 0),
    stance TEXT NOT NULL CHECK (stance IN ('supports', 'opposes')),
    linked_at INTEGER NOT NULL,
    PRIMARY KEY (claim, observation, locator)
) STRICT;
CREATE INDEX evidence_lookup ON evidence(observation, claim);

-- A decision remains in history, even if the same claim is later withdrawn.
CREATE TABLE decision (
    claim TEXT NOT NULL REFERENCES assertion,
    known_at INTEGER NOT NULL,
    verdict TEXT NOT NULL CHECK (verdict IN ('accept', 'reject', 'withdraw', 'review')),
    reviewer TEXT NOT NULL CHECK (length(trim(reviewer)) > 0),
    PRIMARY KEY (claim, known_at)
) STRICT;
CREATE TRIGGER decision_order BEFORE INSERT ON decision
WHEN EXISTS (SELECT 1 FROM decision WHERE claim = NEW.claim AND known_at >= NEW.known_at)
BEGIN SELECT RAISE(ABORT, 'out of order decision'); END;
CREATE TRIGGER proof_required BEFORE INSERT ON decision
WHEN NEW.verdict = 'accept' AND NOT EXISTS (
    SELECT 1 FROM evidence e JOIN observation o ON o.id = e.observation
    WHERE e.claim = NEW.claim AND e.stance = 'supports'
      AND e.linked_at <= NEW.known_at AND o.available_at <= NEW.known_at
)
BEGIN SELECT RAISE(ABORT, 'acceptance requires available evidence'); END;

CREATE TRIGGER node_no_update BEFORE UPDATE ON node
BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER node_no_delete BEFORE DELETE ON node
BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER occurrence_no_update BEFORE UPDATE ON occurrence
BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER occurrence_no_delete BEFORE DELETE ON occurrence
BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER observation_no_update BEFORE UPDATE ON observation
BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER observation_no_delete BEFORE DELETE ON observation
BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER assertion_no_update BEFORE UPDATE ON assertion
BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER assertion_no_delete BEFORE DELETE ON assertion
BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER evidence_no_update BEFORE UPDATE ON evidence
BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER evidence_no_delete BEFORE DELETE ON evidence
BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER decision_no_update BEFORE UPDATE ON decision
BEGIN SELECT RAISE(ABORT, 'append only'); END;
CREATE TRIGGER decision_no_delete BEFORE DELETE ON decision
BEGIN SELECT RAISE(ABORT, 'append only'); END;

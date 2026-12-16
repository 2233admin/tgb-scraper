"""Behaviour of nmd_runtime.knowledge: receipts, human review, cutoffs."""
import sqlite3
import unittest

from nmd_runtime import knowledge


NOW = 1_000_000


class KnowledgeTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        knowledge.init(self.db)
        self._receipts = 0

    # -- helpers ------------------------------------------------------
    def see(self, source="wire", item="42", revision="rev-1", seen=1,
            ready=2, origin="wire:42", batch="b1", ordinal=None):
        if ordinal is None:
            ordinal = self._receipts
            self._receipts += 1
        return knowledge.observe(
            self.db, batch_id=batch, ordinal=ordinal, source=source,
            item=item, revision=revision, seen_us=seen,
            available_us=ready, origin=origin)

    def judge(self, record, now=NOW):
        knowledge.adjudicate(self.db, record, now)

    def node(self, id, kind="event"):
        self.judge({"type": "node", "id": id, "kind": kind})

    def event(self, id, category="rate-change", at=12):
        self.node(id, "event")
        self.judge({"type": "occurrence", "id": id,
                    "category": category, "happened_at": at})

    def claim(self, id, subject, predicate, value=None, target=None,
              scope="primary", valid_from=10, valid_to=90,
              method="reported", rule="rules/1"):
        self.judge({"type": "claim", "id": id, "subject": subject,
                    "predicate": predicate, "scope": scope,
                    "target": target, "value": value,
                    "valid_from": valid_from, "valid_to": valid_to,
                    "method": method, "rule_version": rule})

    def cite(self, key, obs, stance="supports", at=3, now=NOW):
        self.judge({"type": "evidence", "claim": key, "observation": obs,
                    "locator": "title", "stance": stance, "linked_at": at},
                   now)

    def decide(self, key, at, verdict="accept", now=NOW):
        self.judge({"type": "decision", "claim": key, "known_at": at,
                    "verdict": verdict, "reviewer": "editor"}, now)

    def view(self, cutoff, business=10):
        rows = knowledge.query(self.db, business, cutoff)
        return [(d["id"], d["observations"], d["origins"], d["status"])
                for d in rows]

    # -- init ---------------------------------------------------------
    def test_init_is_idempotent_and_keeps_other_tables(self):
        self.db.execute("CREATE TABLE misc (id TEXT PRIMARY KEY)")
        self.db.execute("INSERT INTO misc VALUES ('kept')")
        knowledge.init(self.db)
        knowledge.init(self.db)
        self.assertEqual(
            self.db.execute("SELECT id FROM misc").fetchall(), [("kept",)])
        self.see()
        self.event("policy:cut")

    # -- observe ------------------------------------------------------
    def test_observe_reuses_material_across_receipts(self):
        first = self.see()
        again = self.see(batch="b2", ordinal=0)
        self.assertEqual(first, again)
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM observation").fetchone(),
            (1,))
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM ingest_receipt").fetchone(),
            (2,))

    def test_observe_replays_same_receipt(self):
        first = self.see(batch="b1", ordinal=7)
        self.assertEqual(self.see(batch="b1", ordinal=7), first)
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM observation").fetchone(),
            (1,))

    def test_observe_rejects_changed_identity(self):
        self.see(batch="b1", ordinal=0)
        with self.assertRaises(ValueError):
            self.see(batch="b1", ordinal=0, revision="rev-2")
        with self.assertRaises(ValueError):
            self.see(batch="b9", ordinal=9, origin="other:1")
        with self.assertRaises(ValueError):
            self.see(batch="b9", ordinal=9, seen=5, ready=6)
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM observation").fetchone(),
            (1,))

    def test_observe_validates_clock_and_shape(self):
        with self.assertRaises(ValueError):
            self.see(seen=5, ready=4)
        with self.assertRaises(ValueError):
            self.see(source="  ")
        with self.assertRaises(ValueError):
            self.see(batch="b1", ordinal=-1)
        with self.assertRaises(ValueError):
            self.see(origin="  ")

    def test_no_implicit_commit(self):
        self.assertFalse(self.db.in_transaction)
        self.see()
        self.assertTrue(self.db.in_transaction)
        self.db.rollback()
        self.node("tool:A", "tool")
        self.assertTrue(self.db.in_transaction)

    # -- adjudicate ---------------------------------------------------
    def test_adjudicate_rejects_model_labels(self):
        self.event("tool:A")
        with self.assertRaises(ValueError):
            self.claim("guess", "tool:A", "version", value="3",
                       method="inferred")
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM assertion").fetchone(),
            (0,))

    def test_adjudicate_rejects_knowledge_time_beyond_write_clock(self):
        self.event("tool:A")
        obs = self.see()
        self.claim("v", "tool:A", "version", value="2")
        with self.assertRaises(ValueError):
            self.cite("v", obs, at=50, now=49)
        with self.assertRaises(ValueError):
            self.decide("v", 60, now=59)

    def test_adjudicate_contract_guards(self):
        with self.assertRaises(ValueError):
            self.node("nocolon", "tool")
        self.node("jobs:pull", "workflow")
        with self.assertRaises(sqlite3.IntegrityError):
            self.judge({"type": "occurrence", "id": "jobs:pull",
                        "category": "execution", "happened_at": 12})
        self.event("run:1", category="execution")
        with self.assertRaises(ValueError):
            self.claim("bad", "run:1", "runs",
                       value="x", target="jobs:pull")
        with self.assertRaises(ValueError):
            self.claim("bad", "run:1", "runs")
        with self.assertRaises(ValueError):
            self.judge({"type": "mystery"})
        with self.assertRaises(sqlite3.IntegrityError):
            self.claim("orphan", "run:1", "runs", target="jobs:absent")
        self.claim("lonely", "run:1", "outcome", value="failed")
        with self.assertRaises(sqlite3.IntegrityError):
            self.decide("lonely", 5)
        self.decide("lonely", 5, "reject")

    def test_decision_order_and_duplicate_evidence(self):
        self.event("policy:cut")
        obs = self.see()
        self.claim("c", "policy:cut", "cut_bp", value="50")
        self.cite("c", obs)
        self.decide("c", 5)
        with self.assertRaises(sqlite3.IntegrityError):
            self.decide("c", 5)
        with self.assertRaises(sqlite3.IntegrityError):
            self.decide("c", 4)
        with self.assertRaises(sqlite3.IntegrityError):
            self.cite("c", obs)

    # -- end to end ---------------------------------------------------
    def test_dispute_and_correction(self):
        self.event("policy:cut")
        first = self.see(source="wire")
        second = self.see(source="press", batch="b2", ordinal=0)
        self.assertNotEqual(first, second)
        self.claim("c", "policy:cut", "cut_bp", value="50")
        self.cite("c", first)
        self.cite("c", second)
        self.assertEqual(self.view(4), [])
        self.decide("c", 5)
        fix_obs = self.see(source="wire", revision="rev-2",
                           seen=6, ready=7, batch="b3", ordinal=0)
        self.claim("fix", "policy:cut", "cut_bp", value="25")
        self.cite("fix", fix_obs, at=8)
        self.decide("fix", 9)
        self.decide("c", 10, "withdraw")
        self.assertEqual(self.view(8), [("c", 2, 1, "accepted")])
        self.assertEqual(self.view(9),
                         [("c", 2, 1, "disputed"), ("fix", 1, 1, "disputed")])
        self.assertEqual(self.view(10), [("fix", 1, 1, "accepted")])
        self.assertEqual(self.view(10, business=90), [])
        self.assertEqual(self.view(10, business=10), self.view(10))

    def test_late_material_does_not_backdate(self):
        self.node("tool:A", "tool")
        late = self.see(source="logs", item="rel",
                        revision="rev-late", seen=10, ready=15,
                        origin=None, batch="b1", ordinal=0)
        self.claim("v", "tool:A", "version", value="2")
        with self.assertRaises(sqlite3.IntegrityError):
            self.decide("v", 4)
        self.assertEqual(self.view(20), [])
        self.cite("v", late, at=17)
        with self.assertRaises(sqlite3.IntegrityError):
            self.decide("v", 16)
        self.decide("v", 17)
        self.assertEqual(self.view(16), [])
        self.assertEqual(self.view(17), [("v", 1, 0, "accepted")])
        other = self.see(source="notes", item="rel", revision="rev-other",
                         seen=16, ready=18, origin=None,
                         batch="b2", ordinal=0)
        self.cite("v", other, stance="opposes", at=19)
        self.assertEqual(self.view(19), [("v", 1, 0, "disputed")])
        self.decide("v", 20, "reject")
        self.assertEqual(self.view(20), [])
        self.assertEqual(self.view(17), [("v", 1, 0, "accepted")])

    def test_query_evidence_is_cutoff_safe(self):
        self.node("tool:A", "tool")
        late = self.see(source="logs", item="rel", revision="rev-late",
                        seen=10, ready=15, origin=None)
        self.claim("v", "tool:A", "version", value="2")
        self.cite("v", late, at=17)
        self.decide("v", 17)
        rows = knowledge.query(self.db, 10, 17)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(
            (row["subject"], row["predicate"], row["scope"],
             row["target"], row["value"], row["status"]),
            ("tool:A", "version", "primary", None, "2", "accepted"))
        self.assertEqual(
            [(link["observation"], link["locator"], link["stance"])
             for link in row["evidence"]],
            [(late, "title", "supports")])
        self.assertEqual(
            knowledge.query(self.db, 10, 16), [])


if __name__ == "__main__":
    unittest.main()

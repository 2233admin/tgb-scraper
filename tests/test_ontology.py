"""Offline contract traces. Times are UTC microseconds relative to the epoch."""
import sqlite3
import unittest
from pathlib import Path

from newsroom.material import Material


ROOT = Path(__file__).resolve().parents[1] / "ontology"


class OntologyTrace(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript((ROOT / "contract.sql").read_text(encoding="utf-8"))
        self.query = (ROOT / "as_of.sql").read_text(encoding="utf-8")
        self.sql = self.db.execute

    def view(self, cutoff, business_time=50):
        return self.sql(self.query, {"as_of": cutoff, "valid_at": business_time}).fetchall()

    def material(self, name, source, title, origin, seen=1, ready=2):
        m = Material.from_row(source, name, {"item_key": "42", "title": title})
        digest = m.version(title, "", source)
        self.sql("INSERT INTO observation VALUES (?,?,?,?,?,?,?)",
                 (name, m.source, m.item, digest, origin, seen, ready))

    def claim(self, key, subject, predicate, value=None, target=None, method="reported"):
        self.sql("INSERT INTO assertion VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (key, subject, predicate, "primary", target, value, 10, 90, method, "rules/1"))

    def cite(self, key, obs, stance="supports", at=3):
        self.sql("INSERT INTO evidence VALUES (?,?,?,?,?)", (key, obs, "title", stance, at))

    def decide(self, key, at, verdict="accept"):
        self.sql("INSERT INTO decision VALUES (?,?,?,?)", (key, at, verdict, "editor"))

    def test_policy_reprint_dispute_and_correction(self):
        self.sql("INSERT INTO node VALUES (?,?)", ("policy:cut", "event"))
        self.sql("INSERT INTO occurrence VALUES (?,?,?)", ("policy:cut", "rate-change", 12))
        self.material("a", "wire", "cut 50 bp", "wire:42")
        self.material("b", "press", "cut 50 bp", "wire:42")
        self.claim("c", "policy:cut", "cut_bp", "50")
        self.cite("c", "a")
        self.cite("c", "b")
        with self.assertRaises(sqlite3.IntegrityError):
            self.cite("c", "b")
        self.assertEqual(self.view(4), [])
        self.decide("c", 5)
        self.material("a2", "wire", "cut 25 bp", "wire:42", 6, 7)
        self.claim("fix", "policy:cut", "cut_bp", "25")
        self.cite("fix", "a2", at=8)
        self.decide("fix", 9)
        self.decide("c", 10, "withdraw")
        self.assertEqual(self.view(8), [("c", 2, 1, "accepted")])
        self.assertEqual(self.view(9), [("c", 2, 1, "disputed"), ("fix", 1, 1, "disputed")])
        self.assertEqual(self.view(10), [("fix", 1, 1, "accepted")])
        self.assertEqual(self.view(10, 90), [])
        self.assertEqual(self.view(10, 10), self.view(10))

    def test_two_runs_of_one_tool_are_distinct(self):
        self.sql("INSERT INTO node VALUES (?,?)", ("jobs:pull", "workflow"))
        for run, result in [("run:1", "failed"), ("run:2", "ok")]:
            self.sql("INSERT INTO node VALUES (?,?)", (run, "event"))
            self.sql("INSERT INTO occurrence VALUES (?,?,?)", (run, "execution", 12))
            self.material(run, run, result, None)
            self.claim(run, run, "outcome", result)
            self.claim(run + "-job", run, "runs", target="jobs:pull")
            for key in (run, run + "-job"):
                self.cite(key, run)
                self.decide(key, 5)
        self.assertEqual(self.view(5), [(k, 1, 0, "accepted") for k in
                                      ("run:1", "run:1-job", "run:2", "run:2-job")])
        with self.assertRaises(sqlite3.IntegrityError):
            self.claim("orphan", "run:1", "runs", target="jobs:absent")

    def test_evidence_arrival_and_review_do_not_backdate(self):
        self.sql("INSERT INTO node VALUES (?,?)", ("tool:A", "tool"))
        self.material("late", "logs", "release 2", None, 10, 15)
        self.claim("v", "tool:A", "version", "2")
        with self.assertRaises(sqlite3.IntegrityError):
            self.decide("v", 4)
        self.assertEqual(self.view(20), [])
        self.cite("v", "late", at=17)
        with self.assertRaises(sqlite3.IntegrityError):
            self.decide("v", 16)
        self.decide("v", 17)
        self.assertEqual(self.view(16), [])
        self.assertEqual(self.view(17), [("v", 1, 0, "accepted")])
        self.material("other", "notes", "release disputed", None, 16, 18)
        self.cite("v", "other", "opposes", 19)
        self.assertEqual(self.view(19), [("v", 1, 0, "disputed")])
        self.decide("v", 20, "reject")
        self.assertEqual(self.view(20), [])
        self.assertEqual(self.view(17), [("v", 1, 0, "accepted")])

    def test_inference_is_not_an_observation_and_history_cannot_be_overwritten(self):
        self.sql("INSERT INTO node VALUES (?,?)", ("tool:A", "tool"))
        self.material("r", "notes", "possible release", "note:1")
        self.claim("guess", "tool:A", "version", "3", method="inferred")
        self.cite("guess", "r")
        self.decide("guess", 5)
        self.assertEqual(self.view(6), [])
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql("UPDATE observation SET revision = ?", ("replaced",))
        with self.assertRaises(sqlite3.IntegrityError):
            self.sql("DELETE FROM decision")
        with self.assertRaises(sqlite3.IntegrityError):
            self.material("early", "notes", "bad clock", None, 6, 5)

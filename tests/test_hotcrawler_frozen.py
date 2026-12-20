"""Frozen regression for hot_rows pure functions (KR1: fixed snapshots replay;
KR2: same version + same input => same output). Fixture recorded by tools/record_freeze.py.
"""
import json
from pathlib import Path

import hot.rows as hot
from nmd_runtime.crawler_jobs import Job, load_jobs

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hot-crawler"


def load_pairs():
    with open(FIXTURES / "eval_freeze_hotcrawler.json", encoding="utf-8") as f:
        return json.load(f)


def replay(fn, args):
    if fn in ("load_jobs_file", "load_jobs_missing"):
        jobs = load_jobs(FIXTURES / args[0])
        return [{"argv": j.argv, "board": j.board, "fields": j.fields,
                 "key": j.key, "date": j.date} for j in jobs]
    if fn == "build_rows":
        recs, spec = args
        job = Job(id=spec["id"], argv=spec["argv"], board=spec["board"],
                      fields=spec["fields"], key=spec["key"], date=spec["date"])
        return hot.build_rows(recs, job)
    return getattr(hot, fn)(*args)


def test_frozen_pairs_replay_identically():
    pairs = load_pairs()
    assert len(pairs) == 19, f"freeze shrank or grew: {len(pairs)}"
    for i, case in enumerate(pairs):
        got = replay(case["fn"], case["args"])
        assert got == case["expected"], f"case {i} ({case['fn']}) drifted"

"""Record frozen input->output pairs for hot_rows pure functions (KR1/KR2).

Usage: python -m tools.record_freeze
Writes test inputs and frozen pairs under fixtures/hot-crawler/.
Re-run to refresh the freeze after an intentional behavior change (then review the diff).
"""
import json
from pathlib import Path

import hot.rows as hot
from nmd_runtime.crawler_jobs import Job, load_jobs

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hot-crawler"

JOBS = [{"id": "wire", "argv": ["eastmoney", "kuaixun"], "board": "cn-wire",
         "fields": {"title": "title", "text": "summary"}, "key": "title", "date": "source"}]

CASES = [
    ("load_jobs_file", ["eval_freeze_jobs.json"]),
    ("load_jobs_missing", ["F:/nonexistent-nope.json"]),
    ("extract_records", [{"ok": True, "data": [{"title": "a"}, {"title": "b"}]}]),
    ("extract_records", [{"ok": True, "data": {"not": "a list"}}]),
    ("extract_records", [[{"title": "a"}]]),
    ("extract_records", [{"nope": []}]),
    ("pick", [{"a": {"b": "value"}, "c": "plain"}, "a.b"]),
    ("pick", [{"a": {"b": "value"}, "c": "plain"}, "c"]),
    ("pick", [{"a": {"b": "value"}}, "a.missing"]),
    ("pick", [{"a": 1}, None]),
    ("pick", [{"a": {"b": {"c": "deep"}}}, "a.b.c"]),
    ("normalize_date", ["2026-11-29 19:50:30"]),
    ("normalize_date", ["2026-11-29"]),
    ("normalize_date", ["2026/11/29 08:00:00"]),
    ("normalize_date", ["not a date"]),
    ("normalize_date", [""]),
    ("build_rows", [[{"title": "X", "summary": "Y", "time": "2026-11-29 19:50:30"}],
                    {"id": "wire", "argv": ["eastmoney", "kuaixun"], "board": "cn-wire",
                     "fields": {"title": "title", "text": "summary", "date": "time"},
                     "key": "title", "date": "source"}]),
    ("build_rows", [[], {"id": "w", "argv": [], "board": "b", "fields": {},
                         "key": "k", "date": "d"}]),
    ("build_rows", [[{"title": "t1"}, {"title": "t2"}],
                    {"id": "w", "argv": [], "board": "b", "fields": {"title": "title"},
                     "key": "title", "date": "d"}]),
]


def run(fn, args):
    if fn in ("load_jobs_file", "load_jobs_missing"):
        jobs = load_jobs(FIXTURES / args[0])
        return [{"argv": j.argv, "board": j.board, "fields": j.fields,
                 "key": j.key, "date": j.date} for j in jobs]
    if fn == "build_rows":
        recs, spec = args
        job = Job(id=spec["id"], argv=spec["argv"], board=spec["board"],
                      fields=spec["fields"], key=spec["key"], date=spec["date"])
        rows = hot.build_rows(recs, job)
        rows2 = hot.build_rows(recs, job)
        assert all(a.get("code") == b.get("code") for a, b in zip(rows, rows2)), \
            "code not stable across runs"
        return rows
    return getattr(hot, fn)(*args)


def main():
    with open(FIXTURES / "eval_freeze_jobs.json", "w", encoding="utf-8") as f:
        json.dump({"jobs": JOBS}, f, ensure_ascii=False)
    out = [{"fn": fn, "args": args, "expected": run(fn, args)} for fn, args in CASES]
    with open(FIXTURES / "eval_freeze_hotcrawler.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"froze {len(out)} cases")


if __name__ == "__main__":
    main()

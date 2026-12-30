"""Single-source-of-truth sync and drift check between hot-crawler and tgb-scraper crawlers.json.

Public jobs live in `2233admin/hot-crawler/crawlers.json`.
Private session jobs (douyin / xiaohongshu) live in `config/hot_private_jobs.json`.
`crawlers.json` in `tgb-scraper` is the deterministic merged manifest of both layers.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PRIVATE = ROOT / "config" / "hot_private_jobs.json"
DEFAULT_OUTPUT = ROOT / "crawlers.json"
DEFAULT_PUBLIC_CANDIDATES = (
    ROOT.parent / "hot-crawler" / "crawlers.json",
    ROOT.parent / "hot-crawler" / "src" / "hot_crawler" / "crawlers.json",
)


def resolve_public_path(explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit
    env_path = os.environ.get("HOT_CRAWLER_CONFIG")
    if env_path:
        return Path(env_path)
    for candidate in DEFAULT_PUBLIC_CANDIDATES:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "hot-crawler crawlers.json not found; pass --hot-crawler PATH or set HOT_CRAWLER_CONFIG"
    )


def _load_job_list(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    jobs = data.get("jobs")
    if not isinstance(jobs, list):
        raise ValueError(f"{path}: expected top-level 'jobs' list")
    return jobs


def merge_job_layers(public_path: Path, private_path: Path) -> dict:
    pub_jobs = _load_job_list(public_path)
    priv_jobs = _load_job_list(private_path)
    seen_ids: set[str] = set()
    seen_boards: set[str] = set()
    merged: list[dict] = []
    # Preserve private-first or public-first? Keep private + public deterministically sorted by
    # existing layer order: private layer first would reorder existing crawlers.json, whereas
    # hot-crawler public jobs + private layer is clean and canonical. Let's preserve private layer
    # followed by public OR public followed by private — both have zero duplicate IDs/boards.
    for layer_name, jobs in (("private", priv_jobs), ("public", pub_jobs)):
        for job in jobs:
            jid = job["id"]
            board = job["board"]
            if jid in seen_ids:
                raise ValueError(f"duplicate job id across layers ({layer_name}): {jid}")
            if board in seen_boards:
                raise ValueError(f"duplicate board across layers ({layer_name}): {board}")
            seen_ids.add(jid)
            seen_boards.add(board)
            merged.append(job)
    return {"jobs": merged}


def diff_manifests(expected: dict, actual: dict) -> list[str]:
    exp_map = {j["id"]: j for j in expected["jobs"]}
    act_map = {j["id"]: j for j in actual["jobs"]}
    issues: list[str] = []
    for missing in sorted(set(exp_map) - set(act_map)):
        issues.append(f"missing job in crawlers.json: {missing}")
    for extra in sorted(set(act_map) - set(exp_map)):
        issues.append(f"unexpected job in crawlers.json: {extra}")
    for jid in sorted(set(exp_map) & set(act_map)):
        if exp_map[jid] != act_map[jid]:
            for k in sorted(set(exp_map[jid]) | set(act_map[jid])):
                if exp_map[jid].get(k) != act_map[jid].get(k):
                    issues.append(
                        f"job {jid} field {k!r} drifted: expected={exp_map[jid].get(k)!r} actual={act_map[jid].get(k)!r}"
                    )
    return issues


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--hot-crawler", type=Path, default=None, help="path to hot-crawler/crawlers.json")
    ap.add_argument("--private", type=Path, default=DEFAULT_PRIVATE, help="path to private jobs JSON")
    ap.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="merged crawlers.json output path")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="verify crawlers.json matches public + private layers")
    mode.add_argument("--sync", action="store_true", help="write merged crawlers.json from public + private layers")
    args = ap.parse_args(argv)

    pub_path = resolve_public_path(args.hot_crawler)
    expected = merge_job_layers(pub_path, args.private)

    if args.sync:
        tmp = args.output.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(expected, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp.replace(args.output)
        finally:
            tmp.unlink(missing_ok=True)
        print(f"Synced {args.output} ({len(expected['jobs'])} jobs)")
        return 0

    if not args.output.is_file():
        print(f"ERROR: {args.output} does not exist", file=sys.stderr)
        return 1
    actual = json.loads(args.output.read_text(encoding="utf-8"))
    issues = diff_manifests(expected, actual)
    if issues:
        for line in issues:
            print(f"DRIFT: {line}", file=sys.stderr)
        return 1
    print(f"OK: {args.output} matches {pub_path} + {args.private} ({len(expected['jobs'])} jobs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

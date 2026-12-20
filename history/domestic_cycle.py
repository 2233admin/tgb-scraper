"""Run one bounded discovery, acquisition and release cycle for reviewed domestic text."""

from datetime import date
import json
import re
import sqlite3
import sys

import httpx

import history.domestic_job as oe_job
import history.openeuler as oe
import history.qiuwen as qw
import history.qiuwen_job as qw_job
from history.job import ROOT, run
from history.qiuwen_index import discover
from history.sources import client_for_job, registry
from history.local_search_archives import _history, _qiuwen_editions
from newsroom.decision import _json_line, _publish, _sha
from training.coverage import coverage
import history.blog_queue
from history.candidate_queue import resolve_batch
from history.openeuler_dates import date_candidate
from training.release import build


def issue_tasks(index, approvals, stored, covered, first_month, last_month):
    pending, listed = {}, {}
    for label, issue in index["editions"].items():
        month = issue["edition_month"]
        if month and not first_month <= month <= last_month:
            continue
        for item in issue["candidates"]:
            key = item["approved_key"]
            if key is None:
                pending.setdefault(month or label, []).append(item["id"])
            elif not month or key not in approvals.get(month, set()) or key in listed:
                raise ValueError("edition catalog identity conflict")
            else:
                listed[key] = month
    expected = {
        k for m, ks in approvals.items() if first_month <= m <= last_month for k in ks
    }
    if expected != set(listed):
        raise ValueError("edition catalog and publisher index disagree")
    work = {}
    for key in sorted(expected - stored):
        work.setdefault(listed[key], []).append(key)
    return dict(
        work=sorted(work.items(), key=lambda pair: (pair[0] in covered, pair[0])),
        pending_review=pending,
    )


def save(directory, name, obj):
    raw = _json_line(obj)
    path = directory / f"{name}-{_sha(raw)}.json"
    _publish(path, raw)
    return path.name


def review_queue(directory, headers, index_sha, *, blog=False):
    """Prior decisions route review only. None can authorize a fetch or enter a release."""
    missing = headers["by_missing_month"]
    sparse = headers.get("by_sparse_train_month", {})
    deeper = headers.get("by_deeper_train_month", {})
    candidates = missing | sparse | deeper
    if len(candidates) != len(missing) + len(sparse) + len(deeper):
        raise ValueError("overlapping month tiers")
    known = {}
    receipts = []
    prefix = 'blog-' if blog else ''
    for path in sorted(directory.glob(f'{prefix}review-dispositions-*.json')):
        raw = path.read_bytes()
        result = json.loads(raw)
        if result.get("format") != "domestic-review-dispositions/1":
            raise ValueError("unknown review receipt format")
        if (result.get("source_commit"), result.get("index_sha256")) != (
            headers["source_commit"],
            index_sha,
        ):
            continue
        packet = result["packet"]
        if not re.fullmatch(prefix + r"date-candidates-[0-9a-f]{64}\.json", packet):
            raise ValueError("invalid reviewed packet name")
        original = (directory / packet).read_bytes()
        if packet != f"{prefix}date-candidates-{_sha(original)}.json":
            raise ValueError("reviewed packet digest mismatch")
        original = json.loads(original)
        if (original["index"], original["source_commit"]) != (
            index_sha,
            headers["source_commit"],
        ):
            raise ValueError("reviewed packet scope mismatch")
        if blog and original.get('source_tree') != headers['source_tree']:
            raise ValueError('reviewed blog tree mismatch')
        for row in result["rows"]:
            month, key, status = row["month"], row["id"], row["status"]
            members = (
                original["by_missing_month"].get(month, ())
                or original.get("by_sparse_train_month", {}).get(month, ())
                or original.get("by_deeper_train_month", {}).get(month, ())
            )
            if key not in members or status not in (
                "held",
                "excluded",
                "metadata-insufficient",
            ):
                raise ValueError("unsupported review decision")
            if (
                key in candidates.get(month, ())
                and known.setdefault(key, status) != status
            ):
                raise ValueError("conflicting review decisions")
        receipts.append({"file": path.name, "sha256": _sha(raw)})

    def pending(tier):
        return {
            m: left
            for m, ids in sorted(tier.items())
            if (left := [i for i in ids if i not in known])
        }

    gaps, thin = pending(missing), pending(sparse)
    more = pending(deeper)
    more = {
        m: more[m] for m in sorted(more, key=lambda m: (headers["train_depth"][m], m))
    }
    return dict(
        prior_decisions=known,
        receipts=receipts,
        next_by_month=gaps,
        next_sparse_train_month=thin,
        next_deeper_train_month=more,
        next_batch=[
            dict(month=m, id=i, tier=t)
            for t, pool in [
                ("missing", gaps),
                ("sparse_train", thin),
                ("train_depth", more),
            ]
            for m, ids in pool.items()
            for i in ids
        ][:16],
    )


def cycle():
    cfg = json.loads(oe_job.PLAN.read_bytes())
    dates = tuple(
        date.fromisoformat(cfg[k]) for k in ("since", "backward_from", "through")
    )
    lo, _, hi = dates
    if not lo <= dates[1] <= hi <= date.today():
        raise ValueError("invalid acquisition plan")
    data = ROOT / "data"
    directory = data / "ops" / "domestic-cycle"
    receipt = {"errors": {}, "plan": cfg}
    seen = set()
    errors = (httpx.HTTPError, PermissionError, ValueError, RuntimeError, sqlite3.Error)
    with client_for_job() as client:
        try:
            index = oe.catalog(client)
            receipt["openeuler_queue"] = save(directory, "openeuler-review", index)
            lanes = registry()
            run(
                data / oe_job.REL,
                dates,
                {"openeuler-domestic": lanes["openeuler-domestic"]},
                client,
            )
            for source, _, obs in _history(data / oe_job.REL, oe_job.REL):
                if source != "job:openeuler-domestic" or not oe.reviewed_row(
                    obs["raw"]
                ):
                    raise ValueError("invalid openEuler receipt")
                seen.add(obs["raw"]["date"][:7])
        except errors as exc:
            receipt["errors"]["openeuler"] = type(exc).__name__
        try:
            qw.fetch.reviewed_dates = qw.DATES
            run(data / qw_job.REL, dates, {qw_job.LANE: qw.fetch}, client)
            idx = discover(client)
            saved = {
                obs["raw"]["key"]: obs["raw"]["edition_month"]
                for _, _, obs in _qiuwen_editions(data / qw_job.REL, qw_job.REL)
            }
            plan = issue_tasks(
                idx,
                {m: qw.edition_keys(m) for m in qw.EDITION_MONTHS},
                set(saved),
                seen | set(saved.values()),
                str(lo)[:7],
                str(hi)[:7],
            )
            receipt["issue_queue"] = save(
                directory, "issue-discovery", dict(index=idx, plan=plan)
            )
            receipt["scheduled_issues"] = [m for m, _ in plan["work"]]
            for month, _ in plan["work"]:
                try:
                    list(qw_job.edition_records(data, client, months=[month]))
                except errors as exc:
                    receipt["errors"][month] = type(exc).__name__
        except errors as exc:
            receipt["errors"]["qiuwen"] = type(exc).__name__
    if not receipt["errors"]:
        try:
            key = build(
                lo,
                hi,
                date.fromisoformat("2025-01-01"),
                data=data,
                refresh_reviewed=True,
            )
            counts = coverage(key, data)
            receipt.update(release=key, missing_full_months=counts["no_full_text"])
            _publish(
                data / "ops" / "training-releases" / key / "mainland-coverage.json",
                _json_line(counts),
            )
        except errors as exc:
            receipt["errors"]["release"] = (
                f"{type(exc).__name__}: {exc}"
                if isinstance(exc, ValueError)
                else type(exc).__name__
            )
    receipt["state"] = (
        "blocked_source_or_incomplete_receipts"
        if receipt["errors"]
        else "reviewed_work_exhausted"
    )
    if not receipt["errors"]:
        try:
            with client_for_job() as client:
                headers = resolve_batch(
                    directory / "date-headers.sqlite3",
                    client,
                    oe.candidate_urls(client, index),
                    set(counts["no_full_text"]),
                    oe.COMMIT,
                    fetch=date_candidate,
                    train_depth={
                        m: sum(
                            forms.get("full_text", 0)
                            for forms in parts.get("train", {}).values()
                        )
                        for m, parts in counts["months"].items()
                    },
                )
            receipt["date_queue"] = save(
                directory,
                "date-candidates",
                dict(headers, index=index["index_sha256"], release=key),
            )
            receipt["remaining_headers"] = headers["remaining"]
            receipt["review_queue"] = save(
                directory,
                "review-queue",
                dict(
                    date_queue=receipt["date_queue"],
                    **review_queue(directory, headers, index["index_sha256"]),
                ),
            )
        except (*errors, OSError, KeyError, TypeError) as exc:
            receipt["errors"]["candidate_dates"] = type(exc).__name__
            receipt["state"] = "release_verified_metadata_deferred"
    if not receipt['errors'] and not headers['remaining']:
        try:
            budget = 16 - len(headers['attempted'])
            if budget:
                with client_for_job() as client:
                    blogs = history.blog_queue.scan(client, directory, set(counts['no_full_text']), budget)
                receipt['blog_date_queue'] = save(directory, 'blog-date-candidates', dict(blogs, release=key))
                receipt['blog_review_queue'] = save(directory, 'blog-review-queue', dict(
                    date_queue=receipt['blog_date_queue'], **review_queue(directory, blogs, blogs['index'], blog=True)))
                receipt['remaining_headers'] += blogs['remaining']
            else:
                receipt['blog_scan_deferred'] = True
        except (*errors, OSError, KeyError, TypeError) as exc:
            receipt['errors']['blog_dates'] = type(exc).__name__
            receipt['state'] = 'release_verified_metadata_deferred'
    path = save(directory, "cycle", receipt)
    return dict(receipt=path, **receipt)


if __name__ == "__main__":
    result = cycle()
    print(json.dumps(result, ensure_ascii=False))
    if result["errors"]:
        raise SystemExit(1)
    if sys.argv[1:] == ['--worker'] and (result.get('remaining_headers') or result.get('blog_scan_deferred')):
        raise SystemExit(3)

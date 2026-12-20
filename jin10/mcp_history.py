"""Resume one official Jin10 list_flash cursor chain. Only archived receipts advance the tip."""

import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3

import jin10.mcp as gateway
from nmd_runtime.acquisition_cache import capture
from jin10.mcp_poll import flash_row

TOOL = "list_flash"
DIR = Path("ops/jin10-mcp")
STATE = DIR / "flash-history.sqlite3"
TARGET = datetime.fromisoformat("2018-01-01T00:00:00+08:00")


def _page(db, rid, key, tag, sha=None):
    r = db.execute(
        "SELECT observed_at,payload,sha256 FROM receipts WHERE id=? AND tool=? AND args=? AND credential_tag=?",
        (rid, TOOL, key, tag),
    ).fetchone()
    if not r or gateway._digest(r[1]) != r[2] or sha is not None and sha != r[2]:
        raise ValueError("history receipt identity or digest changed")
    if datetime.fromisoformat(r[0]).utcoffset() is None:
        raise ValueError("missing receipt observation timezone")
    body = json.loads(r[1])
    gateway._output(TOOL, json.loads(key), body)
    page = body["data"]
    times = [datetime.fromisoformat(x["time"]) for x in page["items"]]
    if any(t.utcoffset() is None for t in times):
        raise ValueError("missing flash timezone")
    if page["has_more"] and (not page["next_cursor"].strip() or not times):
        raise ValueError("missing continuation cursor or items")
    return page, times, r[0], r[2]


def _next(db, data, rid, parent, bound, tag, used):
    args = {"cursor": parent["next_cursor"]}
    key = gateway._pack(args)
    if used(key):
        raise ValueError("request cursor cycle")
    select = "SELECT id FROM receipts WHERE tool=? AND credential_tag=? AND args=? AND id>? ORDER BY id LIMIT 1"
    params = (TOOL, tag, key, rid)
    saved = db.execute(select, params).fetchone()
    remote = 0
    if not saved:
        report = gateway.query(
            TOOL, args, db_path=data / DIR / "state.sqlite3", history_account=tag
        )
        remote = int(report["origin"] == "remote")
        saved = db.execute(select, params).fetchone()
        if not saved:
            raise ValueError("no matching cursor receipt after parent")
    (next_id,) = saved
    child, times, at, sha = _page(db, next_id, key, tag)
    if child["has_more"] and (
        child["next_cursor"] == args["cursor"]
        or used(gateway._pack({"cursor": child["next_cursor"]}))
    ):
        raise ValueError("response cursor cycle")
    parent_urls = {i["url"] for i in parent["items"]}
    if any(
        t > bound and item["url"] not in parent_urls
        for item, t in zip(child["items"], times)
    ) or (
        times
        and min(times) >= bound
        and not any(
            t == bound and item["url"] not in parent_urls
            for item, t in zip(child["items"], times)
        )
    ):
        raise ValueError("history page did not move backwards")
    rows = [flash_row(i, at, next_id) for i in child["items"]]
    batch = f"jin10_mcp:history:{next_id}"
    capture(
        data / "acquisition-cache.sqlite3",
        "news:jin10-flash",
        rows,
        stage="history_rows",
        scope=batch,
        batch_id=batch,
        captured_at=at,
    )
    return next_id, child, min([bound, *times]), key, sha, remote


def run(data, pages=8):
    if not 1 <= pages <= 1500:
        raise ValueError("page budget must be 1..1500")
    data = Path(data)
    path = data / DIR / "state.sqlite3"
    if not path.is_file():
        raise ValueError("capture an official flash head first")
    tag = gateway._digest(gateway._credential())
    remote = count = items = 0
    # Keep the chain lock separate from both durable stores; live polls need neither this lock nor this table.
    with (
        closing(sqlite3.connect(str(data / STATE) + ".lock", timeout=0)) as lock,
        closing(sqlite3.connect(data / STATE)) as chain,
        closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db,
    ):
        lock.execute("BEGIN IMMEDIATE")
        chain.execute(
            "CREATE TABLE IF NOT EXISTS chain(seq INTEGER PRIMARY KEY,rid INTEGER UNIQUE NOT NULL,args TEXT UNIQUE NOT NULL,sha TEXT NOT NULL,oldest TEXT NOT NULL,tag TEXT NOT NULL)"
        )
        tip = chain.execute(
            "SELECT rid,args,sha,oldest,tag FROM chain ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        if tip:
            rid, key, sha, bound, stored_tag = tip
            if tag != stored_tag:
                raise PermissionError("history account changed")
            parent, _, _, _ = _page(db, rid, key, tag, sha)
            bound = datetime.fromisoformat(bound)
        else:
            first = db.execute(
                "SELECT id FROM receipts WHERE tool=? AND args='{}' AND credential_tag=? ORDER BY id LIMIT 1",
                (TOOL, tag),
            ).fetchone()
            if not first:
                raise ValueError("no official head for this account")
            (rid,) = first
            parent, times, _, sha = _page(db, rid, "{}", tag)
            if not times:
                raise ValueError("empty seed page")
            bound = min(times)
            with chain:
                chain.execute(
                    "INSERT INTO chain(rid,args,sha,oldest,tag) VALUES(?,'{}',?,?,?)",
                    (rid, sha, bound.isoformat(), tag),
                )
        while parent["has_more"] and bound >= TARGET and count < pages:
            try:
                next_id, child, bound, key, sha, sent = _next(
                    db,
                    data,
                    rid,
                    parent,
                    bound,
                    tag,
                    lambda k: chain.execute(
                        "SELECT 1 FROM chain WHERE args=?", (k,)
                    ).fetchone(),
                )
            except (gateway.LocalLimit, gateway.DailyLimit):
                return dict(
                    reason="quota_pause",
                    pages=count,
                    remote=remote,
                    observations=items,
                    tip=rid,
                    oldest=bound.isoformat(),
                )
            remote += sent
            with chain:
                chain.execute(
                    "INSERT INTO chain(rid,args,sha,oldest,tag) VALUES(?,?,?,?,?)",
                    (next_id, key, sha, bound.isoformat(), tag),
                )
            rid, parent = next_id, child
            count += 1
            items += len(child["items"])
        reason = (
            "end_of_chain"
            if not parent["has_more"]
            else "target_reached"
            if bound < TARGET
            else "batch_limit"
        )
        return dict(
            reason=reason,
            pages=count,
            remote=remote,
            observations=items,
            tip=rid,
            oldest=bound.isoformat(),
        )


def _pairs(page):
    ids = [(i["url"], i["time"]) for i in page["items"]]
    return {(a, b) for a, b in zip(ids, ids[1:]) if a[0] != b[0]}


def bridge(data, pages=8):
    """Bridge neighboring official heads. Two consecutive shared identities are evidence of overlap only."""
    if not 1 <= pages <= 1500:
        raise ValueError("invalid bridge budget")
    data = Path(data)
    path = data / DIR / "state.sqlite3"
    tag = gateway._digest(gateway._credential())
    count = remote = 0
    outcomes = {}
    with (
        closing(sqlite3.connect(str(data / STATE) + ".lock", timeout=0)) as lock,
        closing(sqlite3.connect(data / STATE)) as state,
        closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db,
    ):
        lock.execute("BEGIN IMMEDIATE")
        state.execute(
            """CREATE TABLE IF NOT EXISTS bridges(head INTEGER PRIMARY KEY, prior INTEGER NOT NULL, tip INTEGER NOT NULL, args TEXT NOT NULL, digest TEXT NOT NULL, trail TEXT NOT NULL, outcome TEXT NOT NULL)"""
        )
        heads = [
            r[0]
            for r in db.execute(
                "SELECT id FROM receipts WHERE tool=? AND args='{}' AND credential_tag=? ORDER BY id",
                (TOOL, tag),
            )
        ]
        for prior, head in zip(heads, heads[1:]):
            saved = state.execute(
                "SELECT prior,tip,args,digest,trail,outcome FROM bridges WHERE head=?",
                (head,),
            ).fetchone()
            if saved and saved[0] != prior:
                raise ValueError("changed head sequence")
            if saved and saved[-1] != "pending":
                continue
            base, base_times, _, _ = _page(db, prior, "{}", tag)
            pairs = _pairs(base)
            rid, key, digest, trail = (
                (saved[1], saved[2], saved[3], json.loads(saved[4]))
                if saved
                else (head, "{}", None, [])
            )
            parent, times, _, digest = _page(db, rid, key, tag, digest)
            while True:
                outcome = (
                    "overlap"
                    if _pairs(parent) & pairs
                    else "no_overlap"
                    if not base_times
                    or not times
                    or not parent["has_more"]
                    or min(times) < min(base_times)
                    else "pending"
                )
                with state:
                    state.execute(
                        "INSERT OR REPLACE INTO bridges VALUES(?,?,?,?,?,?,?)",
                        (head, prior, rid, key, digest, json.dumps(trail), outcome),
                    )
                if outcome != "pending":
                    outcomes[str(head)] = outcome
                    break
                if count >= pages:
                    return dict(
                        reason="batch_limit",
                        pages=count,
                        remote=remote,
                        outcomes=outcomes,
                    )
                try:
                    rid, parent, bound, key, digest, sent = _next(
                        db, data, rid, parent, min(times), tag, trail.__contains__
                    )
                except (gateway.LocalLimit, gateway.DailyLimit):
                    return dict(
                        reason="quota_pause",
                        pages=count,
                        remote=remote,
                        outcomes=outcomes,
                    )
                times = [datetime.fromisoformat(x["time"]) for x in parent["items"]]
                trail.append(key)
                remote += sent
                count += 1
        return dict(
            reason="heads_checked", pages=count, remote=remote, outcomes=outcomes
        )


def maintain(data, pages=8):
    history = run(data, pages)
    if (
        history["reason"] in ("end_of_chain", "target_reached")
        and history["pages"] < pages
    ):
        history["bridges"] = bridge(data, pages - history["pages"])
    return history


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--pages", type=int, default=8)
    p.add_argument("--gaps", action="store_true")
    args = p.parse_args()
    print(json.dumps((bridge if args.gaps else run)(gateway.ROOT / "data", args.pages)))

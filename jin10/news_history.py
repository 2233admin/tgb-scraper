"""Continue an official list_news receipt chain and fetch only missing get_news IDs."""

import argparse
from collections import Counter
from contextlib import closing, nullcontext
from datetime import datetime
import json
from pathlib import Path
import sqlite3

import jin10.mcp as gateway
from history.local_search_archives import jin10_news_body_class


FIELDS = "id,observed_at,payload,sha256"


def _data(row, tool, args):
    _, at, payload, digest = row
    if gateway._digest(payload) != digest:
        raise ValueError("news receipt digest mismatch")
    if datetime.fromisoformat(at).utcoffset() is None:
        raise ValueError("unqualified news receipt time")
    value = json.loads(payload)
    gateway._output(tool, args, value)
    return value["data"]


def _saved(db, tag, tool, args, after=0):
    return db.execute(
        f"SELECT {FIELDS} FROM receipts WHERE tool=? AND args=? AND credential_tag=? AND id>? ORDER BY id LIMIT 1",
        (tool, gateway._pack(args), tag, after),
    ).fetchone()


def run(path, seed, *, pages=1, details=20, offline=False):
    """Budgets count new calls, never historical replays. Reconstruct work from immutable receipts."""
    path = Path(path)
    if not 0 <= pages <= 1500 or not 0 <= details <= 1500 or seed < 1:
        raise ValueError("invalid receipt or request budget")
    ro = path.resolve().as_uri() + "?mode=ro"
    lock = (
        nullcontext()
        if offline
        else closing(sqlite3.connect(str(path) + ".news-lock", timeout=0))
    )
    with closing(sqlite3.connect(ro, uri=True)) as db, lock as guard:
        if guard is not None:
            guard.execute("BEGIN IMMEDIATE")
        seed_row = db.execute(
            f"SELECT {FIELDS}, credential_tag FROM receipts WHERE id=? AND tool='list_news' AND args='{{}}'",
            (seed,),
        ).fetchone()
        if not seed_row:
            raise ValueError("expected saved list_news homepage receipt")
        tag = seed_row[-1]
        if not offline and tag != gateway._digest(gateway._credential()):
            raise PermissionError("history account changed")
        budget = {"list_news": pages, "get_news": details}
        sent = Counter()

        def receipt(tool, args, after=0):
            saved = _saved(db, tag, tool, args, after)
            if saved or offline or sent[tool] >= budget[tool]:
                return saved
            try:
                result = gateway.query(tool, args, db_path=path, history_account=tag)
            except gateway.DailyLimit:
                sent[tool] += 1  # Explicit upstream refusal is a reserved request.
                raise
            sent[tool] += int(result["origin"] == "remote")
            saved = _saved(db, tag, tool, args, after)
            if not saved:
                raise ValueError("no matching news receipt after parent")
            return saved

        if offline:
            db.execute("BEGIN")
        row, args = seed_row[:-1], {}
        bound = None
        urls, completed, cursors = {}, {}, set()
        page_ids = []
        while True:
            page = _data(row, "list_news", args)
            cursor = page["next_cursor"]
            items = page["items"]
            if (
                page["has_more"]
                and (not cursor.strip() or not items or cursor in cursors)
            ) or (not page["has_more"] and cursor):
                raise ValueError("invalid or repeated list_news cursor")
            page_ids.append(row[0])
            new_times = []
            for item in items:
                ident, url = item["id"], item["url"]
                if (
                    not ident.isascii()
                    or not ident.isdigit()
                    or url != f"https://xnews.jin10.com/details/{ident}"
                ):
                    raise ValueError("unverified news list identity")
                stamp = datetime.fromisoformat(item["time"])
                if stamp.utcoffset() is None or (
                    ident not in urls and bound and stamp > bound
                ):
                    raise ValueError("unqualified time or wrong cursor direction")
                if ident not in urls:
                    new_times.append(stamp)
                if urls.setdefault(ident, url) != url:
                    raise ValueError("changed article identity")
            if items and not new_times and page["has_more"]:
                raise ValueError("news page made no progress")
            if new_times:
                oldest = min(new_times)
                bound = min(bound, oldest) if bound else oldest
            reason = None
            for item in items:
                ident = item["id"]
                if ident in completed:
                    continue
                lookup = {"id": ident}
                try:
                    detail = receipt("get_news", lookup)
                except (gateway.LocalLimit, gateway.DailyLimit):
                    reason = "detail_quota"
                    break
                if detail is None:
                    reason = "offline_missing_detail" if offline else "detail_budget"
                    continue
                value = _data(detail, "get_news", lookup)
                if value["url"] != urls[ident]:
                    raise ValueError("news detail URL mismatch")
                completed[ident] = jin10_news_body_class(value)
            if reason:
                break
            if not page["has_more"]:
                reason = "end_of_chain"
                break
            args = {"cursor": cursor}
            cursors.add(cursor)
            try:
                child = receipt("list_news", args, after=row[0])
            except (gateway.LocalLimit, gateway.DailyLimit):
                reason = "page_quota"
                break
            if not child:
                reason = "offline_missing_page" if offline else "page_budget"
                break
            row = child
    return dict(
        seed=seed,
        tip=page_ids[-1],
        pages=len(page_ids),
        ids=len(urls),
        details=len(completed),
        missing=len(urls) - len(completed),
        forms=dict(Counter(completed.values())),
        oldest=bound.isoformat() if bound else None,
        has_more=page["has_more"],
        remote={k: sent[k] for k in budget},
        reason=reason,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--pages", type=int, default=1)
    parser.add_argument("--details", type=int, default=20)
    parser.add_argument("--offline", action="store_true")
    a = parser.parse_args()
    print(
        json.dumps(
            run(
                gateway.DB, a.seed, pages=a.pages, details=a.details, offline=a.offline
            ),
            ensure_ascii=False,
        )
    )

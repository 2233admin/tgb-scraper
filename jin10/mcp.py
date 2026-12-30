"""The project's single-account Jin10 gateway. Only validated, receipted MCP snapshots are cache hits."""

import argparse
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from jsonschema import Draft202012Validator

from jin10.wire import DailyLimit, invoke as _invoke
from operator_config.keys import resolve

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data/ops/jin10-mcp/state.sqlite3"
_CONTRACT_PATH = ROOT / "config" / "jin10_contract.json"
if not _CONTRACT_PATH.exists():
    _CONTRACT_PATH = ROOT / "jin10_contract.json"
CONTRACT = json.loads(_CONTRACT_PATH.read_bytes())
CODES = "quote://codes"
PAGED = {"list_flash", "list_news", "search_news"}
TTL = {
    "get_quote": 30,
    "get_kline": 60,
    "list_flash": 300,
    "get_news": 86400,
    CODES: 86400,
}
BEIJING = timezone(timedelta(hours=8))


class LocalLimit(RuntimeError):
    pass


def _now():
    return datetime.now(timezone.utc)


def _day():
    return _now().astimezone(BEIJING).date().isoformat()


def _limit():
    n = int(os.environ.get("JIN10_MCP_DAILY_LIMIT", "1500"))
    if not 0 <= n <= 1500:
        raise ValueError("JIN10_MCP_DAILY_LIMIT must be 0..1500")
    return n


def _credential():
    value = resolve("jin10")
    if not value:
        raise PermissionError("missing Jin10 MCP credential")
    return value


def _pack(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def _input(name, args):
    if name == CODES and args == {}:
        return
    if name not in CONTRACT or not Draft202012Validator(
        CONTRACT[name]["inputSchema"]
    ).is_valid(args):
        raise ValueError("unknown tool or undeclared/missing/invalid argument")
    if any(
        isinstance(v, str) and (not v.strip() or len(v) > 8192) for v in args.values()
    ):
        raise ValueError("invalid empty or oversized argument")
    if name == "get_kline" and "count" in args and not 1 <= args["count"] <= 100:
        raise ValueError("get_kline count must be 1..100")


def _output(name, args, body):
    if (
        not isinstance(body, dict)
        or body.get("status") != 200
        or body.get("data") is None
    ):
        raise ValueError("missing successful structured data")
    if name != CODES and not Draft202012Validator(
        CONTRACT[name]["outputSchema"]
    ).is_valid(body):
        raise ValueError("structured result disagrees with discovered schema")
    data = body["data"]
    if (
        name == "get_news"
        and data["id"] != args["id"]
        or name in ("get_kline", "get_quote")
        and data.get("code") != args["code"]
    ):
        raise ValueError("structured result identity mismatch")


def _setup(db):
    db.executescript("""CREATE TABLE IF NOT EXISTS quota(
        day TEXT NOT NULL, tool TEXT NOT NULL, reserved INTEGER NOT NULL DEFAULT 0 CHECK(reserved BETWEEN 0 AND 1500),
        blocked INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day,tool));
        CREATE TABLE IF NOT EXISTS receipts(id INTEGER PRIMARY KEY,tool TEXT NOT NULL,args TEXT NOT NULL,
        observed_at TEXT NOT NULL,payload TEXT NOT NULL,sha256 TEXT NOT NULL,credential_tag TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS receipts_lookup ON receipts(tool,args,id);""")


def _budget(db, name, day, cap):
    row = db.execute(
        "SELECT reserved,blocked FROM quota WHERE day=? AND tool=?", (day, name)
    ).fetchone()
    if cap == 0 or row and (row[0] >= cap or row[1]):
        raise LocalLimit(f"{name}: Beijing {day} daily budget closed")


def _reserve(db, name, cap):
    day = _day()
    with db:
        db.execute("BEGIN IMMEDIATE")
        _budget(db, name, day, cap)
        db.execute(
            """INSERT INTO quota(day,tool,reserved) VALUES(?,?,1)
            ON CONFLICT(day,tool) DO UPDATE SET reserved=reserved+1""",
            (day, name),
        )
    return day


def _cached(db, name, key, offline, tag):
    r = db.execute(
        """SELECT id,observed_at,payload,sha256,credential_tag FROM receipts
        WHERE tool=? AND args=? ORDER BY id DESC LIMIT 1""",
        (name, key),
    ).fetchone()
    if not r or not offline and r[4] != tag:
        return None
    age = (_now() - datetime.fromisoformat(r[1])).total_seconds()
    stale = not 0 <= age < TTL.get(name, 900)
    if stale and not offline:
        return None
    if _digest(r[2]) != r[3]:
        raise ValueError("cached receipt digest mismatch")
    return dict(
        origin="cache",
        observed_at=r[1],
        receipt=r[0],
        sha256=r[3],
        stale=stale,
        structuredContent=json.loads(r[2]),
    )


def query(name, args, *, db_path=DB, offline=False, history_account=None):
    return _query(name, args, db_path=db_path, offline=offline, history_account=history_account)


def _query(name, args, *, db_path, offline=False, history_account=None, use_cache=True):
    _input(name, args)
    path = Path(db_path)
    key = _pack(args)
    if offline:
        if path.is_file():
            with closing(
                sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
            ) as db:
                hit = _cached(db, name, key, True, None)
                if hit:
                    return hit
        raise LookupError("no saved receipt for this query")
    cap = _limit()
    token = _credential()
    tag = _digest(
        token
    )  # Cache isolation only; rotating the credential never resets quota.
    if history_account is not None:
        expected = {
            "list_flash": {"cursor"},
            "list_news": {"cursor"},
            "get_news": {"id"},
        }
        if tag != history_account or expected.get(name) != set(args):
            raise PermissionError("invalid history account or request")
        cap = max(
            0, cap - 100
        )  # Keep the last 100 local reservations available to live polling.
    path.parent.mkdir(parents=True, exist_ok=True)
    # Separate coordinator lock so reservation survives worker death during the HTTP call.
    with (
        closing(sqlite3.connect(str(path) + ".lock", timeout=60)) as gate,
        closing(sqlite3.connect(path)) as db,
    ):
        gate.execute("BEGIN IMMEDIATE")
        _setup(db)
        if use_cache:
            hit = _cached(db, name, key, False, tag)
            if hit:
                return hit
        if name != CODES:
            _budget(db, name, _day(), cap)
        sent_day = None

        def reserve():
            nonlocal sent_day
            if sent_day is not None or name == CODES:
                raise RuntimeError("unexpected duplicate or resource reservation")
            sent_day = _reserve(db, name, cap)

        try:
            body = _invoke(token, name, args, reserve)
        except DailyLimit:
            if sent_day:
                with db:
                    db.execute(
                        "UPDATE quota SET blocked=1 WHERE day=? AND tool=?",
                        (sent_day, name),
                    )
            raise
        at = _now().isoformat(timespec="microseconds")
        if sent_day is None and name != CODES:
            raise RuntimeError("tool call without durable reservation")
        _output(name, args, body)
        payload = _pack(body)
        sha = _digest(payload)
        with db:
            rid = db.execute(
                "INSERT INTO receipts(tool,args,observed_at,payload,sha256,credential_tag) VALUES(?,?,?,?,?,?)",
                (name, key, at, payload, sha, tag),
            ).lastrowid
        return dict(
            origin="remote",
            observed_at=at,
            receipt=rid,
            sha256=sha,
            stale=False,
            structuredContent=body,
        )


def probe_connection() -> str:
    """Probe the first live flash page once, using the operator's normal quota."""
    try:
        result = _query("list_flash", {}, db_path=DB, use_cache=False)
        rows = result["structuredContent"]["data"]["items"]
        if rows and all(row[key].strip() for row in rows for key in ("content", "time", "url")):
            return f"金十连接成功，收到 {len(rows)} 条快讯。"
    except Exception:
        # Provider and credential errors may contain private details.
        pass
    raise ValueError("金十连接探测失败。")


def pages(name, args, *, db_path=DB, offline=False, max_pages=1):
    if not 1 <= max_pages <= 1500 or max_pages > 1 and name not in PAGED:
        raise ValueError("unsupported pagination or invalid page budget")
    seen = {args.get("cursor")}
    for _ in range(max_pages):
        result = query(name, args, db_path=db_path, offline=offline)
        yield result
        data = result["structuredContent"]["data"]
        if name not in PAGED or not data["has_more"]:
            return
        cursor = data["next_cursor"]
        if not cursor or cursor in seen:
            raise ValueError("missing or repeated continuation cursor")
        seen.add(cursor)
        args = {**args, "cursor": cursor}


def usage(path=DB):
    day = _day()
    tools = {}
    if Path(path).is_file():
        with closing(
            sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            for tool, n, blocked in db.execute(
                "SELECT tool,reserved,blocked FROM quota WHERE day=?", (day,)
            ):
                tools[tool] = dict(reserved=n, server_blocked=bool(blocked))
    return dict(beijing_day=day, local_daily_cap=_limit(), tools=tools)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("tool", choices=sorted([*CONTRACT, CODES, "usage"]))
    p.add_argument(
        "arguments", nargs="?", default="{}", help="JSON object (MCP arguments)"
    )
    p.add_argument(
        "--offline",
        action="store_true",
        help="read saved snapshot even if stale; never access credentials or network",
    )
    p.add_argument(
        "--max-pages", type=int, default=1, help="per-run page budget; default 1"
    )
    p.add_argument(
        "--summary",
        action="store_true",
        help="print counts and provenance, not the content",
    )
    a = p.parse_args()
    try:
        if a.tool == "usage":
            print(_pack(usage()))
            return
        for r in pages(
            a.tool, json.loads(a.arguments), offline=a.offline, max_pages=a.max_pages
        ):
            if a.summary:
                r = (
                    r.copy()
                )  # Keep the iterator's receipt intact for cursor processing.
                data = r.pop("structuredContent")["data"]
                if isinstance(data, list):
                    r["items"] = len(data)
                elif "items" in data:
                    r.update(items=len(data["items"]), has_more=data.get("has_more"))
            print(_pack(r), flush=True)
    except (ValueError, RuntimeError, LookupError, OSError, sqlite3.Error) as e:
        p.exit(1, f"{type(e).__name__}: {e}\n")


if __name__ == "__main__":
    main()

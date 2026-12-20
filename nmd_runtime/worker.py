"""Claim pages in SQLite, fetch outside the write lock and publish before acknowledgement.

An unfinished page is reclaimable after 15 minutes; a WAF stop releases it sooner.
Only the current claim can publish. An exit between file publication and SQLite
commit can cause duplicate rows on replay, but does not overwrite saved partitions.
Previously skipped pages are not reconstructed from the existing cursor.
"""

import argparse
import random
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx

from nmd_runtime.scrape import (
    UA_POOL,
    Limiter,
    LoginRequired,
    WafBlocked,
    cookie_event_hooks,
    dedup_rows,
    fetch_one,
    flush,
    list_codes,
    load_cookies,
    open_state,
)

ROOT = Path(__file__).parent.parent
LEASE_SECONDS = 15 * 60


@dataclass(frozen=True)
class Claim:
    page: int
    token: str


def claim(db: sqlite3.Connection, board: str) -> Claim | None:
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS cursor(board TEXT PRIMARY KEY, next_page INT)"
        )
        db.execute("""CREATE TABLE IF NOT EXISTS page_claims(
            board TEXT NOT NULL, page INTEGER NOT NULL, token TEXT NOT NULL,
            retry_after REAL NOT NULL, PRIMARY KEY (board, page)
        )""")
        (next_page,) = db.execute(
            "SELECT next_page FROM cursor WHERE board = ?", (board,)
        ).fetchone() or (None,)
        if next_page == 0:
            return None
        now = time.time()
        retry = db.execute(
            """SELECT page FROM page_claims
            WHERE board = ? AND retry_after <= ? ORDER BY page LIMIT 1""",
            (board, now),
        ).fetchone()
        if retry is None:
            (next_page,) = db.execute(
                """INSERT INTO cursor VALUES (?, 2)
                ON CONFLICT(board) DO UPDATE SET next_page = next_page + 1
                RETURNING next_page""",
                (board,),
            ).fetchone()
            page = next_page - 1
        else:
            page = retry[0]
        reserved = Claim(page, uuid4().hex)
        db.execute(
            """INSERT INTO page_claims VALUES (?, ?, ?, ?)
            ON CONFLICT(board, page) DO UPDATE SET
                token = excluded.token, retry_after = excluded.retry_after""",
            (board, page, reserved.token, now + LEASE_SECONDS),
        )
    return reserved


def give_back(db: sqlite3.Connection, board: str, reserved: Claim) -> None:
    with db:
        db.execute(
            """UPDATE page_claims SET retry_after = 0
            WHERE board = ? AND page = ? AND token = ?""",
            (board, reserved.page, reserved.token),
        )


def mark_board_complete(
    db: sqlite3.Connection, board: str, reserved: Claim
) -> bool:
    with db:
        db.execute("BEGIN IMMEDIATE")
        deleted = db.execute(
            "DELETE FROM page_claims WHERE board = ? AND page = ? AND token = ?",
            (board, reserved.page, reserved.token),
        )
        if deleted.rowcount != 1:
            raise RuntimeError(
                f"page {reserved.page} was reclaimed; board not marked complete"
            )
        if db.execute(
            "SELECT 1 FROM page_claims WHERE board = ? AND page < ? LIMIT 1",
            (board, reserved.page),
        ).fetchone():
            return False
        updated = db.execute(
            "UPDATE cursor SET next_page = 0 WHERE board = ?", (board,)
        )
        if updated.rowcount != 1:
            raise RuntimeError(f"missing cursor for completed board {board}")
    return True


def finish_page(
    db: sqlite3.Connection,
    board: str,
    reserved: Claim,
    rows: list,
    empty_codes: list[str],
    outdir: Path,
) -> tuple[int, int]:
    output = dedup_rows(rows)
    # Encode out of the write transaction and outside the reader-visible Parquet tree.
    with TemporaryDirectory(prefix=".tgb-page-", dir=outdir.parent.parent) as staging:
        paths = flush(output, Path(staging)) if output else []
        with db:
            db.execute("BEGIN IMMEDIATE")
            deleted = db.execute(
                "DELETE FROM page_claims WHERE board = ? AND page = ? AND token = ?",
                (board, reserved.page, reserved.token),
            )
            if deleted.rowcount != 1:
                raise RuntimeError(
                    f"page {reserved.page} was reclaimed; no output published"
                )
            # Only short renames are fenced by the transaction, not encoding or fetching.
            for path in paths:
                partition = outdir / path.parent.name
                partition.mkdir(parents=True, exist_ok=True)
                path.rename(partition / f"{path.stem}-{reserved.token}.parquet")
            db.executemany(
                "INSERT OR IGNORE INTO seen VALUES (?, ?, ?)",
                ((r["code"], r["floor"], board) for r in rows),
            )
            db.executemany(
                "INSERT OR IGNORE INTO dead VALUES (?, ?, ?)",
                ((code, "empty", time.time()) for code in empty_codes),
            )
    return len(output), len(paths)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--board", required=True)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--max-pages", type=int, default=10**9)
    ap.add_argument("--anon", action="store_true", help="不带登录态，只抓公开内容")
    a = ap.parse_args()

    cookies = {} if a.anon else load_cookies(ROOT / "cookies.json")
    limiter = Limiter(a.interval)
    outdir = ROOT / "data" / "parquet" / f"board={a.board}"
    db = open_state(ROOT / "data" / "state.db")
    try:
        for done_pages in range(1, a.max_pages + 1):
            reserved = claim(db, a.board)
            if reserved is None:
                print(f"[{a.board}] 已完成，跳过", flush=True)
                return 0
            seen = {c for (c,) in db.execute("SELECT DISTINCT code FROM seen")}
            dead = {c for (c,) in db.execute("SELECT code FROM dead")}
            rows, empty_codes = [], []
            try:
                with httpx.Client(
                    cookies={},
                    event_hooks=cookie_event_hooks(cookies) if not a.anon else {},
                    follow_redirects=True,
                    headers={
                        "User-Agent": random.choice(UA_POOL),
                        "Accept-Language": "zh-CN,zh;q=0.9",
                    },
                ) as client:
                    listed = list_codes(a.board, reserved.page, client, limiter, strict=True)
                    if listed is None:
                        if not mark_board_complete(db, a.board, reserved):
                            print(
                                f"[{a.board}] page {reserved.page} 已超过末页，较早页面尚未确认",
                                flush=True,
                            )
                            return 1
                        print(
                            f"[{a.board}] page {reserved.page} 已超过末页，标记完成",
                            flush=True,
                        )
                        return 0
                    if not listed:
                        give_back(db, a.board, reserved)
                        print(
                            f"[{a.board}] page {reserved.page} 未识别到帖子链接，未确认本页，停止",
                            flush=True,
                        )
                        return 1
                    codes = [code for code in listed if code not in seen and code not in dead]
                    with ThreadPoolExecutor(max_workers=a.workers) as ex:
                        for code, result in zip(
                            codes,
                            ex.map(
                                lambda c: fetch_one(c, a.board, client, limiter),
                                codes,
                            ),
                            strict=True,
                        ):
                            if result:
                                rows.extend(result)
                            else:
                                empty_codes.append(code)
            except WafBlocked:
                give_back(db, a.board, reserved)
                print(
                    f"[{a.board}] WAF 拦下，page {reserved.page} 未确认，停止", flush=True
                )
                return 1
            except LoginRequired as exc:
                give_back(db, a.board, reserved)
                print(
                    f"[{a.board}] page {reserved.page} {exc}，匿名可读的页到此为止，停止",
                    flush=True,
                )
                return 0
            except httpx.HTTPError as exc:
                give_back(db, a.board, reserved)
                print(
                    f"[{a.board}] page {reserved.page} 请求失败，未确认本页，停止：{exc}",
                    flush=True,
                )
                return 1
            saved, parts = finish_page(db, a.board, reserved, rows, empty_codes, outdir)
            if rows:
                print(
                    f"[{a.board}] page {reserved.page}: {saved} 行（去重前 {len(rows)}）"
                    f" -> {parts} 个日期分区",
                    flush=True,
                )
            if done_pages % 20 == 0:
                rest = random.uniform(20, 40)
                print(f"[{a.board}] 歇 {rest:.0f}s", flush=True)
                time.sleep(rest)
        print(f"[{a.board}] 完成 {max(a.max_pages, 0)} 页", flush=True)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())

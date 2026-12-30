"""Observation identity, versioned SQLite/Parquet storage, RSS cache, and dedup helpers."""

import hashlib
import json
import re
import threading
import time
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path

import httpx
import pyarrow as pa
import pyarrow.parquet as pq

from newsroom.news_constants import (
    EXACT_DEDUP_SOURCES,
    MICROSOFT,
    MKTNEWS,
    NEWS_SCHEMA,
    OBSERVATION_COLUMNS,
    ROOT,
    _VALID_MONTH,
)
from newsroom.temporal import TIME_FIELDS, record_observations
from nmd_runtime.scrape import dedup_rows

def code_of(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


def observation(item: dict) -> tuple:
    return tuple(item[column] for column in OBSERVATION_COLUMNS)


def version_code(item: dict) -> str:
    payload = json.dumps(observation(item), ensure_ascii=False, separators=(",", ":"))
    return "nv1:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def seen_code(db, code: str) -> bool:
    return (
        db.execute("SELECT 1 FROM seen WHERE code = ? LIMIT 1", (code,)).fetchone()
        is not None
    )


def frozen_version_code(signature: tuple) -> str:
    sid, kind, url, title, text, stamp = signature
    if sid == MKTNEWS:
        fields = (sid, url, title, text, stamp)
    else:
        fields = (sid, kind, url, title, text, stamp or None)
    return code_of(json.dumps(fields, ensure_ascii=False))


def seen_frozen_version(db, item: dict) -> bool:
    code = frozen_version_code(observation(item))
    return (
        db.execute(
            "SELECT 1 FROM seen WHERE code = ? AND floor = 1 AND board = ?",
            (code, item["board"]),
        ).fetchone()
        is not None
    )


def has_legacy_url(db, sid: str, code: str) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM seen WHERE code = ? AND floor = 1 AND board IN (?, 'bbs')",
            (code, sid),
        ).fetchone()
        is not None
    )


def legacy_history(outdir: Path, sid: str, codes: set, microsoft_urls: set) -> dict:
    """Scan old parts for exact evidence that a versioned row was already stored."""
    history: dict = {}
    columns = ["code", *OBSERVATION_COLUMNS]
    part_name = re.compile(
        rf"part-.*-{re.escape(sid)}(?:-[0-9a-f]{{32}})?\.parquet"
    )
    for path in outdir.glob(f"*/part-*-{sid}*.parquet"):
        if not part_name.fullmatch(path.name):
            continue
        try:
            table = pq.read_table(path, columns=columns, partitioning=None)
        except (pa.ArrowInvalid, OSError):
            continue
        for item in table.to_pylist():
            signature = observation(item)
            if not all(signature):
                continue
            _, kind, url, *_ = signature
            url_only = item["code"] in codes or item["code"] == code_of(signature[2])
            frozen_rss = (
                kind == "rss"
                and url in microsoft_urls
                and item["code"] == frozen_version_code(signature)
            )
            if not (url_only or frozen_rss):
                continue
            history.setdefault(signature[:3], set()).add((signature[3:], url_only))
    return history


def _obs_keys(db, sid: str) -> set:
    db.execute("CREATE TABLE IF NOT EXISTS versioned_obs(board TEXT, key TEXT)")
    obs = db.execute("SELECT key FROM versioned_obs WHERE board = ?", (sid,)).fetchall()
    return {r[0] for r in obs if not r[0].startswith("u:")}


def _history_index(outdir: Path, sid: str, codes: set, microsoft_urls: set) -> dict:
    history = {}
    for key, evidence in legacy_history(outdir, sid, codes, microsoft_urls).items():
        history[key] = list(evidence)
    return history


def _replayed_content(db, sid: str, item: dict) -> str | None:
    """同 url+title+text 已落盘过时返回旧 created_at，否则 None。"""
    row = db.execute(
        "SELECT created_at FROM versioned_urls WHERE board = ? AND url = ?"
        " AND COALESCE(title,'') = ? AND COALESCE(text,'') = ?"
        " ORDER BY created_at DESC LIMIT 1",
        (sid, item["url"], item.get("title") or "", item.get("text") or ""),
    ).fetchone()
    return row[0] if row else None


def _coarser_replay(new: str, old: str | None) -> bool:
    """普通行回放判定：同内容跨轮重放不落新行，除非时间更精或倒退。

    滤：同串重放、精度降级（新串更短）、同精度时间前进。
    落：空时间戳（missing 行）、更精（新串更长）、同精度时间倒退
    （晚到的早期观察，如 updated 02 先落、original 01 后到）。
    vcode 完全相同的重放由 exact 集合先行过滤。
    """
    if not old or not old.strip():
        return False
    if not new or not new.strip():
        return False
    if len(new) > len(old):
        return False  # 更精的时间戳是新观察
    try:
        newer = datetime.fromisoformat(new).replace(tzinfo=None)
        older = datetime.fromisoformat(old).replace(tzinfo=None)
    except ValueError:
        return new >= old
    return newer >= older


def new_observations(rows: list, db, sid: str, outdir: Path) -> list:
    """版本化源：按 (board, source, url, title, text, created_at) 全签名判定新观察。"""
    db.execute(
        "CREATE TABLE IF NOT EXISTS versioned_urls"
        "(board TEXT, url TEXT, title TEXT, text TEXT, created_at TEXT)"
    )
    unique: dict = {}
    for item in rows:
        legacy_code = item["code"]
        vcode = version_code(item)
        item["_vcode"] = vcode
        if (
            item.get("_calendar_values")
            or item.get("_microsoft_detail")
            or item.get("_published_revision")
        ):
            # 版本化行（日历多版本/微软详情/已发布链接的跨轮修订）用 vcode
            # 区分同 url 的版本；批内首发行保留 url_code，共享 seen。
            item["code"] = vcode
        unique.setdefault(vcode, (item, legacy_code))
    candidates = [item for item, _ in unique.values()]
    db.execute("CREATE TABLE IF NOT EXISTS versioned_obs(board TEXT, key TEXT)")
    exact = _obs_keys(db, sid)
    if sid == MKTNEWS and candidates:
        db.execute(
            "CREATE TABLE IF NOT EXISTS mktnews_links(url TEXT PRIMARY KEY)"
        )
        candidates = dedup_mktnews(candidates, db, exact)
    # dedup_mktnews 在判定 published 修订链后打标；code 决策（上面 875-882
    # 先于 dedup 执行）在这里补应用到打标的行。
    for item in candidates:
        if item.get("_published_revision"):
            item["code"] = item["_vcode"]
    pending: list = []
    old_codes: set = set()
    microsoft_urls: set = set()
    for item in candidates:
        if item["_vcode"] in exact:
            continue
        if item["url"]:
            old_ca = _replayed_content(db, sid, item)
            versioned_row = (
                item["code"] == item["_vcode"]
                or item["code"] != code_of(item["url"])
            )
            if (
                old_ca is not None
                and not versioned_row
                and _coarser_replay(item.get("created_at") or "", old_ca)
            ):
                # 普通 url_code 行的同 url+title+text 跨轮回放不算新观察；
                # 版本化行（nv1 码）由全签名判重。
                # 版本证据由 record_observations 记入 news_time_versions。
                continue
        if (item.get("_calendar_values") or item.get("_microsoft_detail")) and seen_frozen_version(db, item):
            continue
        old_code = unique[item["_vcode"]][1]
        if item["url"] and has_legacy_url(db, sid, old_code):
            old_codes.add(old_code)
        if item.get("_microsoft_detail"):
            microsoft_urls.add(item["url"])
        pending.append(item)
    if not old_codes:
        return pending
    history = _history_index(outdir, sid, old_codes, microsoft_urls)
    admitted: list = []
    for item in pending:
        old_code = unique[item["_vcode"]][1]
        if item["url"] and old_code in old_codes and not item.get("_microsoft_detail"):
            signature = observation(item)
            title, text, stamp = signature[3:]
            prior = [old for old, _ in history.get(signature[:3], ())]
            if (title, text, stamp) in prior:
                continue
            if sid == MICROSOFT and not prior and not item.get("_microsoft_detail"):
                # url 已注册（legacy seen）但历史里没有任何证据行：rss 占位不落盘，
                # 等 html 详情抓到真实正文再落。
                continue
            stamps = [old[2] for old in prior if old[:2] == (title, text)]
            if (
                sid == MICROSOFT
                and stamps
                and stamp
                and any(stamp.startswith(old) for old in stamps if len(old) == 16)
            ):
                # 旧行只有分钟级时间戳，feed 的秒级时间戳是同一观察的展开。
                continue
        if item["url"] and has_legacy_url(db, sid, old_code):
            signature = observation(item)
            prior = history.get(signature[:3], ())
            if any(old == signature[3:] for old, _ in prior):
                continue
        if item.get("_microsoft_detail"):
            signature = observation(item)
            title, text, stamp = signature[3:]
            prior = history.get(signature[:3], ())
            if not prior or any(
                url_only
                and (title, text) == (old_title, old_text)
                and (
                    not stamp
                    or not old_stamp
                    or (len(old_stamp) == 16 and old_stamp == stamp[:16])
                )
                for (old_title, old_text, old_stamp), url_only in prior
            ):
                continue
        admitted.append(item)
    return admitted


def news_month_bucket(item: dict) -> str:
    """按行内 created_at 字面前缀分月桶；绝不对无时区时间做时区换算。"""
    raw = item.get("created_at") or ""
    if isinstance(raw, str):
        m = _VALID_MONTH.match(raw.strip())
        if m:
            return f"{m.group(1)}-{m.group(2)}"
    return "unknown"


def partition_rows_by_month(rows: list[dict]) -> dict[str, list[dict]]:
    """将一批新闻行按各自 created_at 月份分桶，保留桶内相对顺序。"""
    buckets: dict[str, list[dict]] = {}
    for item in rows:
        buckets.setdefault(news_month_bucket(item), []).append(item)
    return buckets


class RssFeedCache:
    """单轮运行的线程安全 RSS feedUrl 抓取缓存（single-flight，去重同 URL 请求）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[bytes, str]] = {}
        self._inflight: dict[str, threading.Event] = {}

    def fetch(self, feed_url: str, client: httpx.Client) -> tuple[bytes, str]:
        while True:
            with self._lock:
                cached = self._entries.get(feed_url)
                if cached is not None:
                    return cached
                event = self._inflight.get(feed_url)
                if event is None:
                    event = threading.Event()
                    self._inflight[feed_url] = event
                    owner = True
                else:
                    owner = False
            if not owner:
                event.wait()
                continue
            try:
                r = client.get(feed_url, timeout=25)
                r.raise_for_status()
                result = (r.content, str(r.url))
            except Exception:
                with self._lock:
                    self._inflight.pop(feed_url, None)
                    event.set()
                raise
            with self._lock:
                self._entries[feed_url] = result
                self._inflight.pop(feed_url, None)
                event.set()
            return result


def recover_versioned_news(db, outdir: Path, sid: str) -> None:
    """从 pending part（崩溃残留）补登 seen/versioned_obs。"""
    db.execute(
        "CREATE TABLE IF NOT EXISTS pending_news_parts(source TEXT PRIMARY KEY, path TEXT NOT NULL)"
    )
    found = db.execute(
        "SELECT path FROM pending_news_parts WHERE source = ?", (sid,)
    ).fetchone()
    if not found:
        return
    relative = found[0]
    name = re.compile(
        f"(?:[0-9]{{4}}-[0-9]{{2}}|unknown)/part-[0-9]{{8}}-[0-9]{{6}}-{re.escape(sid)}-[0-9a-f]{{32}}\\.parquet"
    )
    if not name.fullmatch(relative):
        raise ValueError(f"invalid pending news path for {sid}: {relative}")
    part_path = outdir / relative
    if not part_path.exists():
        db.execute("DELETE FROM pending_news_parts WHERE source = ?", (sid,))
        db.commit()
        return
    with pq.ParquetFile(part_path) as part:
        cols = ["board", "code", "url", "title", "text"]
        if "created_at" in part.schema_arrow.names:
            cols.append("created_at")
        rows = part.read(columns=cols).to_pylist()
    if rows and any(
        r.get("board") != sid
        or "url" not in r
        or not isinstance(r.get("code"), str)
        or not re.fullmatch(r"(?:nv1:[0-9a-f]{64}|[0-9a-f]{12})", r["code"])
        for r in rows
    ):
        raise ValueError(f"invalid pending news part for {sid}: {relative}")
    db.executemany(
        "INSERT OR IGNORE INTO seen VALUES (?, ?, ?)", [(r["code"], 1, sid) for r in rows]
    )
    db.execute("CREATE TABLE IF NOT EXISTS versioned_obs(board TEXT, key TEXT)")
    db.executemany(
        "INSERT INTO versioned_obs VALUES (?, ?)",
        [(sid, r["code"]) for r in rows],
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS versioned_urls"
        "(board TEXT, url TEXT, title TEXT, text TEXT, created_at TEXT)"
    )
    db.executemany(
        "INSERT INTO versioned_urls VALUES (?, ?, ?, ?, ?)",
        [
            (
                sid,
                r["url"],
                r.get("title") or "",
                r.get("text") or "",
                r.get("created_at") or "",
            )
            for r in rows
            if r["url"]
        ],
    )
    if sid == MKTNEWS:
        db.execute("CREATE TABLE IF NOT EXISTS mktnews_links(url TEXT PRIMARY KEY)")
        db.executemany(
            "INSERT OR IGNORE INTO mktnews_links VALUES (?)",
            [(url,) for url in {r["url"] for r in rows} if url],
        )
    db.execute("DELETE FROM pending_news_parts WHERE source = ?", (sid,))
    db.commit()


def publish_versioned_news(db, outdir: Path, sid: str, rows: list) -> Path | None:
    """崩溃安全落盘：按行内月份分桶，逐桶先记 pending 再写盘，提交后清理。"""
    db.execute(
        "CREATE TABLE IF NOT EXISTS pending_news_parts(source TEXT PRIMARY KEY, path TEXT NOT NULL)"
    )
    db.execute("BEGIN IMMEDIATE")
    recover_versioned_news(db, outdir, sid)
    exact = _obs_keys(db, sid)
    rows[:] = [r for r in rows if r.get("_vcode") not in exact]
    if not rows:
        db.commit()
        return None
    buckets = partition_rows_by_month(rows)
    last_path: Path | None = None
    in_tx = True
    for month in sorted(buckets):
        chunk = buckets[month]
        if not in_tx:
            db.execute("BEGIN IMMEDIATE")
        sub = outdir / month
        path = sub / f"part-{time.strftime('%Y%m%d-%H%M%S')}-{sid}-{uuid.uuid4().hex}.parquet"
        relative = path.relative_to(outdir).as_posix()
        db.execute("INSERT OR REPLACE INTO pending_news_parts VALUES (?, ?)", (sid, relative))
        db.commit()
        in_tx = False
        staged = path.with_suffix(".tmp")
        staged.parent.mkdir(parents=True, exist_ok=True)
        try:
            pq.write_table(
                pa.Table.from_pylist(chunk, schema=NEWS_SCHEMA), staged, compression="snappy"
            )
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute(
                "SELECT path FROM pending_news_parts WHERE source = ?", (sid,)
            ).fetchone()
            if cur is None or cur[0] != relative:
                raise RuntimeError(f"news publication superseded for {sid}")
            staged.replace(path)
            db.executemany(
                "INSERT OR IGNORE INTO seen VALUES (?, ?, ?)", [(r["code"], 1, sid) for r in chunk]
            )
            db.executemany(
                "INSERT INTO versioned_obs VALUES (?, ?)",
                [(sid, r["_vcode"]) for r in chunk],
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS versioned_urls"
                "(board TEXT, url TEXT, title TEXT, text TEXT, created_at TEXT)"
            )
            db.executemany(
                "INSERT INTO versioned_urls VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        sid,
                        r["url"],
                        r.get("title") or "",
                        r.get("text") or "",
                        r.get("created_at") or "",
                    )
                    for r in chunk
                    if r["url"]
                ],
            )
            if sid == MKTNEWS:
                db.execute("CREATE TABLE IF NOT EXISTS mktnews_links(url TEXT PRIMARY KEY)")
                db.executemany(
                    "INSERT OR IGNORE INTO mktnews_links VALUES (?)",
                    [(url,) for url in {r["url"] for r in chunk} if url],
                )
            db.execute("DELETE FROM pending_news_parts WHERE source = ?", (sid,))
            db.commit()
            last_path = path
        except Exception:
            db.rollback()
            raise
        finally:
            staged.unlink(missing_ok=True)
    return last_path


class SeenSet:
    def __init__(self, db):
        self._db = db
        self._cache = {}

    def __contains__(self, code) -> bool:
        if code in self._cache:
            return self._cache[code]
        hit = (
            self._db.execute("SELECT 1 FROM seen WHERE code = ?", (code,)).fetchone()
            is not None
        )
        self._cache[code] = hit
        return hit

    def update(self, codes) -> None:
        for code in codes:
            self._cache[code] = True


def dedup_mktnews(rows: list, db, exact: set) -> list:
    counts = Counter(item["url"] for item in rows)
    representatives = {}
    for item in rows:
        if item["text"] and not item.get("_calendar_values"):
            representatives.setdefault(item["url"], item)
    protected, contested, fresh = set(), [], []
    for url, item in representatives.items():
        published = url and (
            db.execute("SELECT 1 FROM mktnews_links WHERE url = ?", (url,)).fetchone()
            or has_legacy_url(db, MKTNEWS, code_of(url))
        )
        if not published and counts[url] <= 1:
            fresh.append(url)
            continue
        protected.add(url)
        # 已发布链接的修订行（跨轮重来的同 url 行）用 nv1 版本码落盘，
        # 同 url 的 title 修订各占一行 seen；批内首发行保留 url_code。
        if published:
            for r in rows:
                if r["url"] == url and not r.get("_calendar_values"):
                    r["_published_revision"] = True
        # A confirmed link with an unseen revision in this batch competes in the
        # minhash cluster so a first-seen neighbor cannot steal its slot; one
        # whose versions are all already recorded does not.
        if any(item["_vcode"] not in exact for item in rows
               if item["url"] == url and item["text"] and not item.get("_calendar_values")):
            contested.append(url)
    # fresh 孤行也要与 protected 代表同场聚类：全 exact 轮里 revision 已登记，
    # 没有锚 first-seen 邻居会单独成簇漏进来。锚只认 seen 里留有落盘证据的
    # 代表——--reset 清空 seen 后重新接纳（不吞重放的邻居）。
    anchors = [
        representatives[u]
        for u in sorted(protected)
        if db.execute(
            "SELECT 1 FROM seen WHERE code IN (?, ?) AND floor = 1 AND board = ?",
            (representatives[u]["_vcode"], code_of(representatives[u]["url"]),
             MKTNEWS),
        ).fetchone()
    ]
    kept = {r["url"] for r in dedup_rows(
        anchors + [representatives[u] for u in contested + fresh]
    )}
    return [r for r in rows if not r["text"] or r.get("_calendar_values")
            or r["url"] in protected or r["url"] in kept]


def write_part(path, rows, schema):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    try:
        pq.write_table(
            pa.Table.from_pylist(rows, schema=schema), tmp, compression="snappy"
        )
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)

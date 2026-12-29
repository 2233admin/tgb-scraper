"""Health tracking, source scheduling, parallel capture, snapshot, and CLI entrypoint."""

import argparse
import hashlib
import json
import sqlite3
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic

import httpx

import jin10.mcp_poll as jin10_mcp_poll
from newsroom.host_policy import Deferred, HostPolicy, retry_deadline
from newsroom.news_constants import (
    CapabilityGap,
    EXACT_DEDUP_SOURCES,
    EXTRA,
    HEALTH,
    MCP_FLASH_SCHEMA,
    METADATA_FEEDS,
    MICROSOFT,
    MKTNEWS,
    NEWS_BASE_SCHEMA,
    NEWS_SCHEMA,
    NonJson,
    PARALLEL_KINDS,
    PROBE_SECONDS,
    ROOT,
    SEC_10K,
    SKIP,
    SourceUnavailable,
    UA,
    VERSIONED_KINDS,
    WIRE_FEEDS,
)
from newsroom.news_parsers import (
    add_microsoft_details,
    fill_rss_bodies,
    parse_cdp_html,
    parse_cdp_json,
    parse_json,
    parse_metadata_rss,
    parse_miit,
    parse_opencli,
    parse_rss,
    parse_web,
    sec_user_agent,
)
from newsroom.news_storage import (
    RssFeedCache,
    SeenSet,
    code_of,
    dedup_mktnews,
    has_legacy_url,
    new_observations,
    partition_rows_by_month,
    publish_versioned_news,
    recover_versioned_news,
    version_code,
    write_part,
)
from newsroom.temporal import record_observations
from nmd_runtime.acquisition_cache import capture
from nmd_runtime.opencli_run import run as run_opencli
from nmd_runtime.scrape import dedup_rows, open_state

def _auto_pipeline(source_id: str, batch_id: str, *, root: Path | None = None) -> None:
    """Push the committed capture into the local pipeline; a failure never fails the poll."""
    import asyncio

    from nmd_runtime import pipeline

    try:
        report = asyncio.run(pipeline.sync(root or ROOT, "news:" + source_id))
    except Exception as exc:
        print(
            f"pipeline skipped for {batch_id}: {type(exc).__name__}: {exc}",
            flush=True,
        )
        return
    print("pipeline " + json.dumps(report, ensure_ascii=False), flush=True)


def load_health() -> dict:
    try:
        return json.loads(HEALTH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def mark(
    h: dict,
    sid: str,
    ok: bool,
    now: float,
    failed: bool = False,
    *,
    written=0,
    parsed=None,
    reason=None,
    retry_at=None,
) -> None:
    st = h.setdefault(sid, {})
    failures = st.get("fail", 0) + 1 if failed else 0
    if failed:
        outcome = "error"
        if failures >= 5:
            retry_at = max(now + PROBE_SECONDS, retry_at or 0)
    elif ok:
        outcome = "updated" if written else "unchanged"
    else:
        outcome = "empty"
    st.pop("quiet", None)
    st.update(
        last=now,
        last_success_at=now if ok else st.get("last_success_at"),
        outcome=outcome,
        reason=reason,
        parsed_rows=parsed,
        written_rows=written,
        retry_at=retry_at,
        state="dead" if failures >= 5 else "ok",
        fail=failures,
        empty=0 if ok else st.get("empty", 0) + 1,
    )


def retry_time(st):
    if st.get("retry_at") is not None:
        return st["retry_at"]
    if st.get("state") == "dead" and st.get("fail", 0) >= 5:
        return st.get("last", 0) + PROBE_SECONDS
    return None


def failure_details(exc, now):
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        deadline = exc.response.extensions.get("news_retry_at")
        if deadline is None and status in (429, 503):
            deadline = retry_deadline(exc.response.headers.get("Retry-After", ""), now)
        return f"HTTP {status}", deadline
    if isinstance(exc, NonJson):
        return "non JSON response", None
    if isinstance(exc, httpx.ConnectError) and "SSL" in str(exc).upper():
        return "TLS connection error", None
    if isinstance(exc, CapabilityGap):
        return f"capability gap: {exc.args[0]}", None
    if type(exc) is ValueError and exc.args in (
        ("missing configured JSON list",),
        ("missing Tencent article list",),
        ("unrecognized RSS response",),
    ):
        return exc.args[0], None
    return type(exc).__name__, None


def save_health(h):
    HEALTH.parent.mkdir(parents=True, exist_ok=True)
    tmp = HEALTH.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(h, ensure_ascii=False), encoding="utf-8")
        tmp.replace(HEALTH)
    finally:
        tmp.unlink(missing_ok=True)

def registry_sha(path=None) -> str:
    p = path or (ROOT / "sources.json")
    return hashlib.sha256(p.read_bytes()).hexdigest()[:12]


def load_sources() -> list:
    sources = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))["sources"]
    extra_ids = {s["id"] for s in EXTRA}
    return [s for s in sources if s["id"] not in extra_ids] + EXTRA


def _db_count(path, sql):
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:

        return db.execute(sql).fetchone()[0]
    except sqlite3.Error:
        return None
    finally:
        db.close()


def source_state(health=None, *, state_db=None, cache_db=None) -> dict:
    h = health if health is not None else load_health()
    dead = [
        {
            "id": sid,
            "fail": st.get("fail", 0),
            "reason": st.get("reason"),
            "last_success_at": st.get("last_success_at"),
        }
        for sid, st in h.items()
        if st.get("state") == "dead"
    ]
    dead.sort(key=lambda d: (-d["fail"], d["id"]))
    return {
        "health_entries": len(h),
        "dead": dead,
        "seen": _db_count(state_db or (ROOT / "data" / "state.db"), "SELECT COUNT(*) FROM seen"),
        "batches": _db_count(
            cache_db or (ROOT / "data" / "acquisition-cache.sqlite3"),
            "SELECT COUNT(*) FROM batches",
        ),
    }


def print_status() -> None:
    st = source_state()
    print(f"注册表 sha256:{registry_sha()} 源 {len(load_sources())} 个")
    print(f"健康条目 {st['health_entries']}；已见 {st['seen']} 条；采集批次 {st['batches']} 个")
    print(f"死源 {len(st['dead'])} 个：")
    for d in st["dead"]:
        ls = d["last_success_at"]
        when = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ls)) if ls else "从未成功"
        print(f"  {d['id']} fail={d['fail']} reason={d['reason'] or '-'} last_success={when}")


def _parallel_safe(src: dict) -> bool:
    if src["id"] in (MICROSOFT, jin10_mcp_poll.SOURCE):
        return False
    cfg = src.get("config") or {}
    return src["kind"] in PARALLEL_KINDS or "itemSelector" in cfg


def _guarded_parse(
    src: dict,
    client: httpx.Client,
    seen: "set | SeenSet",
    outdir: Path,
    feed_cache: RssFeedCache | None = None,
):
    # The same dispatch serves the prefetch workers and the serial sources.
    try:
        if src["id"] in METADATA_FEEDS:
            return ("meta", parse_metadata_rss(src, client))
        if src["kind"] == "miit_list":
            return ("rows", parse_miit(src, client))
        if src["kind"] == "rss":
            return ("rows", parse_rss(src, client, seen, outdir, feed_cache=feed_cache))
        if src["kind"] == "opencli":
            return ("rows", parse_opencli(src))
        if src["kind"] == "cdp_json":
            return ("rows", parse_cdp_json(src))
        if src["kind"] == "cdp_html":
            return ("rows", parse_cdp_html(src))
        if src["kind"] == "json_list":
            return ("rows", parse_json(src, client))
        if "itemSelector" in (src.get("config") or {}) or (src.get("config") or {}).get("adapter"):
            return ("rows", parse_web(src, client))
        return ("rows", parse_json(src, client))
    except Exception as e:  # noqa: BLE001
        return ("exc", e)


def _capture_parse(src, client, seen, outdir, feed_cache: RssFeedCache | None = None):
    if src["id"] == jin10_mcp_poll.SOURCE:
        try:
            rows, batch = jin10_mcp_poll.poll(ROOT / "data")
            return "rows", rows, batch
        except Exception as exc:
            return "exc", exc, None
    kind, value = _guarded_parse(src, client, seen, outdir, feed_cache=feed_cache)
    if isinstance(value, Deferred):
        return "deferred", value, None
    if kind == "meta":
        return "meta", value, capture(
            ROOT / "data" / "acquisition-cache.sqlite3",
            "news:" + src["id"],
            value[0],
            stage="parsed_rows",
        )
    batch_id = capture(
        ROOT / "data" / "acquisition-cache.sqlite3",
        "news:" + src["id"],
        value if kind == "rows" else None,
        stage="parsed_rows",
        error=type(value).__name__ if kind == "exc" else None,
    )
    return kind, value, batch_id


def run_snapshot(selector: str) -> None:
    """快照式读取：按源 id 或 accessTier 拉当下数据，stdout 输出 JSON。

    不写 parquet、不记 seen、不进 pipeline、不动 health——有接口就行，
    数据按需现取，跟人打开页面看一眼一样。限流仍走 HostPolicy 事件钩子。
    """
    sources = load_sources()
    if selector in ("official", "contractless"):
        picked = [
            s for s in sources if (s.get("config") or {}).get("accessTier") == selector
        ]
        if not picked:
            raise SystemExit(f"no sources tagged accessTier={selector}")
    else:
        picked = [s for s in sources if s["id"] == selector]
        if not picked:
            raise SystemExit(f"unknown source id: {selector}")
    out = []
    feed_cache = RssFeedCache()
    with httpx.Client(
        headers={"User-Agent": UA},
        follow_redirects=True,
        timeout=25,
    ) as client:
        for src in picked:
            kind, value = _guarded_parse(src, client, set(), ROOT / "data", feed_cache=feed_cache)
            entry = {"source": src["id"], "tier": (src.get("config") or {}).get("accessTier")}
            if kind == "rows":
                entry["ok"] = True
                entry["rows"] = value
            elif kind == "meta":
                entry["ok"] = True
                entry["rows"] = value[0]
                entry["rejected"] = value[1]
            else:
                entry["ok"] = False
                entry["error"] = f"{type(value).__name__}: {value}"
            out.append(entry)
    print(json.dumps(out, ensure_ascii=False, indent=2))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", help="只跑一个 source id")
    ap.add_argument("--limit", type=int, default=0, help="最多跑几个源，0=全部")
    ap.add_argument("--reset", help="清掉该 board 的 seen 后重抓")
    ap.add_argument(
        "--followup-once",
        action="store_true",
        help="本轮新入库的金十快讯最多触发两项发行人公告核对（不回访金十）",
    )
    ap.add_argument(
        "--x-limit", type=int, default=0, help="每轮只跑 N 个 X 源，轮换；0=全部"
    )
    ap.add_argument(
        "--tier",
        help="只跑该 accessTier（official/contractless）的源，配合 interval_minutes 门控",
    )
    ap.add_argument("--status", action="store_true", help="只输出源状态视图后退出")
    ap.add_argument(
        "--snapshot",
        help="快照式读取：按源 id 或 accessTier（official/contractless）拉当下数据，"
        "stdout 输出 JSON，不落 parquet、不记 seen、不进 pipeline；与 --reset/--followup-once/--x-limit 互斥",
    )
    a = ap.parse_args()
    if a.snapshot and (a.reset or a.followup_once or a.x_limit):
        ap.error(
            "--snapshot cannot be combined with --reset/--followup-once/--x-limit"
        )
    if a.followup_once and (a.source != "jin10-flash" or a.reset):
        ap.error(
            "--followup-once requires --source jin10-flash and cannot be used with --reset"
        )
    followup_run = uuid.uuid4().hex if a.followup_once else None
    if a.status:
        print_status()
        return
    if a.snapshot:
        run_snapshot(a.snapshot)
        return
    followup_new = followup_queued = 0
    if a.source == SEC_10K and not a.reset:
        try:
            sec_user_agent()
        except SourceUnavailable as e:
            print(f"unavailable {SEC_10K}: {e}", flush=True)
            raise SystemExit(2) from None

    sources = load_sources()
    print(f"注册表 sha256:{registry_sha()} 源 {len(sources)}", flush=True)
    next_x_offset = None
    if a.x_limit > 0 and not (a.source or a.reset):
        offset_path = ROOT / "data" / "x_offset.json"
        xs = [s for s in sources if s["id"].startswith("x-")]
        rest = [s for s in sources if not s["id"].startswith("x-")]
        off = 0
        try:
            off = json.loads(offset_path.read_text(encoding="utf-8")).get("n", 0) % max(
                len(xs), 1
            )
        except FileNotFoundError:
            pass
        pick = xs[off : off + a.x_limit]
        if pick and not a.limit:
            next_x_offset = off + len(pick)
        sources = rest + pick
        print(f"X 轮换：本轮 {len(pick)} 个，offset {off}", flush=True)
    db = open_state(ROOT / "data" / "state.db")
    if a.reset:
        n = db.execute("DELETE FROM seen WHERE board = ?", (a.reset,)).rowcount
        # 加 board 列之前的新闻行都挂在 'bbs' 下，按 12 位 hex 的 code 识别
        n += db.execute(
            "DELETE FROM seen WHERE board = 'bbs' AND length(code) = 12 "
            "AND code NOT GLOB '*[^0-9a-f]*'"
        ).rowcount
        db.commit()
        print(f"已清 {a.reset} 的 seen: {n} 条")
        return
    seen = SeenSet(db)
    gate = HostPolicy(ROOT / "data/news-host-policy.sqlite3")
    client = httpx.Client(
        headers={"User-Agent": UA}, follow_redirects=True, event_hooks=gate.hooks()
    )
    outdir = ROOT / "data" / "parquet" / "board=news"

    done = skipped = 0
    selected_feed_failed = False
    h = load_health()
    now = time.time()
    jobs = []
    for src in sources:
        if a.source and src["id"] != a.source:
            continue
        if a.tier and (src.get("config") or {}).get("accessTier") != a.tier:
            continue
        metadata_feed = src["id"] in METADATA_FEEDS
        rejected = 0
        st = h.get(src["id"], {})
        if src["id"] == jin10_mcp_poll.SOURCE and st.get("adapter") != "jin10_mcp":
            # A hold on the retired HTTP endpoint does not describe the guarded MCP service.
            st = h[src["id"]] = {"adapter": "jin10_mcp"}
        if (
            st.get("reason") in ("HTTP 401", "HTTP 403")
            and not st.get("response_host")
            and gate.legacy_blocked("news:" + src["id"], st.get("last") or 0)
        ):
            print(
                f"deferred {src['id']}: permission review (legacy source receipt)",
                flush=True,
            )
            skipped += 1
            continue
        retry_at = retry_time(st)
        if (
            retry_at is not None
            and now < retry_at
            and (
                not a.source
                or a.followup_once
                or st.get("reason") in ("HTTP 429", "HTTP 503")
            )
        ):
            print(f"backoff {src['id']} (retry_at={retry_at})", flush=True)
            skipped += 1
            continue
        interval = src.get("interval_minutes")
        # interval_minutes 门控：距上次成功不足间隔就跳过；显式 --source 不受限。
        last_ok = st.get("last_success_at")
        if (
            type(interval) is int
            and not a.source
            and last_ok
            and now - last_ok < interval * 60
        ):
            print(f"deferred {src['id']} (interval={interval}m)", flush=True)
            skipped += 1
            continue
        if src["kind"] in SKIP:
            print(f"skip {src['id']} ({src['kind']})", flush=True)
            skipped += 1
            continue
        jobs.append(src)
    if a.limit:
        jobs = jobs[: a.limit]
    # 解析预热：纯 HTTP 源并发抓，主循环只取结果；提交仍按源顺序串行，
    # seen/去重/落盘/health 的字节与串行一致。限流类异常照原样走慢道分支。
    feed_cache = RssFeedCache()
    warmed: dict[str, tuple] = {}
    todo = [s for s in jobs if _parallel_safe(s)]
    if todo:
        with ThreadPoolExecutor(max_workers=4) as ex:
            for src, outcome in zip(
                todo,
                ex.map(
                    lambda s: _capture_parse(s, client, seen, outdir, feed_cache=feed_cache),
                    todo,
                ),
            ):
                warmed[src["id"]] = outcome
    for src in jobs:
        regular_jin10 = src["id"] == "jin10-flash" and not (a.source or a.reset)
        if regular_jin10:
            import flash.followup as flash_followup

            followup_run = "poll-" + uuid.uuid4().hex
        st = h.setdefault(src["id"], {})
        started = monotonic()
        print(
            f"start {src['id']} at={time.strftime('%Y-%m-%dT%H:%M:%S%z')}",
            flush=True,
        )
        kind, payload, batch_id = (
            warmed.pop(src["id"])
            if src["id"] in warmed
            else _capture_parse(src, client, seen, outdir, feed_cache=feed_cache)
        )
        if kind == "deferred":
            st["deferred"] = dict(
                at=time.time(),
                host=payload.host,
                reason=payload.reason,
                retry_at=payload.retry_at,
            )
            save_health(h)
            print(f"deferred {src['id']}: {payload}", flush=True)
            skipped += 1
            continue
        st.pop("deferred", None)
        st.pop("response_host", None)
        if kind == "exc":
            exc = payload
            checked_at = time.time()
            reason, retry_at = failure_details(exc, checked_at)
            print(
                f"fail {src['id']}: {reason} elapsed={monotonic() - started:.2f}s",
                flush=True,
            )
            mark(
                h,
                src["id"],
                False,
                checked_at,
                failed=True,
                reason=reason,
                retry_at=retry_at,
            )
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.extensions.get(
                "news_access_hold"
            ):
                st["response_host"] = exc.request.url.host
            if regular_jin10:
                with db:
                    flash_followup.record_poll(
                        db, followup_run, sys.argv, outcome="parse_error", reason=reason
                    )
            selected_feed_failed = bool(a.source and src["id"] in METADATA_FEEDS)
            save_health(h)
            skipped += 1
            continue
        if src["id"] == jin10_mcp_poll.SOURCE:
            import flash.followup as flash_followup

            parsed = len(payload)
            with db:
                written, followup_queued = jin10_mcp_poll.publish(
                    db,
                    ROOT,
                    payload,
                    batch_id,
                    run_id=followup_run,
                    regular=regular_jin10,
                )
            followup_new = written
            mark(
                h,
                src["id"],
                bool(parsed),
                time.time(),
                parsed=parsed,
                written=written,
                reason=None if parsed else "no parsed items",
            )
            st["mcp_snapshot"] = batch_id
            save_health(h)
            print(
                f"{st['outcome']} {src['id']} snapshot={batch_id} written={written}",
                flush=True,
            )
            if (
                regular_jin10
                and (ROOT / "data/ops/jin10-mcp/flash-history.sqlite3").is_file()
            ):
                import jin10.mcp_history as jin10_mcp_history

                try:
                    print(
                        "jin10 history",
                        jin10_mcp_history.maintain(ROOT / "data", 8),
                        flush=True,
                    )
                except (RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
                    print(
                        f"jin10 history paused: {type(exc).__name__}: {exc}", flush=True
                    )
            done += 1
            continue
        if kind == "meta":
            rows, rejected = payload
        else:
            rows = payload
            rejected = 0
        parsed = len(rows)
        # 先记 journal（真见即记，含预 seen 重复），后过滤 seen：parquet 成败不影响 sightings。
        # _legacy_known 按同源同 board 的旧 seen 逐行判定，不是一律 True。
        for r in rows:
            r["_legacy_known"] = (
                db.execute(
                    "SELECT 1 FROM seen WHERE code = ? AND board = ?",
                    (r.get("code"), src["id"]),
                ).fetchone()
                is not None
            )
        with db:
            record_observations(db, "news:" + src["id"], rows)
        if (
            src["id"] in VERSIONED_KINDS
            or src["kind"] in VERSIONED_KINDS
        ) and not metadata_feed and src["id"] not in WIRE_FEEDS:
            # 版本化源按全签名判定新观察，不走 legacy seen 短路。
            # bodyFromUrl 详情抓取放在滤重之前：404 空正文先落盘，
            # 恢复轮的全文对空正文是"更精"观察，能自然落盘（无需 --reset）。
            if (
                src["kind"] == "rss"
                and src["id"] != MICROSOFT
                and (src.get("config") or {}).get("bodyFromUrl")
            ):
                fill_rss_bodies(rows, client, src)
            recover_versioned_news(db, outdir, src["id"])
            rows = new_observations(rows, db, src["id"], outdir)
            if src["id"] == MICROSOFT:
                add_microsoft_details(rows, db, client)
            p = publish_versioned_news(db, outdir, src["id"], rows)
            if p is None:
                rows = []
            else:
                seen.update(r["code"] for r in rows)
            mark(h, src["id"], bool(parsed), time.time(), parsed=parsed,
                 written=len(rows), reason=None if parsed else "no parsed items")
            print(
                f"ok   {src['id']:26s} {len(rows):4d} 行"
                f" elapsed={monotonic() - started:.2f}s",
                flush=True,
            )
            save_health(h)
            if parsed:
                _auto_pipeline(src["id"], batch_id)
            if parsed and not (a.source or a.reset) and src["id"] == "cn-gelonghui-live":
                import jin10.backfill as jin10_backfill

                try:
                    result = jin10_backfill.after_poll(
                        ROOT / "data", db, src, batch_id, client
                    )
                    if result:
                        print(
                            f"{src['id']} history {result['status']}: {result['receipt']}",
                            flush=True,
                        )
                except Exception as exc:
                    # A history failure does not invalidate the committed live poll.
                    print(
                        f"{src['id']} history incomplete for {batch_id}: {exc}", flush=True
                    )
            done += 1
            if a.limit and done >= a.limit:
                break
            continue
        rows = [r for r in rows if r["code"] not in seen]
        if (
            src["kind"] == "rss"
            and src["id"] != MICROSOFT
            and (src.get("config") or {}).get("bodyFromUrl")
        ):
            fill_rss_bodies(rows, client, src)
        if src["kind"] == "rss":
            # Same-URL observations may differ within this batch despite sharing a persistent code.
            by_observation = {}
            for item in rows:
                key = (
                    item["source"],
                    item["url"],
                    item["title"],
                    item["text"],
                    item["created_at"],
                )
                by_observation.setdefault(key, item)
            rows = list(by_observation.values())
        elif src["id"] == MKTNEWS:
            rows = dedup_mktnews(rows)
        elif src["id"] in EXACT_DEDUP_SOURCES:
            # Text-only MinHash would discard distinct URLs or clock-only revisions.
            by_code = {}
            for item in rows:
                by_code.setdefault(item["code"], item)
            rows = list(by_code.values())
        else:
            rows = dedup_rows(rows)
        if rejected and not rows:
            print(f"fail {src['id']}: kept=0 rejected={rejected}", flush=True)
            mark(
                h,
                src["id"],
                False,
                time.time(),
                parsed=0,
                reason=f"{rejected} rejected entries",
            )
            save_health(h)
            selected_feed_failed = bool(a.source)
            done += 1
            if a.limit and done >= a.limit:
                break
            continue
        if rejected:
            print(
                f"partial {src['id']}: kept={len(rows)} rejected={rejected}",
                flush=True,
            )
            selected_feed_failed = bool(a.source)
        if rows:
            schema = NEWS_SCHEMA if src["id"] == MICROSOFT else NEWS_BASE_SCHEMA
            buckets = partition_rows_by_month(rows)
            written_months = []
            for month in sorted(buckets):
                chunk = buckets[month]
                p = (
                    outdir
                    / month
                    / f"part-{time.strftime('%Y%m%d-%H%M%S')}-{src['id']}-{uuid.uuid4().hex}.parquet"
                )
                write_part(p, chunk, schema)
                written_months.append(month)
            checkpoints = [r["code"] for r in rows]
            if src["id"] == MICROSOFT:
                checkpoints.extend(r["_url_code"] for r in rows if "_url_code" in r)
            insert_seen = "INSERT OR IGNORE INTO seen VALUES (?, ?, ?)"
            db.executemany(insert_seen, [(code, 1, src["id"]) for code in checkpoints])
            db.commit()
            seen.update(checkpoints)
            mark(h, src["id"], True, time.time(), parsed=parsed, written=len(rows))
            print(
                f"ok   {src['id']:26s} {len(rows):4d} 行 -> {','.join(written_months)} [{st.get('state', 'ok')}]"
                f" elapsed={monotonic() - started:.2f}s",
                flush=True,
            )
        else:
            mark(
                h,
                src["id"],
                bool(parsed),
                time.time(),
                parsed=parsed,
                reason=None if parsed else "no parsed items",
            )
            print(
                f"{st['outcome']} {src['id']} [{st['state']}] elapsed={monotonic() - started:.2f}s",
                flush=True,
            )
        save_health(h)
        if parsed:
            _auto_pipeline(src["id"], batch_id)
        if parsed and not (a.source or a.reset) and src["id"] == "cn-gelonghui-live":
            import jin10.backfill as jin10_backfill

            try:
                result = jin10_backfill.after_poll(
                    ROOT / "data", db, src, batch_id, client
                )
                if result:
                    print(
                        f"{src['id']} history {result['status']}: {result['receipt']}",
                        flush=True,
                    )
            except Exception as exc:
                # A history failure does not invalidate the committed live poll.
                print(
                    f"{src['id']} history incomplete for {batch_id}: {exc}", flush=True
                )
        done += 1
        if a.limit and done >= a.limit:
            break
    if next_x_offset is not None:
        tmp = offset_path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(json.dumps({"n": next_x_offset}), encoding="utf-8")
            tmp.replace(offset_path)
        finally:
            tmp.unlink(missing_ok=True)
    print(f"完成 {done} 个源，跳过 {skipped}")
    if followup_run:
        receipts = []
        if followup_queued:
            with httpx.Client(
                timeout=8, follow_redirects=False, event_hooks=gate.hooks()
            ) as public:
                receipts = flash_followup.drain(
                    db,
                    followup_run,
                    public,
                    artifact_root=ROOT / "data/ops/filing-objects",
                )
        print(
            "followup "
            + json.dumps(
                dict(
                    run_id=followup_run,
                    new=followup_new,
                    queued=followup_queued,
                    results=receipts,
                ),
                ensure_ascii=False,
            ),
            flush=True,
        )
    if selected_feed_failed:
        raise SystemExit(1)

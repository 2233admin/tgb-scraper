"""抖音短线关键词搜索指数：多关键词 × 视频列表，独立 schema 落 parquet。"""
import json
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryFile

import pyarrow as pa
import pyarrow.parquet as pq

from opencli_run import run as run_opencli

ROOT = Path(__file__).parent
OUT = ROOT / "data" / "index" / "douyin-search"
BATCH_TIMEOUT = 9 * 60  # Leave a minute for startup and cleanup before the scheduler kills the process.
SEARCH_TIMEOUT = 180
BATCH_TIMEOUT_ERROR = "抖音搜索批次超时（9 分钟），未写入快照"

SCHEMA = pa.schema([
    ("keyword", pa.string()), ("rank", pa.int32()), ("desc", pa.string()),
    ("author", pa.string()), ("likes", pa.int64()), ("comments", pa.int64()),
    ("shares", pa.int64()), ("url", pa.string()), ("taken_at", pa.string()),
])

DEFAULT = ["股市", "A股", "涨停", "跌停", "复盘", "游资", "财报", "降准", "降息",
           "美联储", "黄金", "原油", "人民币", "楼市", "半导体", "人工智能",
           "机器人", "新能源车", "光伏", "医药", "关税", "北向资金", "可转债",
           "美股", "港股", "比特币", "证监会", "IPO", "基金", "ETF"]


def daemon_failure(detail: str) -> bool:
    """True when OpenCLI could not reach or start its daemon.

    The daemon serves a port the browser extension can only reach, so this
    failure does not clear by retrying the same keyword.
    """
    return "BROWSER_CONNECT" in detail or "Failed to start opencli daemon" in detail


def run_search(keyword: str, timeout: float):
    # On Windows, descendants of the .cmd shim can keep capture pipes open after a timeout.
    # The search adapter needs a logged-in Douyin session, so no CDP fallback here.
    with TemporaryFile() as stdout, TemporaryFile() as stderr:
        p = run_opencli(
            ["douyin", "search", keyword, "--limit", "20", "-f", "json"],
            timeout=timeout,
            stdout=stdout,
            stderr=stderr,
            cdp_fallback=False,
        )
        stdout.seek(0)
        stderr.seek(0)
        return p.returncode, stdout.read(), stderr.read()


def main(argv=None) -> None:
    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) == 1 and args[0].startswith("@"):
        keywords = [line.strip() for line in (ROOT / args[0][1:]).read_text(encoding="utf-8").splitlines()
                    if line.strip() and not line.startswith("#")]
    else:
        keywords = args or DEFAULT
    now = time.strftime("%Y-%m-%d %H:%M")
    rows = []
    deadline = time.monotonic() + BATCH_TIMEOUT

    def time_left() -> float:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SystemExit(BATCH_TIMEOUT_ERROR)
        return remaining

    for kw in keywords:
        print(f"  搜索 {kw}", flush=True)
        for attempt in range(3):
            remaining = time_left()
            try:
                code, out, err = run_search(kw, min(SEARCH_TIMEOUT, remaining))
            except subprocess.TimeoutExpired:
                if remaining <= SEARCH_TIMEOUT:
                    raise SystemExit(f"{BATCH_TIMEOUT_ERROR}；当前关键词：{kw}") from None
                raise SystemExit(f"OpenCLI 搜索 {kw} 超时（{SEARCH_TIMEOUT} 秒）") from None
            if code == 0:
                break
            detail = err.strip() or out.strip()
            text = detail.decode("utf-8", "replace")[:500] or "无错误输出"
            print(f"  {kw} 第 {attempt + 1} 次，OpenCLI 退出码 {code}：{text}",
                  file=sys.stderr, flush=True)
            if daemon_failure(text):
                raise SystemExit(
                    f"OpenCLI 守护进程不可用，本轮中止：{text}"
                ) from None
            if attempt < 2:
                time.sleep(min(5 * (attempt + 1), time_left()))
        if code != 0:
            continue
        for it in json.loads(out.decode("utf-8"))["data"]:
            rows.append({
                "keyword": kw, "rank": int(it.get("rank") or 0),
                "desc": (it.get("desc") or "").strip()[:500],
                "author": it.get("author") or "",
                "likes": int(it.get("likes") or 0), "comments": int(it.get("comments") or 0),
                "shares": int(it.get("shares") or 0), "url": it.get("url") or "",
                "taken_at": now,
            })
        print(f"  {kw}: {len(rows)} 累计", flush=True)

    time_left()
    if not rows:
        raise SystemExit("没有结果")

    sub = OUT / time.strftime("%Y-%m-%d")
    sub.mkdir(parents=True, exist_ok=True)
    f = sub / f"part-{time.strftime('%H%M%S')}.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), f, compression="snappy")
    print(f"{len(rows)} 行 -> {f}")


if __name__ == "__main__":
    main()

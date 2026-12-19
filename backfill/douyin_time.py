"""用官方抖音 CLI 回填搜索快照的发布时间和互动数。先 `auth login` 扫码；无登录态退出 2 且不动文件。"""
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from social.dy_search import atomic_write

ROOT = Path(__file__).parent.parent
SRC = ROOT / "data" / "index" / "douyin-search"
CLI = ROOT / "data" / "douyin-cli" / "douyin-open-cli.exe"
BATCH = 20
VIDEO_RE = re.compile(r"^https://www\.douyin\.com/video/(\d+)$")
# 快照列 -> 官方 StatisticsInfo 字段；likes 只补空缺，不覆盖抓取时刻的观测值
ENGAGEMENT = {"likes": "DiggCountI64", "comments": "CommentCountI64",
              "shares": "ShareCountI64", "collects": "CollectCount"}


def run_cli(payload):
    return subprocess.run(
        [str(CLI), "video", "get", "--data", json.dumps(payload)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


def fetch_meta(ids, run=run_cli):
    """id -> {create_time, likes, comments, shares, collects}；缺失为 None。登录/传输失败抛 RuntimeError。"""
    try:
        meta = {}
        for i in range(0, len(ids), BATCH):
            chunk = ids[i:i + BATCH]
            r = run({"VideoIds": [int(x) for x in chunk]})
            if r.returncode != 0:
                raise RuntimeError(f"CLI 退出 {r.returncode}：{(r.stderr or r.stdout)[-300:]}")
            try:
                body = json.loads(r.stdout)["data"]
            except (json.JSONDecodeError, KeyError) as exc:
                raise RuntimeError(f"CLI 返回非预期信封：{r.stdout[-300:]}") from exc
            if body.get("err_no", 0) != 0:
                raise RuntimeError(f"服务端错误 {body.get('err_no')}：{body.get('err_msg')}")
            info = (body.get("data") or {}).get("VideoInfo", {})
            for vid in chunk:
                item = ((info.get(str(vid)) or {}).get("ItemInfo") or {})
                base = item.get("BaseInfo") or {}
                stats = item.get("StatisticsInfo") or {}
                row = {col: stats.get(field) if isinstance(stats.get(field), int) else None
                       for col, field in ENGAGEMENT.items()}
                ts = base.get("CreateTime")
                row["create_time"] = (datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                                      if isinstance(ts, int) else None)
                meta[vid] = row
        return meta
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"回填请求失败（可能未登录，先跑 auth login）：{exc}") from exc


def backfill_file(path, meta):
    table = pq.read_table(path)
    rows = table.to_pylist()
    counts = {col: 0 for col in ("create_time", *ENGAGEMENT)}
    for row in rows:
        m = VIDEO_RE.match(row.get("url") or "")
        if not m or m.group(1) not in meta:
            continue
        item = meta[m.group(1)]
        for col in counts:
            if row.get(col) is None and item[col] is not None:
                row[col] = item[col]
                counts[col] += 1
    if not any(counts.values()):
        return counts
    schema = table.schema
    for col in counts:
        if col not in schema.names:
            schema = schema.append(pa.field(col, pa.string() if col == "create_time" else pa.int64()))
    atomic_write(path, lambda tmp: pq.write_table(pa.Table.from_pylist(rows, schema=schema), tmp))
    return counts


def main(argv=None, run=run_cli):
    global SRC
    args = sys.argv[1:] if argv is None else list(argv)
    if args and Path(args[0]).is_dir():
        SRC = Path(args[0])
    fields = ["url", "create_time", *ENGAGEMENT]
    wanted = []
    for path in sorted(SRC.rglob("*.parquet")):
        names = pq.read_schema(path).names
        for row in pq.read_table(path, columns=[c for c in fields if c in names]).to_pylist():
            if (m := VIDEO_RE.match(row.get("url") or "")) and any(row.get(c) is None for c in fields[1:]):
                wanted.append(m.group(1))
    ids = list(dict.fromkeys(wanted))
    if not ids:
        print("没有待回填的发布时间和互动数")
        return 0
    try:
        meta = fetch_meta(ids, run)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 2
    total = {col: 0 for col in ("create_time", *ENGAGEMENT)}
    for path in sorted(SRC.rglob("*.parquet")):
        for col, n in backfill_file(path, meta).items():
            total[col] += n
    print("回填 " + " ".join(f"{col}{n}" for col, n in total.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

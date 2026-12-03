"""抖音关键词搜索：唯一分片原子发布；任一关键词失败则返回非零状态。"""
import json
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).parent
EXE = Path.home() / "AppData/Roaming/npm/opencli.cmd"
OUT = ROOT / "data" / "index" / "douyin-search"

SCHEMA = pa.schema([
    ("keyword", pa.string()), ("rank", pa.int32()), ("desc", pa.string()),
    ("author", pa.string()), ("likes", pa.int64()), ("comments", pa.int64()),
    ("shares", pa.int64()), ("url", pa.string()), ("taken_at", pa.string()),
])

DEFAULT = ["股市", "A股", "涨停", "跌停", "复盘", "游资", "财报", "降准", "降息",
          "美联储", "黄金", "原油", "人民币", "楼市", "半导体", "人工智能",
          "机器人", "新能源车", "光伏", "医药", "关税", "北向资金", "可转债",
          "美股", "港股", "比特币", "证监会", "IPO", "基金", "ETF"]
args = sys.argv[1:]
if len(args) == 1 and args[0].startswith("@"):
    keywords = [l.strip() for l in (ROOT / args[0][1:]).read_text(encoding="utf-8").splitlines()
                if l.strip() and not l.startswith("#")]
else:
    keywords = args or DEFAULT
now = time.strftime("%Y-%m-%d %H:%M")
rows = []
failed = False

for kw in keywords:
    for attempt in range(3):
        p = subprocess.run([str(EXE), "douyin", "search", kw, "--limit", "20", "-f", "json"],
                           capture_output=True, timeout=180)
        if p.returncode == 0:
            break
        time.sleep(5 * (attempt + 1))
    if p.returncode != 0:
        print(f"  跳过 {kw}: {p.stderr.decode('utf-8', 'replace')[:80]}")
        failed = True
        continue
    for it in json.loads(p.stdout.decode("utf-8"))["data"]:
        rows.append({
            "keyword": kw, "rank": int(it.get("rank") or 0),
            "desc": (it.get("desc") or "").strip()[:500],
            "author": it.get("author") or "",
            "likes": int(it.get("likes") or 0), "comments": int(it.get("comments") or 0),
            "shares": int(it.get("shares") or 0), "url": it.get("url") or "",
            "taken_at": now,
        })
    print(f"  {kw}: {len(rows)} 累计")

if not rows:
    raise SystemExit("没有结果")

sub = OUT / time.strftime("%Y-%m-%d")
sub.mkdir(parents=True, exist_ok=True)
f = sub / f"part-{time.strftime('%H%M%S')}-{uuid4().hex}.parquet"
staged = f.with_suffix(".tmp")
try:
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), staged, compression="snappy")
    staged.replace(f)
finally:
    staged.unlink(missing_ok=True)
print(f"{len(rows)} 行 -> {f}")
if failed:
    raise SystemExit("部分关键词失败")
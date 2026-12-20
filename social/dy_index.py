"""抖音热度指数：热点词 + 播放量，唯一分片原子发布到 parquet。"""
import json
import sys
import time
from pathlib import Path
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq

from nmd_runtime.opencli_run import run as run_opencli

ROOT = Path(__file__).parent.parent
OUT = ROOT / "data" / "index" / "douyin"

SCHEMA = pa.schema([
    ("tag_id", pa.string()), ("name", pa.string()),
    ("hot_value", pa.int64()), ("taken_at", pa.string()),
])

limit = sys.argv[1] if len(sys.argv) > 1 else "50"

p = run_opencli(["douyin", "hashtag", "hot", "--limit", limit, "-f", "json"], timeout=180)
if p.returncode != 0:
    detail = (p.stderr or b"").strip() or (p.stdout or b"").strip()
    message = detail.decode("utf-8", "replace")[:500] or "无错误输出"
    raise SystemExit(f"OpenCLI 退出码 {p.returncode}：{message}")
data = json.loads(p.stdout.decode("utf-8"))["data"]

now = time.strftime("%Y-%m-%d %H:%M")
rows = [{"tag_id": str(it["id"]), "name": it["name"],
         "hot_value": int(it.get("view_count") or 0), "taken_at": now} for it in data]
if not rows:
    raise SystemExit("没有热点词")

sub = OUT / time.strftime("%Y-%m-%d")
sub.mkdir(parents=True, exist_ok=True)
f = sub / f"part-{time.strftime('%H%M%S')}-{uuid4().hex}.parquet"
staged = f.with_suffix(".tmp")
try:
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), staged, compression="snappy")
    staged.replace(f)
finally:
    staged.unlink(missing_ok=True)
print(f"{len(rows)} 个热点词 -> {f}")
for r in rows[:5]:
    print(f"  {r['hot_value']:>10d}  {r['name']}")
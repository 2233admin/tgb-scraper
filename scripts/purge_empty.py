"""删掉指定源的历史坏行，原地重写 parquet。

python purge_empty.py <board> ...           删空正文
python purge_empty.py --notime <board> ...  删无时间
python purge_empty.py --badtime <board> ... 删时间格式不合规（非 YYYY-MM-DD 开头）
"""
import re
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).parent.parent
args = sys.argv[1:]
mode = next((a for a in args if a.startswith("--")), "")
targets = set(a for a in args if not a.startswith("--"))
if not targets:
    raise SystemExit("用法: python purge_empty.py [--notime|--badtime] <board> ...")

GOOD = re.compile(r"^\d{4}-\d{2}-\d{2}")


def bad(v: str) -> bool:
    v = v or ""
    if mode == "--badtime":
        return not GOOD.match(v)
    return not v.strip()


dropped = kept = 0
for f in sorted((ROOT / "data" / "parquet").rglob("*.parquet")):
    t = pq.ParquetFile(f).read()
    if "board" not in t.column_names:
        continue
    boards = t.column("board").to_pylist()
    col = "created_at" if mode else "text"
    vals = t.column(col).to_pylist()
    mask = [not (b in targets and bad(x)) for b, x in zip(boards, vals)]
    n = mask.count(False)
    if not n:
        continue
    dropped += n
    kept += len(mask) - n
    pq.write_table(t.filter(pa.array(mask)), f, compression="snappy")
    print(f"  {f.name}: 删 {n}")
print(f"共删 {dropped} 行，保留 {kept} 行")
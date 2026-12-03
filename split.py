from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq

root = Path(__file__).parent
import sys
base = sys.argv[1] if len(sys.argv) > 1 else "parquet"
files = sorted((root / "data" / base).rglob("*.parquet"))
boards = Counter()
rows = 0
for f in files:
    t = pq.ParquetFile(f).read()
    c = t.to_pydict()
    rows += t.num_rows
    src = c.get("source") or ["-"] * t.num_rows
    for b, s in zip(c["board"], src):
        boards[(b, s)] += 1

print(f"总行 {rows}  文件 {len(files)}")
for (b, s), n in boards.most_common():
    s = "-" if s is None else s
    print(f"  {b:26s} {s:8s} {n}")

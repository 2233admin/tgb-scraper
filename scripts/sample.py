import sys
from pathlib import Path

import pyarrow.parquet as pq

root = Path(__file__).parent.parent
files = sorted((root / "data" / "parquet").rglob("*.parquet"))
t = pq.ParquetFile(files[-1]).read()
c = t.to_pydict()
print("file:", files[-1].name, "rows:", t.num_rows)
n = int(sys.argv[1]) if len(sys.argv) > 1 else 3
for i in range(min(n, t.num_rows)):
    print("---")
    for k in c:
        v = c[k][i]
        if k == "text":
            v = (v or "")[:200]
        print(f"  {k:11s} {v}")
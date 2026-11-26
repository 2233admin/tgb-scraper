import re
from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq

files = sorted((Path(__file__).parent / "data" / "parquet").rglob("*x-watch*.parquet"))
rows = []
for f in files:
    c = pq.ParquetFile(f).read().to_pydict()
    for u in c["url"]:
        m = re.search(r"x\.com/([^/]+)/status", u or "")
        rows.append(m.group(1) if m else "?")
print("文件", len(files), "行", len(rows))
for a, n in Counter(rows).most_common():
    print(f"  @{a:20s} {n}")
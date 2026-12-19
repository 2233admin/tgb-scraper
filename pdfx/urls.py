import sys
from pathlib import Path

import pyarrow.parquet as pq

root = Path(__file__).parent.parent
want = {"cn-sse-announcements", "cn-szse-announcements", "cn-bjse-announcements",
        "oc-eastmoney-announcement"}
n = int(sys.argv[1]) if len(sys.argv) > 1 else 5
out = []
for f in sorted((root / "data" / "parquet").rglob("*.parquet")):
    c = pq.ParquetFile(f).read().to_pydict()
    for i in range(len(c["code"])):
        if c["board"][i] in want and (c["url"][i] or "").lower().endswith(".pdf"):
            out.append((c["code"][i], c["board"][i], c["title"][i], c["url"][i]))
            if len(out) >= n:
                break
    if len(out) >= n:
        break
for r in out:
    print(r)
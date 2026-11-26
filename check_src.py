import sys
from collections import defaultdict
from pathlib import Path

import pyarrow.parquet as pq

root = Path(__file__).parent / "data" / "parquet" / "board=news"
want = set(sys.argv[1:])
got = defaultdict(list)
for f in sorted(root.glob("*/*.parquet")):
    t = pq.ParquetFile(f).read().to_pydict()
    for b, ti, tx in zip(t["board"], t["title"], t["text"]):
        if b in want and len(got[b]) < 3:
            got[b].append((ti[:50], tx[:50]))
for k in want:
    print("==", k)
    for ti, tx in got.get(k, []):
        print("  ", ti, "|", tx)
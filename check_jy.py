from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq

root = Path(__file__).parent / "data" / "parquet" / "board=news"
fs = sorted(root.glob("*/*.parquet"))
c = Counter()
n = 0
sample = None
for f in fs:
    t = pq.ParquetFile(f).read().to_pydict()
    for b, ti, tx, ts in zip(t["board"], t["title"], t["text"], t["created_at"]):
        c[b] += 1
        n += 1
        if b == "cn-jiuyangongshe" and sample is None:
            sample = (ti[:40], ts, tx[:60])
print(f"{len(fs)} 文件 {n} 行, {len(c)} 个源")
print("jy:", c.get("cn-jiuyangongshe", 0))
print("样例:", sample)
print("top:", c.most_common(8))
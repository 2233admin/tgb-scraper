from datetime import date
from pathlib import Path

import pyarrow.parquet as pq

root = Path(__file__).parent.parent
today = date.today().isoformat()
hits = []
for f in sorted((root / "data" / "parquet").rglob("*.parquet")):
    c = pq.ParquetFile(f).read().to_pydict()
    for i, d in enumerate(c["created_at"]):
        if d and d[:10] > today:
            hits.append((d, c["board"][i], c["code"][i], c["title"][i][:40]))
print(len(hits), "条未来日期")
for h in hits[:10]:
    print(" ", h)
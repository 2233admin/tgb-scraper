from pathlib import Path

import pyarrow.parquet as pq

root = Path(__file__).parent
files = sorted((root / "data" / "prepared").rglob("*.parquet"))
print("文件", len(files))
t = pq.ParquetFile(files[-1]).read()
c = t.to_pydict()
print("行", t.num_rows, "列", t.schema.names)
for i in range(min(2, t.num_rows)):
    r = {k: c[k][i] for k in c}
    r["text"] = (r["text"] or "")[:70]
    print(r)
bad = sum(1 for x in c["text"] if len(x) < 8)
print("过短行", bad)
print("空标的行", sum(1 for x in c["assets"] if not x))
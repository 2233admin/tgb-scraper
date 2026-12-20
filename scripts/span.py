from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq

root = Path(__file__).parent.parent
import sys
base = sys.argv[1] if len(sys.argv) > 1 else "parquet"
files = sorted((root / "data" / base).rglob("*.parquet"))
months = Counter()
lo, hi = "9999", "0000"
rows = 0
for f in files:
    c = pq.ParquetFile(f).read().to_pydict()
    rows += len(c["code"])
    for d in c["created_at"]:
        if not d or len(d) < 10 or d[4] != "-" or d[7] != "-":
            months["unknown"] += 1
            continue
        months[d[:7]] += 1
        lo = min(lo, d[:10])
        hi = max(hi, d[:10])

print(f"文件 {len(files)}  行 {rows}")
print(f"时间跨度 {lo} → {hi}")
years = Counter()
for m, n in months.items():
    if m[:2] == "20":
        years[m[:4]] += n
print("按年:")
for y, n in sorted(years.items()):
    print(f"  {y}  {n}")
print("2026 按月:")
for m, n in sorted(months.items()):
    if m.startswith("2026"):
        print(f"  {m}  {n}")
print(f"  ...共 {len(months)} 个月/未知")
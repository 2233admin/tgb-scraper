"""只读盘点 douyin-search 快照：每文件行数与待回填空缺。用法：python -m social.inventory_douyin F:/projects/tgb-scraper/data"""
import sys
from pathlib import Path

import pyarrow.parquet as pq

FIELDS = ("create_time", "likes", "comments", "shares", "collects")

root = Path(sys.argv[1]) / "index" / "douyin-search"
files = sorted(root.rglob("*.parquet"))
print(f"{len(files)} 个快照文件")
total_rows = 0
total_missing = {c: 0 for c in FIELDS}
for path in files:
    table = pq.read_table(path)
    rows = table.to_pylist()
    missing = {c: sum(1 for r in rows if r.get(c) is None) for c in FIELDS}
    total_rows += len(rows)
    for c in FIELDS:
        total_missing[c] += missing[c]
    flag = "OK" if not any(missing.values()) else "缺 " + " ".join(f"{c}{n}" for c, n in missing.items() if n)
    print(f"{path.relative_to(root)} 行{len(rows)} {flag}")
print(f"合计行{total_rows} " + " ".join(f"{c}缺{n}" for c, n in total_missing.items()))

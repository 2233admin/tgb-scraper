"""按源×月体检语料，可选按配额采样。

python balance.py              看每个源的行数、空正文、无时间、月份分布
python balance.py --sample 500 按 board×月 上限 500 落 data/balanced
"""
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).parent.parent
SRC = ROOT / "data" / "parquet"
DST = ROOT / "data" / "balanced"

sample = 0
if "--sample" in sys.argv:
    sample = int(sys.argv[sys.argv.index("--sample") + 1])
news_only = "--news-only" in sys.argv
FORUM = {"bbs", "jinghua", "shenghuoba", "zongban"}

per = defaultdict(lambda: {"rows": 0, "empty": 0, "notime": 0, "months": Counter()})
kept = defaultdict(list)
files = sorted(SRC.rglob("*.parquet"))
for f in files:
    t = pq.ParquetFile(f).read().to_pydict()
    for i, b in enumerate(t["board"]):
        if news_only and b in FORUM:
            continue
        s = per[b]
        s["rows"] += 1
        text = t["text"][i] or ""
        ts = t["created_at"][i] or ""
        s["empty"] += not text.strip()
        m = ts[:7] if len(ts) >= 7 and ts[4] == "-" else "unknown"
        s["notime"] += m == "unknown"
        s["months"][m] += 1
        if sample and s["months"][m] <= sample:
            kept[(b, m)].append({k: t[k][i] for k in t})

print(f"{'源':24s} {'行':>7s} {'空正文':>7s} {'无时间':>7s}  最大月")
for b, s in sorted(per.items(), key=lambda kv: -kv[1]["rows"]):
    top = s["months"].most_common(1)[0]
    print(f"{b:24s} {s['rows']:7d} {s['empty']:7d} {s['notime']:7d}  {top[0]} {top[1]}")

if sample:
    DST.mkdir(parents=True, exist_ok=True)
    out = DST / f"part-{time.strftime('%Y%m%d-%H%M%S')}.parquet"
    rows = [r for v in kept.values() for r in v]
    pq.write_table(pa.Table.from_pylist(rows, schema=pq.ParquetFile(files[0]).schema_arrow),
                   out, compression="snappy")
    print(f"采样 {len(rows)} 行 -> {out}")
"""按个股聚合散户讨论热度与新闻提及。

python heat.py
读 data/parquet（论坛+新闻）与 data/index（平台指数），输出 data/heat.parquet
列 code/forum/news/likes/last_seen
"""
import glob
import re
from collections import defaultdict
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).parent.parent
CODE = re.compile(r"(?<!\d)(6\d{5}|0\d{5}|3\d{5})(?!\d)")
FORUM = {"bbs", "jinghua", "shenghuoba", "zongban"}

heat = defaultdict(lambda: {"forum": 0, "news": 0, "likes": 0, "last": ""})


def bump(code, field, likes, ts):
    h = heat[code]
    h[field] += 1
    h["likes"] += int(likes or 0)
    h["last"] = max(h["last"], ts or "")


for f in sorted((ROOT / "data" / "parquet").rglob("*.parquet")):
    t = pq.ParquetFile(f).read().to_pydict()
    n = len(t["code"])
    for i in range(n):
        blob = f"{t['title'][i] or ''} {t['text'][i] or ''}"
        ts = t["created_at"][i] or ""
        field = "forum" if t["board"][i] in FORUM else "news"
        for c in set(CODE.findall(blob)):
            bump(c, field, 0, ts)

for f in sorted(glob.glob(str(ROOT / "data" / "index" / "**" / "*.parquet"), recursive=True)):
    t = pq.ParquetFile(f).read().to_pydict()
    cols = set(t)
    n = len(next(iter(t.values())))
    for i in range(n):
        blob = " ".join(str(t[c][i]) for c in ("title", "text", "desc", "name")
                        if c in cols and t[c][i])
        ts = (t.get("taken_at") or [""] * n)[i] or ""
        likes = (t.get("likes") or t.get("hot_value") or [0] * n)[i] or 0
        for c in set(CODE.findall(blob)):
            bump(c, "news", likes, ts)

rows = [{"code": c, "forum": v["forum"], "news": v["news"],
         "likes": v["likes"], "last_seen": v["last"]} for c, v in heat.items()]
rows.sort(key=lambda r: -(r["forum"] + r["news"]))
out = ROOT / "data" / "heat.parquet"
pq.write_table(pa.Table.from_pylist(rows, schema=pa.schema([
    ("code", pa.string()), ("forum", pa.int64()), ("news", pa.int64()),
    ("likes", pa.int64()), ("last_seen", pa.string())])), out, compression="snappy")
print(f"{len(rows)} 个标的 -> {out}")
for r in rows[:10]:
    print(f"  {r['code']} 论坛 {r['forum']:5d} 新闻 {r['news']:4d} 赞 {r['likes']:7d} {r['last_seen']}")
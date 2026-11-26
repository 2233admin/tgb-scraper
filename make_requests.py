"""从 parquet 里抽 (帖子/新闻, 标的, 事件时间) 三元组 -> data/label_requests.json。

标的识别：正文/标题里的 6 位 A 股代码（6 开头沪，0/3 开头深），带交易所后缀。
"""
import json
import re
from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).parent
SRC = ROOT / "data" / "parquet"
OUT = ROOT / "data" / "label_requests.json"

CODE = re.compile(r"(?<!\d)(6\d{5}|0\d{5}|3\d{5})(?!\d)")
TS = re.compile(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})")


def suffix(code: str) -> str:
    return "sh" if code[0] == "6" else "sz"


reqs = []
seen = set()
files = sorted(SRC.rglob("*.parquet"))
for i, p in enumerate(files):
    t = pq.ParquetFile(p).read().to_pydict()
    for code_, title, text, ts in zip(t["code"], t["title"], t["text"], t["created_at"]):
        blob = f"{title} {text}"
        m = TS.search(ts or "")
        if not m:
            continue
        event_at = f"{m.group(1)} {m.group(2)}"
        for c in set(CODE.findall(blob)):
            key = (code_, c)
            if key in seen:
                continue
            seen.add(key)
            reqs.append({"code": code_, "floor": 1, "asset": f"{c}.{suffix(c)}",
                         "ts": event_at, "title": title[:80]})
    if (i + 1) % 500 == 0:
        print(f"  {i+1}/{len(files)} 文件, {len(reqs)} 条")

OUT.write_text(json.dumps(reqs, ensure_ascii=False), encoding="utf-8")
assets = Counter(r["asset"] for r in reqs)
print(f"{len(reqs)} 条请求, {len(assets)} 个标的 -> {OUT}")
print("标的 top10:", assets.most_common(10))
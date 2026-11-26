"""从 parquet 抽领域自适应语料 -> data/dapt/train.jsonl（{"text": ...}）。"""
import json
import random
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).parent
OUT = ROOT / "data" / "dapt"
N = 20000

random.seed(7)
docs = []
for board in ("board=news", "board=bbs"):
    for f in sorted((ROOT / "data" / "parquet" / board).rglob("*.parquet")):
        t = pq.ParquetFile(f).read().to_pydict()
        for title, text in zip(t["title"], t["text"]):
            body = (text or "").strip()
            if 80 <= len(body) <= 400:
                docs.append(f"{title.strip()} {body}")
        if len(docs) >= N * 3:
            break
random.shuffle(docs)
docs = docs[:N]
OUT.mkdir(parents=True, exist_ok=True)
with (OUT / "train.jsonl").open("w", encoding="utf-8") as fh:
    for d in docs:
        fh.write(json.dumps({"text": d}, ensure_ascii=False) + "\n")
print(len(docs), "篇 ->", OUT / "train.jsonl")
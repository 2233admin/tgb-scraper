"""给新闻集打弱标签：按 board 分组，规则只写这一处。

python label_news.py            # 读 data/balanced/part-news-*.parquet
输出 data/labels_news.parquet，列 code/board/label/strength
"""
import glob
from collections import Counter
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).parent.parent
STRONG = {"cn-csrc-news", "cn-pbc-news", "cn-mof-news", "cn-chinamoney",
          "cn-sse-announcements", "cn-szse-announcements", "cn-bjse-announcements",
          "oc-eastmoney-announcement", "cn-nbs-release", "cn-nbs-interpretation",
          "cn-gov-policy", "oc-gov-policy", "cn-qstheory-rss", "cn-popular",
          "cn-xinhua-rss", "cn-zgtj"}
NOISE = {"cn-bilibili-popular", "cn-v2ex-topics", "cn-thepaper-hot", "toutiao",
         "weibo", "cn-eastmoney-guba", "cn-jiuyangongshe", "cn-xueqiu-hot",
         "cn-kaipanla-news", "cn-10jqka-news"}


def label_of(board: str) -> tuple:
    if board in STRONG:
        return "强", 1.0
    if board in NOISE or board.startswith(("x-", "oc-")):
        return "弱", 0.2
    return "中", 0.6


files = sorted(glob.glob(str(ROOT / "data" / "balanced" / "part-news-*.parquet")))
if not files:
    raise SystemExit("没有新闻均衡集，先跑 python balance.py --news-only --sample 800")

rows = []
for f in files:
    t = pq.ParquetFile(f).read().to_pydict()
    for code, board in zip(t["code"], t["board"]):
        lab, strength = label_of(board)
        rows.append({"code": code, "board": board, "label": lab, "strength": strength})

out = ROOT / "data" / "labels_news.parquet"
pq.write_table(pa.Table.from_pylist(rows, schema=pa.schema([
    ("code", pa.string()), ("board", pa.string()),
    ("label", pa.string()), ("strength", pa.float64())])), out, compression="snappy")
print(f"{len(rows)} 行 -> {out}")
print(Counter(r["label"] for r in rows))
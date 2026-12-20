"""对 parquet 里的楼层正文做近重复去重，输出保留下来的行。"""
import sys
import time
from pathlib import Path

import pyarrow.parquet as pq
from rensa import RMinHashDeduplicator

root = Path(__file__).parent.parent
files = sorted((root / "data" / "parquet").rglob("*.parquet"))
if not files:
    raise SystemExit("没有 parquet 文件")

texts = []
for f in files:
    t = pq.ParquetFile(f).read()
    c = t.to_pydict()
    for i, txt in enumerate(c["text"]):
        if txt:
            texts.append((f"{c['code'][i]}#{c['floor'][i]}", txt))

print(f"非空楼层 {len(texts)}")
t0 = time.monotonic()
dd = RMinHashDeduplicator(threshold=0.8, num_perm=128, use_lsh=True)
keep = dd.add_pairs((k, v.split()) for k, v in texts)
el = time.monotonic() - t0
kept = sum(keep)
print(f"保留 {kept}  去掉 {len(texts) - kept}  耗时 {el:.2f}s")

if len(sys.argv) > 1 and sys.argv[1] == "--sample":
    removed = [k for k, kp in zip(texts, keep) if not kp][:5]
    print("被去掉的样例:", removed)
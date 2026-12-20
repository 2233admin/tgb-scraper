"""从已抓数据的外链域名里发现新候选源，喂给 hunt.py。

python expand.py            # 写 data/expand_candidates.json
输出按出现次数排序的域名，排除 sources.json 里已有的 host
"""
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

import pyarrow.parquet as pq

ROOT = Path(__file__).parent.parent
srcs = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))["sources"]
known = set()
for s in srcs:
    u = s.get("config", {}).get("url") or s.get("config", {}).get("feedUrl") or ""
    if u:
        known.add(urlparse(u).netloc.lower())

hosts = Counter()
for f in sorted((ROOT / "data" / "parquet").rglob("*.parquet")):
    t = pq.ParquetFile(f).read().to_pydict()
    for u in t.get("url", []):
        if not u:
            continue
        h = urlparse(u).netloc.lower()
        if h and h not in known and not h.startswith(("www.", "m.")):
            hosts[h] += 1

cands = [{"id": f"auto-{h.replace('.', '-')}", "name": h, "url": f"https://{h}/",
          "tags": ["中文", "自动发现"]} for h, _ in hosts.most_common(40)]
out = ROOT / "data" / "expand_candidates.json"
out.write_text(json.dumps(cands, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"{len(hosts)} 个新域名, 前 40 写入 {out}")
for h, n in hosts.most_common(15):
    print(f"  {n:6d}  {h}")
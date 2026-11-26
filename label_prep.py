"""从 prepared 里挑出带标的、且在交易时段的行，导出待打标签清单。"""
import json
import sys
from pathlib import Path

import pyarrow.parquet as pq

root = Path(__file__).parent
files = sorted((root / "data" / "prepared").rglob("*.parquet"))
limit = int(sys.argv[1]) if len(sys.argv) > 1 else 20

out = []
for f in files:
    c = pq.ParquetFile(f).read().to_pydict()
    for i in range(len(c["code"])):
        assets = c["assets"][i]
        ts = c["created_at"][i]
        if not assets or not ts:
            continue
        if ts < "2026-01-01":
            continue
        hhmm = ts[11:16]
        if not ("09:30" <= hhmm <= "15:00"):
            continue
        for a in assets.split(","):
            out.append({"code": c["code"][i], "floor": c["floor"][i], "asset": a, "ts": ts})
            if len(out) >= limit:
                break
        if len(out) >= limit:
            break
    if len(out) >= limit:
        break

(root / "data" / "label_requests.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
print(f"{len(out)} 条待打标签 -> data/label_requests.json")
for r in out[:5]:
    print(" ", r)
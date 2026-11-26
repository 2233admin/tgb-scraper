import json
from pathlib import Path

from news import EXTRA, parse_opencli

srcs = {s["id"]: s for s in EXTRA}
for sid in ["oc-bloomberg-markets", "oc-hackernews-top"]:
    rows = parse_opencli(srcs[sid])
    print(sid, "->", len(rows))
    for r in rows[:2]:
        print("   ", r["code"], r["created_at"], r["title"][:40])
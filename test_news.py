import json
from pathlib import Path

import httpx

from news import parse_json, parse_rss

root = Path(__file__).parent
srcs = {s["id"]: s for s in json.loads((root / "sources.json").read_text(encoding="utf-8"))["sources"]}
client = httpx.Client(follow_redirects=True, timeout=25)
for sid in ["sina-finance-roll", "jin10-flash"]:
    rows = parse_json(srcs[sid], client)
    print(sid, len(rows), "首行时间:", rows[0]["created_at"] if rows else "-")
rows = parse_rss(srcs["rss-cnbc-top"], client)
print("rss-cnbc-top", len(rows), "首行时间:", rows[0]["created_at"] if rows else "-")
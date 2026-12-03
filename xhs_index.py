"""小红书热度：探索页笔记（标题 + 互动数），唯一分片原子发布到 parquet。"""
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq
from lxml import html as LH

ROOT = Path(__file__).parent
OUT = ROOT / "data" / "index" / "xiaohongshu"
SCHEMA = pa.schema([
    ("note_id", pa.string()), ("title", pa.string()),
    ("likes", pa.string()), ("taken_at", pa.string()),
])

sys.path.insert(0, str(ROOT))
from browser_fetch import fetch  # noqa: E402

html = fetch("https://www.xiaohongshu.com/explore", wait=3.5, domain="xiaohongshu.com")
doc = LH.fromstring(html)
now = time.strftime("%Y-%m-%d %H:%M")

rows = []
for a in doc.xpath('//a[contains(@href,"/explore/")]'):
    href = a.get("href") or ""
    m = re.search(r"/explore/([0-9a-z]+)", href)
    if not m:
        continue
    title = (a.text_content() or "").strip()
    if not title:
        continue
    like = a.xpath('.//*[contains(@class,"like") or contains(@class,"count")]')
    likes = (like[0].text_content() or "").strip() if like else ""
    rows.append({"note_id": m.group(1), "title": title[:120], "likes": likes, "taken_at": now})

seen = set()
uniq = []
for r in rows:
    if r["note_id"] not in seen:
        seen.add(r["note_id"])
        uniq.append(r)

if not uniq:
    raise SystemExit("没有笔记")

sub = OUT / time.strftime("%Y-%m-%d")
sub.mkdir(parents=True, exist_ok=True)
f = sub / f"part-{time.strftime('%H%M%S')}-{uuid4().hex}.parquet"
staged = f.with_suffix(".tmp")
try:
    pq.write_table(pa.Table.from_pylist(uniq, schema=SCHEMA), staged, compression="snappy")
    staged.replace(f)
finally:
    staged.unlink(missing_ok=True)
print(f"{len(uniq)} 条笔记 -> {f}")
for r in uniq[:5]:
    print(f"  {r['likes']:>8s}  {r['title'][:40]}")
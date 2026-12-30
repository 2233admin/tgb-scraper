"""公告 PDF 正文抽取：巨潮的 PDF -> pagesift -> 同一套 schema（source=pdf）。

增量：data/pdf_state.db 记已发布正文的 code，重跑跳过；写入失败不记完成。
"""
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq

from nmd_runtime.scrape import SCHEMA

ROOT = Path(__file__).parent.parent
OUT = ROOT / "data" / "parquet" / "board=news"
STATE = ROOT / "data" / "pdf_state.db"
BOARDS = {
    "cn-sse-announcements",
    "cn-szse-announcements",
    "cn-bjse-announcements",
    "cn-cninfo-latest",
    "oc-eastmoney-announcement",
}
_MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])")


def _month_bucket(created_at: str | None) -> str:
    if isinstance(created_at, str):
        m = _MONTH_RE.match(created_at.strip())
        if m:
            return f"{m.group(1)}-{m.group(2)}"
    return "unknown"


limit = int(sys.argv[1]) if len(sys.argv) > 1 else 10

db = sqlite3.connect(STATE, timeout=30)
db.execute("CREATE TABLE IF NOT EXISTS done(code TEXT PRIMARY KEY)")
done = {c for (c,) in db.execute("SELECT code FROM done")}

seen = set()
tasks = []
for f in sorted((ROOT / "data" / "parquet").rglob("*.parquet")):
    c = pq.ParquetFile(f).read().to_pydict()
    created_col = c.get("created_at") or [""] * len(c["code"])
    uid_col = c.get("uid") or [""] * len(c["code"])
    for i in range(len(c["code"])):
        code, board, url = c["code"][i], c["board"][i], c["url"][i]
        if (board in BOARDS and code not in done and code not in seen
                and (url or "").lower().endswith(".pdf")):
            seen.add(code)
            tasks.append((code, board, c["title"][i], url, created_col[i] or "", uid_col[i] or ""))
            if len(tasks) >= limit:
                break
    if len(tasks) >= limit:
        break

print(f"待抽 {len(tasks)} 个 PDF")
rows = []
for code, board, title, url, created_at, uid in tasks:
    t0 = time.monotonic()
    p = subprocess.run(["pagesift", "scrape", url, "--format", "md"],
                       capture_output=True, timeout=180)
    if p.returncode != 0 or len(p.stdout) < 200:
        print(f"  fail {code} {p.returncode}")
        continue
    text = p.stdout.decode("utf-8", "replace")
    rows.append({"code": code, "url": url, "board": board, "title": title,
                 "floor": 1, "uid": uid, "author": "", "created_at": created_at,
                 "text": text, "n_img": 0, "source": "pdf"})
    print(f"  ok {code} {len(text)//1024}KiB {time.monotonic()-t0:.1f}s")

if rows:
    buckets: dict[str, list[dict]] = {}
    for row in rows:
        buckets.setdefault(_month_bucket(row["created_at"]), []).append(row)
    written = []
    for month, bucket in sorted(buckets.items()):
        sub = OUT / month
        sub.mkdir(parents=True, exist_ok=True)
        p = sub / f"part-{time.strftime('%Y%m%d-%H%M%S')}-{uuid4().hex}-pdf.parquet"
        staged = p.with_suffix(".tmp")
        try:
            pq.write_table(pa.Table.from_pylist(bucket, schema=SCHEMA), staged, compression="snappy")
            staged.replace(p)
        finally:
            staged.unlink(missing_ok=True)
        written.append(p.name)
    db.executemany("INSERT OR IGNORE INTO done VALUES (?)", [(r["code"],) for r in rows])
    db.commit()
    print(f"{len(rows)} 个 PDF 正文 -> {', '.join(written)}")

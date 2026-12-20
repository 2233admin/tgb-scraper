"""Store Xiaohongshu Explore snapshots from OpenCLI."""
import json
import re
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from nmd_runtime.opencli_run import run as run_opencli

ROOT = Path(__file__).parent.parent
OUT = ROOT / "data" / "index" / "xiaohongshu"
SCHEMA = pa.schema([
    ("note_id", pa.string()), ("title", pa.string()),
    ("likes", pa.string()), ("taken_at", pa.string()),
])

def snapshot_rows(payload, taken_at):
    if not isinstance(payload, dict) or payload.get("ok") is not True or not isinstance(payload.get("data"), list):
        raise ValueError("OpenCLI 未返回笔记列表")
    seen = set()
    for item in payload["data"]:
        if not isinstance(item, dict):
            continue
        note_id, title = item.get("id"), item.get("title")
        if (not isinstance(note_id, str) or not re.fullmatch(r"[0-9a-f]{24}", note_id)
                or not isinstance(title, str) or not title.strip() or note_id in seen):
            continue
        seen.add(note_id)
        likes = item.get("likes")
        yield {"note_id": note_id, "title": title.strip()[:120],
               "likes": str(likes) if likes is not None else "", "taken_at": taken_at}


def main():
    p = run_opencli(["xiaohongshu", "feed", "--limit", "30",
                      "--window", "background", "--site-session", "ephemeral", "-f", "json"],
                     timeout=90)
    if p.returncode:
        detail = (p.stderr or b"").strip() or (p.stdout or b"").strip()
        raise SystemExit(f"OpenCLI 退出码 {p.returncode}：{detail.decode('utf-8', 'replace')[:500] or '无错误输出'}")
    stamp = time.localtime()
    rows = list(snapshot_rows(json.loads(p.stdout), time.strftime("%Y-%m-%d %H:%M", stamp)))
    if not rows:
        raise SystemExit("OpenCLI 没有返回可保存的笔记")
    sub = OUT / time.strftime("%Y-%m-%d", stamp)
    sub.mkdir(parents=True, exist_ok=True)
    file = sub / f"part-{time.strftime('%H%M%S', stamp)}.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), file, compression="snappy")
    print(f"{len(rows)} 条笔记 -> {file}")


if __name__ == "__main__":
    main()
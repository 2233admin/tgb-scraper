"""预处理：清洗正文、抽标的、过滤垃圾，输出可直接训练的 parquet。

增量：已处理过的源文件（路径+mtime+size）和已输出的观察都记在
data/prep_state.db，重跑只处理新增/变更的文件，追加 part 文件，不重建。
"""
import hashlib
import json
import re
import sqlite3
import time
from collections import Counter
from pathlib import Path
from uuid import uuid4

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).parent
SRC = ROOT / "data" / "parquet"
DST = ROOT / "data" / "prepared"
STATE = ROOT / "data" / "prep_state.db"

SCHEMA = pa.schema([
    ("code", pa.string()), ("floor", pa.int32()),
    ("board", pa.string()), ("source", pa.string()),
    ("title", pa.string()), ("created_at", pa.string()),
    ("text", pa.string()), ("n_chars", pa.int32()),
    ("assets", pa.string()), ("n_img", pa.int32()),
])

CODE = re.compile(r"(?<!\d)(?:SH|SZ|BJ)?(\d{6})(?!\d)")
HK = re.compile(r"(?<!\d)(\d{4,5})\.HK", re.I)
URL = re.compile(r"https?://\S+|www\.\S+")
AT = re.compile(r"@[\w\u4e00-\u9fa5-]{2,20}")
FACE = re.compile(r"\[[^\]]{1,6}\]")
WS = re.compile(r"\s+")
AD = ("加群", "带盘", "荐股", "牛股", "涨停板战法", "付费", "微信", "QQ群", "私聊")


def norm_assets(text: str) -> str:
    out = []
    for m in CODE.finditer(text):
        c = m.group(1)
        if c[:2] in ("60", "68", "00", "30", "88", "43", "83", "87") and c not in out:
            out.append(c)
    for m in HK.finditer(text):
        h = f"HK{m.group(1)}"
        if h not in out:
            out.append(h)
    return ",".join(out[:8])


def clean(text: str) -> str:
    t = URL.sub(" ", text or "")
    t = AT.sub(" ", t)
    t = FACE.sub(" ", t)
    return WS.sub(" ", t).strip()


def keep(title: str, text: str) -> bool:
    if len(text) < 8 or not re.search(r"[\u4e00-\u9fa5A-Za-z]", text):
        return False
    low = title + text
    return not (sum(1 for w in AD if w in low) >= 2 and len(text) < 120)


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--paths", help="只处理这个清单里的文件（相对 data/parquet，一行一个）")
    ap.add_argument("--dump-paths", help="把待处理清单写到这个文件后退出")
    ap.add_argument("--force", action="store_true", help="忽略 files 表，重跑清单里的文件")
    a = ap.parse_args()

    db = sqlite3.connect(STATE, timeout=30)
    db.execute("CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime REAL, size INT)")
    db.execute("CREATE TABLE IF NOT EXISTS seen(code TEXT PRIMARY KEY)")
    done = {p: (m, s) for p, m, s in db.execute("SELECT path, mtime, size FROM files")}
    seen = {c for (c,) in db.execute("SELECT code FROM seen")}

    todo = []
    for f in sorted(SRC.rglob("*.parquet")):
        st = f.stat()
        if a.force or done.get(str(f)) != (st.st_mtime, st.st_size):
            todo.append(f)
    if a.dump_paths:
        Path(a.dump_paths).write_text("\n".join(str(f) for f in todo) + "\n", encoding="utf-8")
        print(f"{len(todo)} 个待处理文件 -> {a.dump_paths}")
        return
    if a.paths:
        want = {x.strip() for x in Path(a.paths).read_text(encoding="utf-8").splitlines() if x.strip()}
        todo = [f for f in todo if str(f) in want]
    print(f"源文件 {len(done)} 已处理，本轮 {len(todo)}")

    rows = []
    checkpoints = []
    for f in todo:
        with pq.ParquetFile(f) as part:
            c = part.read().to_pydict()
        src = c.get("source") or ["-"] * len(c["code"])
        urls = c.get("url") if f.is_relative_to(SRC / "board=news") else None
        for i in range(len(c["code"])):
            code = c["code"][i]
            floor = c["floor"][i] if "floor" in c else 1
            key = f"{code}#{floor}"
            checkpoint = code
            if urls and urls[i]:
                # A retained raw news revision may still carry its legacy URL-only code.
                fields = (c["board"][i], src[i], urls[i], c["title"][i], c["text"][i], c["created_at"][i])
                payload = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
                key = checkpoint = "news:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
            if key in seen:
                continue
            text = clean(c["text"][i])
            title = (c["title"][i] or "").strip()
            if not keep(title, text):
                continue
            ts = c["created_at"][i] or ""
            rows.append({
                "code": code, "floor": floor, "board": c["board"][i], "source": src[i],
                "title": title, "created_at": ts, "text": text,
                "n_chars": len(text), "assets": norm_assets(title + " " + text),
                "n_img": c["n_img"][i] if "n_img" in c else 0,
            })
            seen.add(key)
            checkpoints.append((checkpoint,))
        st = f.stat()
        db.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?)", (str(f), st.st_mtime, st.st_size))

    if not rows:
        db.commit()
        print("没有新数据")
        return

    by_month = {}
    for r in rows:
        m = (r["created_at"] or "")[:7]
        by_month.setdefault(m if re.fullmatch(r"\d{4}-\d{2}", m or "") else "unknown", []).append(r)
    for m, rs in by_month.items():
        sub = DST / m
        sub.mkdir(parents=True, exist_ok=True)
        p = sub / f"part-{time.strftime('%Y%m%d-%H%M%S')}-{uuid4().hex}.parquet"
        pq.write_table(pa.Table.from_pylist(rs, schema=SCHEMA), p, compression="snappy")
    db.executemany("INSERT OR IGNORE INTO seen VALUES (?)", checkpoints)
    db.commit()

    print(f"新增 {len(rows)} 行，{len(by_month)} 个月分区")
    print("来源分布:", Counter(r["source"] for r in rows).most_common(6))


if __name__ == "__main__":
    main()
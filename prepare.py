"""预处理：清洗正文、抽标的、过滤垃圾，输出可直接训练的 parquet。

增量：在 data/prep_state.db 记录处理过的文件和已写出的观察键。
重跑只处理新增或变更的文件，追加 part，不重建历史。
"""
import json
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing
from hashlib import sha256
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
    ("url", pa.string()), ("content_sha256", pa.string()),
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


def digest(fields) -> str:
    payload = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
    return sha256(payload.encode("utf-8")).hexdigest()


def publish(month: str, rows: list) -> None:
    sub = DST / month
    sub.mkdir(parents=True, exist_ok=True)
    path = sub / f"part-{time.strftime('%Y%m%d-%H%M%S')}-{uuid4().hex}.parquet"
    staged = path.with_suffix(".tmp")
    try:
        pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), staged, compression="snappy")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--paths", help="只处理这个清单里的文件（相对 data/parquet，一行一个）")
    ap.add_argument("--dump-paths", help="把待处理清单写到这个文件后退出")
    ap.add_argument("--force", action="store_true", help="忽略 files 表，重跑清单里的文件")
    a = ap.parse_args()

    with closing(sqlite3.connect(STATE, timeout=30)) as db, db:
        prepare_files(a, db)


def prepare_files(a, db: sqlite3.Connection) -> None:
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
    new_keys = []
    for f in todo:
        is_news = f.relative_to(SRC).parts[0] == "board=news"
        with pq.ParquetFile(f) as part:
            raw_rows = part.read().to_pylist()
        for raw in raw_rows:
            code, floor = raw["code"], raw.get("floor", 1)
            board = raw["board"]
            source = raw.get("source", None if is_news else "-")
            title = (raw["title"] or "").strip()
            raw_text = raw["text"] or ""
            ts = raw.get("created_at")
            url = content_sha = None
            if is_news:
                url = raw.get("url")
                content_sha = digest((" ".join(title.split()), " ".join(raw_text.split())))
                origin = (board, source, url, ts, content_sha)
                if not url or not url.strip():
                    origin += (code, floor)
                key = "news:" + digest(origin)
            else:
                key = f"{code}#{floor}"
                ts = ts or ""
            if key in seen:
                continue
            text = clean(raw_text)
            if not keep(title, text):
                continue
            rows.append({
                "code": code, "floor": floor, "board": board, "source": source,
                "title": title, "created_at": ts, "text": text,
                "n_chars": len(text), "assets": norm_assets(title + " " + text),
                "n_img": raw.get("n_img", 0), "url": url, "content_sha256": content_sha,
            })
            seen.add(key)
            new_keys.append((key,))
        st = f.stat()
        db.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?)", (str(f), st.st_mtime, st.st_size))

    if not rows:
        print("没有新数据")
        return

    by_month = {}
    for r in rows:
        m = (r["created_at"] or "")[:7]
        by_month.setdefault(m if re.fullmatch(r"\d{4}-\d{2}", m or "") else "unknown", []).append(r)
    for m, rs in by_month.items():
        publish(m, rs)
    db.executemany("INSERT OR IGNORE INTO seen VALUES (?)", new_keys)

    print(f"新增 {len(rows)} 行，{len(by_month)} 个月分区")
    print("来源分布:", Counter(r["source"] for r in rows).most_common(6))


if __name__ == "__main__":
    main()
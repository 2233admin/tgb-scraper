"""预处理：清洗正文、抽标的、过滤垃圾，输出可直接训练的 parquet。

增量：SQLite 记录处理过的文件；已确认全文的 Parquet 分片保存样本和出处。
普通分片只追加；迟到的相同全文更新已存在样本的出处，不重建历史。
"""
import json
import re
import sqlite3
import time
import uuid
from collections import Counter
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).parent.parent
SRC = ROOT / "data" / "parquet"
CNINFO = ROOT / "data" / "staging" / "cninfo"
DST = ROOT / "data" / "prepared"
STATE = ROOT / "data" / "prep_state.db"
CNINFO_LISTINGS = {
    "cn-sse-announcements",
    "cn-szse-announcements",
    "cn-bjse-announcements",
    "cn-cninfo-latest",
}
CNINFO_BOARDS = CNINFO_LISTINGS | {"cn-cninfo-announcement", "oc-eastmoney-announcement"}
CNINFO_PDF_URL = re.compile(
    r"^https?://static\.cninfo\.com\.cn/finalpage/(\d{4}-\d{2}-\d{2})/(\d+)\.pdf$",
    re.IGNORECASE,
)


def canonical_cninfo_id(raw: dict) -> str | None:
    """Extract scheme-normalized CNINFO announcement ID from URL or numeric PDF code."""
    url = (raw.get("url") or "").strip()
    if match := CNINFO_PDF_URL.fullmatch(url):
        return match.group(2)
    code = str(raw.get("code") or "").strip()
    if code.isdigit() and raw.get("source") == "pdf":
        return code
    return None

SCHEMA = pa.schema([
    ("code", pa.string()), ("floor", pa.int32()),
    ("board", pa.string()), ("source", pa.string()),
    ("title", pa.string()), ("created_at", pa.string()),
    ("text", pa.string()), ("n_chars", pa.int32()),
    ("assets", pa.string()), ("n_img", pa.int32()),
    ("url", pa.string()), ("content_sha256", pa.string()),
])
COMPLETE_SCHEMA = pa.schema([
    *SCHEMA,
    ("sample_id", pa.string()),
    ("source_observations", pa.list_(pa.struct([
        ("board", pa.string()), ("source", pa.string()), ("url", pa.string()),
        ("created_at", pa.string()), ("observation_key", pa.string()),
    ]))),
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


def by_month(rows: list) -> dict:
    parts = {}
    for row in rows:
        month = (row["created_at"] or "")[:7]
        parts.setdefault(month if re.fullmatch(r"\d{4}-\d{2}", month) else "unknown", []).append(row)
    return parts


def part_path(month: str, prefix: str) -> Path:
    return DST / month / f"{prefix}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex}.parquet"


HEX64 = re.compile(r"[0-9a-f]{64}")


def validate_rows(rows: list, schema: pa.Schema, path: Path) -> None:
    """出口统一校验：写盘前断言每行符合目标 schema，只报错不清洗。"""
    complete = schema.names == COMPLETE_SCHEMA.names
    for i, row in enumerate(rows):
        missing = [name for name in schema.names if name not in row]
        if missing:
            raise ValueError(f"{path}: 第 {i} 行缺字段 {missing}")
        if not (isinstance(row["title"], str) and isinstance(row["text"], str) and row["text"].strip()):
            raise ValueError(f"{path}: 第 {i} 行标题或正文为空")
        if row["n_chars"] != len(row["text"]):
            raise ValueError(f"{path}: 第 {i} 行 n_chars 与正文长度不一致")
        if not isinstance(row.get("n_img"), int) or row["n_img"] < 0:
            raise ValueError(f"{path}: 第 {i} 行 n_img 非法")
        sha = row.get("content_sha256")
        if sha is not None and not (isinstance(sha, str) and HEX64.fullmatch(sha)):
            raise ValueError(f"{path}: 第 {i} 行 content_sha256 非法")
        for key in ("code", "floor", "board"):
            if row.get(key) in (None, ""):
                raise ValueError(f"{path}: 第 {i} 行 {key} 为空")
        if complete:
            if not row.get("sample_id"):
                raise ValueError(f"{path}: 第 {i} 行缺 sample_id")
            obs = row.get("source_observations")
            if not isinstance(obs, list) or any(
                not isinstance(o, dict) or not o.get("observation_key") for o in obs
            ):
                raise ValueError(f"{path}: 第 {i} 行 source_observations 非法")


def publish(path: Path, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_suffix(".tmp")
    try:
        schema = COMPLETE_SCHEMA if path.name.startswith("part-complete-") else SCHEMA
        validate_rows(rows, schema, path)
        pq.write_table(pa.Table.from_pylist(rows, schema=schema), staged, compression="snappy")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def canonical_body(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def add_complete_observation(pending: dict, row: dict) -> None:
    sample = row["content_sha256"]
    observation = {key: row[key] for key in ("board", "source", "url", "created_at")}
    observation["observation_key"] = "news:" + digest((*observation.values(), sample))
    if sample not in pending:
        pending[sample] = dict(row, sample_id=sample, source_observations={})
    pending[sample]["source_observations"].setdefault(observation["observation_key"], observation)


def publish_complete(pending: dict) -> tuple[int, int]:
    if not pending:
        return 0, 0
    added_observations = 0
    # Existing output is authoritative even if its SQLite checkpoint did not commit.
    for path in sorted(DST.rglob("part-complete-*.parquet")):
        if not pending:
            break
        with pq.ParquetFile(path) as part:
            ids = set(part.read(columns=["sample_id"]).column(0).to_pylist())
            if not ids.intersection(pending):
                continue
            records = part.read().to_pylist()
        changed = False
        for record in records:
            update = pending.pop(record["sample_id"], None)
            if update is None:
                continue
            stored = record["source_observations"]
            seen = {o["observation_key"] for o in stored}
            new = [o for key, o in update["source_observations"].items() if key not in seen]
            if new:
                stored.extend(new)
                added_observations += len(new)
                changed = True
        if changed:
            publish(path, records)
    for row in pending.values():
        row["source_observations"] = list(row["source_observations"].values())
    for month, rows in by_month(list(pending.values())).items():
        publish(part_path(month, "part-complete"), rows)
    return len(pending), added_observations + sum(len(r["source_observations"]) for r in pending.values())


def selected_files(manifest: Path, src: Path, cninfo: Path) -> list[Path]:
    files = set()
    for line_number, line in enumerate(manifest.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            path = Path(line.strip())
            roots = (src, cninfo) if path.is_absolute() else (src,)
            path = (src / path).resolve(strict=True)
            if not any(path.is_relative_to(root) for root in roots):
                raise ValueError("路径不在允许的输入根目录内")
            if path.suffix.lower() != ".parquet" or not path.is_file():
                raise ValueError("不是 Parquet 文件")
            with pq.ParquetFile(path):
                pass
        except (OSError, ValueError, RuntimeError) as exc:
            raise ValueError(f"{manifest}:{line_number}: 「{line}」: {exc}") from exc
        files.add(path)
    return sorted(files)


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--paths", help="一行一个文件：相对 data/parquet，或两个输入根内的绝对路径")
    ap.add_argument("--dump-paths", help="把待处理清单写到这个文件后退出")
    ap.add_argument("--force", action="store_true", help="忽略 files 表，重跑清单里的文件")
    a = ap.parse_args()
    src, cninfo = SRC.resolve(), CNINFO.resolve()
    try:
        files = selected_files(Path(a.paths), src, cninfo) if a.paths else sorted({
            path for root in (src, cninfo) if root.is_dir() for f in root.rglob("*.parquet")
            if f.is_file() and (path := f.resolve()).is_relative_to(root)
        })
    except (OSError, ValueError) as exc:
        ap.error(str(exc))

    with closing(sqlite3.connect(STATE, timeout=30)) as db, db:
        prepare_files(a, db, files, src, cninfo)


def prepare_files(a, db: sqlite3.Connection, files: list[Path], src: Path, cninfo: Path) -> None:
    db.execute("BEGIN IMMEDIATE")
    db.execute("CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime REAL, size INT)")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name = 'seen_rows'").fetchone():
        db.execute("CREATE TABLE seen_rows(code TEXT, floor INT, PRIMARY KEY(code, floor))")
        # The old checkpoint lost the floor; recover exact keys from published output.
        for f in DST.rglob("*.parquet"):
            with pq.ParquetFile(f) as parquet:
                for batch in parquet.iter_batches(columns=["code", "floor"]):
                    db.executemany(
                        "INSERT OR IGNORE INTO seen_rows VALUES (?, ?)",
                        zip(batch.column(0).to_pylist(), batch.column(1).to_pylist()),
                    )
    # Legacy bare codes cannot identify a news revision.
    db.execute("CREATE TABLE IF NOT EXISTS seen(code TEXT PRIMARY KEY)")
    done = {p: (m, s) for p, m, s in db.execute("SELECT path, mtime, size FROM files")}
    seen = set(db.execute("SELECT code, floor FROM seen_rows"))
    seen_news = {code for (code,) in db.execute("SELECT code FROM seen WHERE code GLOB 'news:*'")}

    todo = []
    for f in files:
        st = f.stat()
        checkpoint = (str(f), st.st_mtime, st.st_size)
        if a.force or done.get(checkpoint[0]) != checkpoint[1:]:
            todo.append((f, checkpoint))
    todo.sort(
        key=lambda entry: (
            0 if entry[0].is_relative_to(cninfo)
            else 1 if entry[0].name.endswith("-pdf.parquet")
            else 2,
            str(entry[0]),
        )
    )
    if a.dump_paths:
        Path(a.dump_paths).write_text("\n".join(str(f) for f, _ in todo) + "\n", encoding="utf-8")
        print(f"{len(todo)} 个待处理文件 -> {a.dump_paths}")
        db.rollback()
        return
    print(f"源文件 {len(done)} 已处理，本轮 {len(todo)}")
    if not todo:
        print("文件未变化，跳过" if files else "没有选中的输入文件")
        return

    rows = []
    complete = {}
    new_rows = []
    new_news = []
    for f, _ in todo:
        is_cninfo_pdf = f.is_relative_to(cninfo)
        is_news = f.is_relative_to(src / "board=news")
        with pq.ParquetFile(f) as part:
            raw_rows = part.read().to_pylist()
        for raw in raw_rows:
            code, floor = raw["code"], raw.get("floor", 1)
            board = raw["board"]
            source = raw.get("source", None if is_news else "-")
            is_pdf_fulltext = is_cninfo_pdf or (source == "pdf" and board in CNINFO_BOARDS)
            if not is_pdf_fulltext and board in CNINFO_LISTINGS:
                continue
            location = (code, floor)
            canon_id = canonical_cninfo_id(raw) if (is_pdf_fulltext or board in CNINFO_BOARDS) else None
            canon_key = (f"cninfo:{canon_id}", floor) if canon_id else None
            if canon_key and canon_key in seen:
                continue
            if not is_news and location in seen:
                continue
            title = (raw["title"] or "").strip()
            raw_text = raw["text"] or ""
            ts = raw.get("created_at")
            url = raw.get("url") if (is_news or is_pdf_fulltext) else None
            full = (
                is_news and not is_pdf_fulltext and raw.get("body_complete") is True and title and raw_text.strip()
                and all(isinstance(v, str) and v.strip() for v in (board, source, url))
            )
            text = canonical_body(raw_text) if full else raw_text
            content_sha = None
            observation = None
            if full:
                content_sha = digest((canonical_body(title), text))
            elif is_pdf_fulltext:
                ts = ts or ""
                content_sha = digest((" ".join(title.split()), " ".join(raw_text.split())))
                if is_news:
                    origin = (board, source, url, ts, content_sha)
                    if not url or not url.strip():
                        origin += location
                    observation = "news:" + digest(origin)
                    if observation in seen_news:
                        continue
            elif is_news:
                content_sha = digest((" ".join(title.split()), " ".join(raw_text.split())))
                origin = (board, source, url, ts, content_sha)
                if not url or not url.strip():
                    origin += location
                observation = "news:" + digest(origin)
                if observation in seen_news:
                    continue
            else:
                ts = ts or ""
            if not full:
                text = clean(raw_text)
            if not keep(title, text):
                continue
            uid = str(raw.get("uid") or "").strip()
            assets_text = f"{title} {uid} {text}" if (is_pdf_fulltext and uid) else (title + " " + text)
            prepared = {
                "code": code, "floor": floor, "board": board, "source": source,
                "title": title, "created_at": ts, "text": text,
                "n_chars": len(text), "assets": norm_assets(assets_text),
                "n_img": raw.get("n_img", 0), "url": url, "content_sha256": content_sha,
            }
            if full:
                add_complete_observation(complete, prepared)
                continue
            rows.append(prepared)
            if is_pdf_fulltext:
                if canon_key:
                    seen.add(canon_key)
                    new_rows.append(canon_key)
                seen.add(location)
                new_rows.append(location)
                if observation is not None:
                    seen_news.add(observation)
                    new_news.append((observation,))
            elif is_news:
                seen_news.add(observation)
                new_news.append((observation,))
            else:
                seen.add(location)
                new_rows.append(location)

    new_samples, new_observations = publish_complete(complete)

    parts = by_month(rows)
    for month, rs in parts.items():
        publish(part_path(month, "part"), rs)
    db.executemany("INSERT OR IGNORE INTO seen_rows VALUES (?, ?)", new_rows)
    db.executemany("INSERT OR IGNORE INTO seen VALUES (?)", new_news)
    db.executemany("INSERT OR REPLACE INTO files VALUES (?, ?, ?)", (entry for _, entry in todo))
    if not rows and not new_observations:
        print("没有新数据")
        return

    print(f"新增普通行 {len(rows)}（{len(parts)} 个月分区），完整样本 {new_samples}，出处 {new_observations}")
    print("来源分布:", Counter(r["source"] for r in rows).most_common(6))


if __name__ == "__main__":
    main()
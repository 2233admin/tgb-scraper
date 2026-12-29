"""Collect one complete batch of Douyin video search results via Kaze."""
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryFile
from time import monotonic

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).parent.parent
OUT = ROOT / "data" / "index" / "douyin-search"
STAGING = ROOT / "data" / "staging" / "douyin-search"
BATCH_TIMEOUT = 9 * 60

SCHEMA = pa.schema([
    ("keyword", pa.string()), ("rank", pa.int32()), ("desc", pa.string()),
    ("author", pa.string()), ("likes", pa.int64()), ("comments", pa.int64()),
    ("shares", pa.int64()), ("url", pa.string()), ("taken_at", pa.string()),
    ("create_time", pa.string()), ("collects", pa.int64()),
])

DEFAULT = ["股市", "A股", "涨停", "跌停", "复盘", "游资", "财报", "降准", "降息",
           "美联储", "黄金", "原油", "人民币", "楼市", "半导体", "人工智能",
           "机器人", "新能源车", "光伏", "医药", "关税", "北向资金", "可转债",
           "美股", "港股", "比特币", "证监会", "IPO", "基金", "ETF"]


def search_rows(keyword, values, taken_at):
    if not isinstance(values, list) or not 1 <= len(values) <= 20:
        raise ValueError("invalid result card count")
    rows = []
    urls = set()
    previous = 0
    for item in values:
        if not isinstance(item, dict):
            raise ValueError("invalid result card")
        url, desc, likes = item.get("url"), item.get("desc"), item.get("likes")
        rank = item.get("rank")
        author = item.get("author", "")
        if (not isinstance(url, str) or not re.fullmatch(r"https://www\.douyin\.com/video/\d+", url)
                or url in urls or not isinstance(desc, str) or not desc.strip()
                or type(likes) is not int or not 0 <= likes <= 2**53 - 1
                or not isinstance(author, str) or type(rank) is not int or not previous < rank <= 20):
            raise ValueError("invalid result card: URL, description, engagement, or rank")
        previous = rank
        urls.add(url)
        rows.append({"keyword": keyword, "rank": rank, "desc": desc.strip()[:500], "author": author,
                     "likes": likes, "url": url, "taken_at": taken_at})
    return rows


def capture(keywords, taken_at):
    states = {keyword: {"state": "unreported"} for keyword in keywords}
    rows = []
    errors = []
    rc = None
    with TemporaryFile() as events, TemporaryFile() as stderr:
        try:
            rc = subprocess.run(
                [
                    "node",
                    str(
                        ROOT / "scripts" / "dy_search_kaze.cjs"
                        if (ROOT / "scripts" / "dy_search_kaze.cjs").exists()
                        else ROOT / "dy_search_kaze.cjs"
                    ),
                    str((BATCH_TIMEOUT - 15) * 1000),
                    json.dumps(keywords),
                ],
                stdout=events, stderr=stderr, timeout=BATCH_TIMEOUT - 10,
            ).returncode
        except subprocess.TimeoutExpired:
            errors.append("Kaze batch timeout")
        except OSError as exc:
            errors.append(f"cannot launch Kaze adapter: {exc}")
        events.seek(0)
        for i, line in enumerate(events):
            if i >= len(keywords):
                errors.append("unexpected extra Kaze result")
                break
            keyword = keywords[i]
            try:
                if not line.endswith(b"\n"):
                    raise ValueError("truncated Kaze result")
                result = json.loads(line)
                if not isinstance(result, dict) or result.get("keyword") != keyword:
                    raise ValueError("unexpected Kaze result keyword")
                state = result.get("state")
                if state == "results":
                    cards = search_rows(keyword, result.get("rows"), taken_at)
                    omitted = result.get("without_caption", [])
                    if not isinstance(omitted, list) or any(type(rank) is not int for rank in omitted):
                        raise ValueError("invalid omitted ranks")
                    ranks = sorted([row["rank"] for row in cards] + omitted)
                    if len(ranks) > 20 or ranks != list(range(1, len(ranks) + 1)):
                        raise ValueError("incomplete or duplicate card ranks")
                    states[keyword] = {"state": state, "rows": len(cards), "without_caption": omitted}
                    rows.extend(cards)
                elif state == "empty" and "rows" not in result:
                    states[keyword] = {"state": state, "rows": 0}
                elif state in ("blocked", "failed"):
                    reason = str(result.get("reason") or "no cause reported")[:400]
                    states[keyword] = {"state": state, "reason": reason}
                    errors.append(f"{keyword}: {state}: {reason}")
                    break
                else:
                    raise ValueError("unrecognized Kaze result state")
            except ValueError as exc:
                states[keyword] = {"state": "failed", "reason": str(exc)[:400]}
                errors.append(f"{keyword}: {exc}")
                break
        if rc not in (0, None) and not errors:
            stderr.seek(0)
            detail = stderr.read().decode("utf-8", "replace").strip()[-500:]
            errors.append(f"Kaze adapter exit {rc}: {detail}")
    if not errors and any(result["state"] == "unreported" for result in states.values()):
        errors.append("Kaze did not report all requested keywords")
    return states, rows, errors


def atomic_write(path, writer):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as file:
        pending = Path(file.name)
    try:
        writer(pending)
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def main(argv=None) -> None:
    start = monotonic()
    stamp = datetime.now()
    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) == 1 and args[0].startswith("@"):
        args = (ROOT / args[0][1:]).read_text(encoding="utf-8").splitlines()
        args = [line.strip() for line in args if line.strip() and not line.lstrip().startswith("#")]
    elif not args:
        args = DEFAULT
    keywords = list(dict.fromkeys(word.strip() for word in args if word.strip()))
    if not keywords:
        raise SystemExit("没有待搜索的关键词")

    states, rows, errors = capture(keywords, stamp.strftime("%Y-%m-%d %H:%M"))
    if monotonic() - start >= BATCH_TIMEOUT:
        errors.append("Kaze batch deadline exceeded before publication")
    token = stamp.strftime("%H%M%S%f")
    day = stamp.date().isoformat()
    status = ("partial" if rows else "failed") if errors else ("published" if rows else "empty")
    path = None
    if rows:
        destination = (STAGING / f"partial-{day}-{token}.parquet" if errors
                       else OUT / day / f"part-{token}.parquet")

        def write_snapshot(tmp):
            pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), tmp, compression="snappy")
            if not errors and monotonic() - start >= BATCH_TIMEOUT:
                raise TimeoutError("Kaze batch deadline exceeded during snapshot write")

        try:
            atomic_write(destination, write_snapshot)
            path = str(destination)
        except OSError as exc:
            errors.append(f"Parquet write failed: {exc}")
            status = "failed"
    report = STAGING / f"run-{day}-{token}.json"
    summary = {"browser": "Kaze", "status": status, "keywords": states, "errors": errors,
               "rows": len(rows), "parquet": path, "elapsed_s": round(monotonic() - start, 2)}
    atomic_write(report, lambda tmp: tmp.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                                   encoding="utf-8"))
    finished = sum(item["state"] in ("results", "empty") for item in states.values())
    print(f"Kaze {status}: {finished}/{len(keywords)} 词，{len(rows)} 行。回执 {report}", flush=True)
    if errors:
        raise SystemExit("；".join(errors))


if __name__ == "__main__":
    main()

"""Backfill domestic disclosure documents with their full text into staging.

巨潮资讯网 holds every listed company's announcements. The search API takes a
date window and returns one page at a time; each announcement links to a PDF
that pagesift turns into markdown. The result is the deepest domestic text
corpus available for training, and it is also where the national team shows up
(annual report shareholders, large holder disclosures).
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pyarrow as pa
import pyarrow.parquet as pq

from nmd_runtime.scrape import SCHEMA

ROOT = Path(__file__).parent.parent
OUT = ROOT / "data" / "staging" / "cninfo"
QUERY_URL = "http://www.cninfo.com.cn/new/hisAnnouncement/query"
PDF_BASE = "http://static.cninfo.com.cn/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Referer": "http://www.cninfo.com.cn/new/commonUrl?url=disclosure/list/notice",
    "X-Requested-With": "XMLHttpRequest",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
}
BOARD_BY_PREFIX = (
    ("60", "cn-sse-announcements"),
    ("68", "cn-sse-announcements"),
    ("00", "cn-szse-announcements"),
    ("30", "cn-szse-announcements"),
    ("20", "cn-szse-announcements"),
    ("43", "cn-bjse-announcements"),
    ("83", "cn-bjse-announcements"),
    ("87", "cn-bjse-announcements"),
    ("92", "cn-bjse-announcements"),
)
CN = timezone(timedelta(hours=8))
PAGE_SIZE = 30
# 每个 PDF 约 0.7 秒（3 并发），一批 30 条约 21 秒，跑完就落盘。
CHUNK_SIZE = 30


def board_of(sec_code: str) -> str:
    """The board a security code belongs to."""
    for prefix, board in BOARD_BY_PREFIX:
        if sec_code.startswith(prefix):
            return board
    return "cn-cninfo-announcement"


def announcement_form(start, end, page=1, size=PAGE_SIZE, category='', *, issuer=''):
    return {
        "pageNum": page,
        "pageSize": size,
        "column": "szse",
        "tabName": "fulltext",
        "plate": "",
        "stock": "",
        "searchkey": issuer,
        "secid": "",
        "category": category,
        "trade": "",
        "seDate": f"{start}~{end}",
        "sortName": "",
        "sortType": "",
        "isHLtitle": "true",
    }


def query_announcements(
    client: httpx.Client,
    start: str,
    end: str,
    page: int = 1,
    size: int = PAGE_SIZE,
    category: str = "",
) -> dict:
    """One page of the disclosure search for a date window."""
    data = announcement_form(start, end, page, size, category)
    response = client.post(QUERY_URL, data=data, headers=HEADERS)
    response.raise_for_status()
    return response.json()


def parse_announcement(item: dict) -> dict | None:
    """Turn one search hit into a row we can fetch and store."""
    announcement_id = item.get("announcementId")
    sec_code = str(item.get("secCode") or "")
    path = item.get("adjunctUrl") or ""
    title = (item.get("announcementTitle") or "").replace("<em>", "").replace("</em>", "")
    stamp = item.get("announcementTime")
    if not announcement_id or not sec_code or not path or not stamp:
        return None
    day = datetime.fromtimestamp(stamp / 1000, tz=timezone.utc).astimezone(CN).date().isoformat()
    return {
        "id": str(announcement_id),
        "code": sec_code,
        "title": title,
        "url": PDF_BASE + path.lstrip("/"),
        "board": board_of(sec_code),
        "day": day,
        "bytes": item.get("adjunctSize"),
    }


def _extraction_failure(url: str, reason: str, detail: bytes | str | None = None) -> str:
    if isinstance(detail, bytes):
        detail = detail.decode("utf-8", "replace")
    detail = " ".join((detail or "").split())[:1000]
    print(f"pagesift {reason}: {url}: {detail}", file=sys.stderr, flush=True)
    return ""


def extract_text(url: str, timeout: int = 180) -> str:
    """The PDF body as markdown, through pagesift."""
    try:
        process = subprocess.run(
            ["pagesift", "scrape", url, "--format", "md"], capture_output=True, timeout=timeout
        )
    except subprocess.TimeoutExpired as exc:
        return _extraction_failure(url, f"timeout after {timeout}s", exc.stderr or exc.output)
    except OSError as exc:
        return _extraction_failure(url, "cannot launch", str(exc))
    if process.returncode != 0:
        return _extraction_failure(
            url, f"nonzero exit {process.returncode}", process.stderr or process.stdout
        )
    text = process.stdout.decode("utf-8", "replace")
    if not text.strip():
        return _extraction_failure(url, "blank result", process.stderr)
    return text


def staged_ids(out: Path = OUT) -> set[str]:
    """Announcement ids already stored, so a rerun resumes instead of refetching."""
    known: set[str] = set()
    if not out.exists():
        return known
    for path in sorted(out.rglob("*.parquet")):
        table = pq.ParquetFile(path).read(columns=["code"])
        known.update(table.column("code").to_pylist())
    return known


def fetch_batch(items: list[dict], workers: int = 4) -> list[dict]:
    """Download and extract a batch of announcements."""
    rows = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        texts = list(pool.map(lambda item: extract_text(item["url"]), items))
    for item, text in zip(items, texts):
        if not text:
            continue
        rows.append(
            {
                "code": item["id"],
                "url": item["url"],
                "board": item["board"],
                "title": item["title"],
                "floor": 1,
                "uid": item["code"],
                "author": "",
                "created_at": item["day"],
                "text": text,
                "n_img": 0,
                "source": "pdf",
            }
        )
    return rows


def fetch_within(
    items: list[dict], workers: int, deadline: float, outdir: Path = None
) -> tuple[list[dict], int, list[str]]:
    """Fetch announcements in chunks, stopping before the deadline.

    Each chunk is written to staging as it arrives, so a run that runs out of
    time still keeps the documents it managed to extract.
    """
    rows: list[dict] = []
    attempted = 0
    written: list[str] = []
    for offset in range(0, len(items), CHUNK_SIZE):
        if time.monotonic() >= deadline:
            break
        chunk = items[offset:offset + CHUNK_SIZE]
        chunk_rows = fetch_batch(chunk, workers=workers)
        rows.extend(chunk_rows)
        attempted += len(chunk)
        if chunk_rows:
            written.append(str(write_rows(chunk_rows, outdir)))
    return rows, attempted, written


def write_rows(rows: list[dict], outdir: Path = None) -> Path:
    """Store rows as one parquet part, grouped by announcement month."""
    outdir = outdir or OUT
    month = sorted({row["created_at"][:7] for row in rows})[0]
    folder = outdir / month
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"part-{time.strftime('%Y%m%d-%H%M%S')}-{rows[0]['code']}.parquet"
    temporary = target.with_suffix(".tmp")
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), temporary, compression="snappy")
    temporary.replace(target)
    return target


def run(
    start: str,
    end: str,
    limit: int = 200,
    pages: int = 10,
    workers: int = 4,
    category: str = "",
    pause: float = 0.3,
    budget: float = 540.0,
) -> dict:
    """Backfill a date window into staging and report what came out."""
    OUT.mkdir(parents=True, exist_ok=True)
    known = staged_ids()
    candidates: list[dict] = []
    reported_total = None
    deadline = time.monotonic() + budget
    with httpx.Client(timeout=30, follow_redirects=True) as client:
        for page in range(1, pages + 1):
            payload = query_announcements(client, start, end, page=page, category=category)
            reported_total = payload.get("totalAnnouncement", reported_total)
            hits = payload.get("announcements") or []
            if not hits:
                break
            for item in hits:
                parsed = parse_announcement(item)
                if parsed and parsed["id"] not in known:
                    known.add(parsed["id"])
                    candidates.append(parsed)
            if len(candidates) >= limit:
                break
            time.sleep(pause)
    candidates = candidates[:limit]
    started = time.monotonic()
    rows, attempted, written = fetch_within(candidates, workers, deadline)
    elapsed = time.monotonic() - started
    extracted_ids = {row["code"] for row in rows}
    manifest = {
        "window": [start, end],
        "reported_total": reported_total,
        "candidates": len(candidates),
        "attempted": attempted,
        "extracted": len(rows),
        "failed": attempted - len(rows),
        "failed_ids": [item["id"] for item in candidates[:attempted]
                       if item["id"] not in extracted_ids],
        "seconds": round(elapsed, 1),
        "rows_per_minute": round(len(rows) / elapsed * 60, 1) if elapsed else None,
        "characters": sum(len(row["text"]) for row in rows),
        "path": written[-1] if written else None,
        "paths": written,
    }
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return manifest


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--pages", type=int, default=10)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--category", default="")
    parser.add_argument("--budget", type=float, default=540.0,
                        help="秒数上限：到点就收手落盘，剩下的下次续跑")
    arguments = parser.parse_args()
    manifest = run(
        arguments.start,
        arguments.end,
        limit=arguments.limit,
        pages=arguments.pages,
        workers=arguments.workers,
        category=arguments.category,
        budget=arguments.budget,
    )
    raise SystemExit(1 if manifest["attempted"] and not manifest["extracted"] else 0)

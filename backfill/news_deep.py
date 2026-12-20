"""Backfill dated Chinese market news from archives that keep their history.

Two archives answer for years of dated text:

* 证监会要闻 — the regulator's own news channel, 3,224 documents back to
  2006, each with the full body in the search response.
* 东方财富快讯 — the market wire, 50 items a page, ~75,000 timestamped items
  from September 2026, each with a title and a digest.

Both land in staging; the live corpus is untouched.
"""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
from lxml import html as LH

from nmd_runtime.scrape import SCHEMA

ROOT = Path(__file__).parent.parent
OUT = ROOT / "data" / "staging" / "news-deep"
CSRC_CHANNEL = "a1a078ee0bc54721ab6b148884c784a8"
EASTMONEY_URL = "https://newsapi.eastmoney.com/kuaixun/v1/getlist_102_ajaxResult_50_{page}_.html"
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
}


def csrc_page(client: httpx.Client, page: int, page_size: int = 18) -> tuple[list[dict], int]:
    """One page of the regulator's news channel."""
    response = client.get(
        f"https://www.csrc.gov.cn/searchList/{CSRC_CHANNEL}",
        params={
            "_isAgg": "true", "_isJson": "true", "_pageSize": str(page_size),
            "_template": "index", "_rangeTimeGte": "", "_channelName": "", "page": str(page),
        },
        headers=UA,
    )
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") or {}
    return data.get("results") or [], int(data.get("total") or 0)


def csrc_row(item: dict) -> dict | None:
    """A regulator news item as a corpus row."""
    if item.get("channelCodeName") != "c100028":
        return None
    url = item.get("url") or ""
    title = (item.get("title") or "").strip()
    stamp = (item.get("publishedTimeStr") or "")[:10]
    if not url or not title or not re.match(r"\d{4}-\d{2}-\d{2}", stamp):
        return None
    text = (item.get("content") or item.get("memo") or "").strip()
    return {
        "code": str(item.get("manuscriptId") or url),
        "url": urljoin("https://www.csrc.gov.cn", url),
        "board": "cn-csrc-news",
        "title": title,
        "floor": 1,
        "uid": "",
        "author": "",
        "created_at": stamp,
        "text": text,
        "n_img": 0,
        "source": "html",
    }


def eastmoney_page(client: httpx.Client, page: int) -> list[dict]:
    """50 timestamped wire items."""
    response = client.get(EASTMONEY_URL.format(page=page), headers={**UA, "Referer": "https://kuaixun.eastmoney.com/"})
    response.raise_for_status()
    text = response.text.strip()
    if not text.startswith("{"):
        text = text[text.index("{"):]
    payload = json.loads(text)
    return payload.get("LivesList") or []


def eastmoney_row(item: dict) -> dict | None:
    """A wire item as a corpus row."""
    stamp = (item.get("showtime") or "")[:19]
    title = (item.get("title") or "").strip()
    if not stamp or not title:
        return None
    digest = (item.get("digest") or "").strip()
    url = item.get("url_w") or item.get("url_unique") or ""
    return {
        "code": str(item.get("newsid") or url or title),
        "url": url,
        "board": "cn-eastmoney-kuaixun",
        "title": title,
        "floor": 1,
        "uid": "",
        "author": item.get("editor_name") or "",
        "created_at": stamp,
        "text": digest,
        "n_img": 0,
        "source": "json",
    }


def staged_codes(out: Path = OUT) -> set[str]:
    """Document ids already staged, so a rerun resumes instead of refetching."""
    known: set[str] = set()
    if not out.exists():
        return known
    for path in sorted(out.rglob("*.parquet")):
        table = pq.ParquetFile(path).read(columns=["code"])
        known.update(table.column("code").to_pylist())
    return known


def write_rows(source: str, rows: list[dict]) -> Path:
    """Store one source's rows under staging, one copy per document."""
    unique: dict[str, dict] = {}
    for row in rows:
        unique.setdefault(row["code"] or row["url"], row)
    rows = list(unique.values())
    folder = OUT / source
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"part-{time.strftime('%Y%m%d-%H%M%S')}.parquet"
    temporary = target.with_suffix(".tmp")
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), temporary, compression="snappy")
    temporary.replace(target)
    return target


def summary(rows: list[dict]) -> dict:
    days = [row["created_at"][:10] for row in rows]
    months: dict[str, int] = {}
    for day in days:
        months[day[:7]] = months.get(day[:7], 0) + 1
    return {
        "rows": len(rows),
        "unique_urls": len({row["url"] for row in rows}),
        "earliest": min(days) if days else None,
        "latest": max(days) if days else None,
        "months": dict(sorted(months.items())),
        "with_body": sum(1 for row in rows if len(row["text"]) > 40),
    }


def run_csrc(pages: int = 200, pause: float = 0.2) -> dict:
    """Pull the regulator's news channel from the newest page backwards."""
    rows: list[dict] = []
    total = 0
    with httpx.Client(timeout=30, follow_redirects=True) as client:
        for page in range(1, pages + 1):
            items, total = csrc_page(client, page)
            if not items:
                break
            for item in items:
                row = csrc_row(item)
                if row:
                    rows.append(row)
            if page % 20 == 0:
                print(f"CSRC page {page}: rows={len(rows)}", flush=True)
            time.sleep(pause)
    target = write_rows("csrc", rows) if rows else None
    result = {"source": "csrc", "reported_total": total, "pages": len(rows) and pages,
              "path": str(target.relative_to(ROOT)) if target else None, **summary(rows)}
    return result


def run_eastmoney(pages: int = 1500, pause: float = 0.05) -> dict:
    """Pull the market wire page by page until it stops moving backwards."""
    rows: list[dict] = []
    seen: set[str] = set()
    with httpx.Client(timeout=30, follow_redirects=True) as client:
        for page in range(1, pages + 1):
            items = eastmoney_page(client, page)
            if not items:
                break
            batch = [row for row in (eastmoney_row(item) for item in items) if row]
            fresh = [row for row in batch if row["code"] not in seen]
            seen.update(row["code"] for row in fresh)
            rows.extend(fresh)
            if page % 100 == 0:
                print(f"eastmoney page {page}: rows={len(rows)}", flush=True)
            if batch and not fresh:
                break  # the archive stopped moving backwards
            time.sleep(pause)
    target = write_rows("eastmoney", rows) if rows else None
    result = {"source": "eastmoney", "pages": pages, "path": str(target.relative_to(ROOT)) if target else None,
              **summary(rows)}
    return result


def gov_search(
    client: httpx.Client, start: str, end: str, page: int = 1, size: int = 50
) -> tuple[list[dict], int]:
    """One page of the State Council policy library."""
    response = client.get(
        "https://sousuo.www.gov.cn/search-gov/data",
        params={
            "t": "zhengcelibrary_bm", "q": "", "timetype": "timezd", "mintime": start,
            "maxtime": end, "sort": "pubtime", "sortType": "1", "searchfield": "title",
            "n": size, "p": page, "tpl": "",
        },
        headers=UA,
    )
    response.raise_for_status()
    payload = response.json()
    search = payload.get("searchVO") or {}
    return search.get("listVO") or [], int(search.get("totalCount") or 0)


def gov_row(item: dict) -> dict | None:
    """A policy document as a corpus row; the body is filled in later."""
    url = item.get("url") or ""
    title = (item.get("title") or "").strip()
    stamp = (item.get("pubtimeStr") or "").replace(".", "-")
    if not url or not title or not re.match(r"\d{4}-\d{2}-\d{2}", stamp):
        return None
    return {
        "code": str(item.get("id") or url),
        "url": url,
        "board": "cn-gov-policy",
        "title": title,
        "floor": 1,
        "uid": item.get("puborg") or "",
        "author": "",
        "created_at": stamp,
        "text": (item.get("summary") or "").strip(),
        "n_img": 0,
        "source": "html",
    }


def gov_body(client: httpx.Client, url: str) -> str:
    """The policy text from the article page."""
    try:
        response = client.get(url, headers=UA)
        response.raise_for_status()
    except httpx.HTTPError:
        return ""
    document = LH.fromstring(response.content)
    paragraphs = [node.text_content().strip() for node in document.xpath("//p")]
    return "\n".join(paragraph for paragraph in paragraphs if len(paragraph) > 20)


def run_gov(
    start: str = "2015-01-01", end: str = "2026-11-29", limit: int = 1000, workers: int = 3
) -> dict:
    """Pull policy documents for a window and fill their bodies."""
    rows: list[dict] = []
    total = 0
    known = staged_codes()
    with httpx.Client(timeout=30, follow_redirects=True) as client:
        for page in range(1, 200):
            items, total = gov_search(client, start, end, page=page)
            if not items:
                break
            for item in items:
                row = gov_row(item)
                if row and row["code"] not in known:
                    rows.append(row)
            if len(rows) >= limit:
                break
            time.sleep(0.2)
        rows = rows[:limit]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            bodies = list(pool.map(lambda row: gov_body(client, row["url"]), rows))
    for row, body in zip(rows, bodies):
        if body:
            row["text"] = body
    target = write_rows("gov", rows) if rows else None
    result = {
        "source": "gov",
        "window": [start, end],
        "reported_total": total,
        "path": str(target.relative_to(ROOT)) if target else None,
        **summary(rows),
    }
    return result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=["csrc", "eastmoney", "gov", "all"])
    parser.add_argument("--pages", type=int, default=0)
    parser.add_argument("--limit", type=int, default=1000)
    parser.add_argument("--start", default="2015-01-01")
    parser.add_argument("--end", default="2026-11-29")
    arguments = parser.parse_args()
    results = []
    if arguments.source in ("csrc", "all"):
        results.append(run_csrc(pages=arguments.pages or 200))
    if arguments.source in ("eastmoney", "all"):
        results.append(run_eastmoney(pages=arguments.pages or 1500))
    if arguments.source in ("gov", "all"):
        results.append(
            run_gov(start=arguments.start, end=arguments.end, limit=arguments.limit)
        )
    manifest = {"generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "results": results}
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))

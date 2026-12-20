"""Stage 2026 archive rows from the configured official news sources."""

from __future__ import annotations

import ast
import json
import re
import time
from collections import Counter
from datetime import datetime
from itertools import chain
from pathlib import Path
from urllib.parse import urlencode, urljoin
import httpx
from lxml import html as LH
import pyarrow as pa
import pyarrow.parquet as pq

from backfill.corpus_report import observation_key
from news import row as build_news_row
from nmd_runtime.scrape import SCHEMA

ROOT = Path(__file__).parent.parent
OUT = ROOT / "data" / "staging" / "official-2026"
YEAR_START = "2026-01-01"
YEAR_END = "2026-11-29"
CSRC_CHANNEL = "a1a078ee0bc54721ab6b148884c784a8"
CFA_PROGRAM_QUERY = "%E5%8D%8F%E4%BC%9A%E5%85%AC%E5%91%8A"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def filter_window(records: list[dict], date_field: str) -> list[dict]:
    selected = []
    for record in records:
        stamp = record.get(date_field)
        if not isinstance(stamp, str):
            raise TypeError(f"published date is not text: {stamp!r}")
        try:
            day = datetime.strptime(stamp[:10], "%Y-%m-%d").date().isoformat()
        except ValueError as exc:
            raise ValueError(f"invalid published date: {stamp!r}") from exc
        if YEAR_START <= day <= YEAR_END:
            selected.append(record)
    return selected


def parse_sse_page(body: str, page_url: str) -> list[dict]:
    document = LH.fromstring(body)
    rows = []
    for item in document.cssselect(".sse_list_1 dd"):
        links, dates = item.cssselect("a[href]"), item.cssselect("span")
        if not links or not dates:
            continue
        url = urljoin(page_url, links[0].get("href", ""))
        if not url.startswith(
            "https://www.sse.com.cn/disclosure/announcement/general/"
        ):
            raise ValueError(f"SSE link outside configured source: {url}")
        rows.append(
            {
                "id": url,
                "title": links[0].get("title") or links[0].text_content().strip(),
                "url": url,
                "date": dates[0].text_content().strip(),
            }
        )
    return rows


def sse_page_count(body: str) -> int:
    match = re.search(r"createPageHTML\(\s*['\"]paging['\"]\s*,\s*(\d+)", body)
    if not match:
        raise ValueError("SSE archive did not expose page_count")
    return int(match.group(1))


def _js_string(script: str, variable: str) -> str | None:
    match = re.search(rf"\bvar\s+{variable}\s*=\s*(['\"])(.*?)\1", script, re.DOTALL)
    if not match:
        return None
    try:
        return ast.literal_eval(script[match.start(1) : match.end(2) + 1])
    except (SyntaxError, ValueError):
        return match.group(2)


def parse_szse_page(body: str, page_url: str) -> list[dict]:
    document = LH.fromstring(body)
    rows = []
    for item in document.cssselect(".newslist.date-right > li"):
        script = "\n".join(item.xpath(".//script/text()"))
        href, title, dates = (
            _js_string(script, "curHref"),
            _js_string(script, "curTitle"),
            item.cssselect(".time"),
        )
        if not (href and title and dates):
            continue
        url = urljoin(page_url, href)
        if not url.startswith("https://www.szse.cn/www/aboutus/trends/news/"):
            raise ValueError(f"SZSE link outside configured source: {url}")
        rows.append(
            {
                "id": url,
                "title": title.strip(),
                "url": url,
                "date": dates[0].text_content().strip(),
            }
        )
    return rows


def extract_csrc_page(payload: dict) -> tuple[list[dict], int]:
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise ValueError("CSRC response has no data.results list")
    total = int(data["total"])
    rows = []
    for item in data["results"]:
        url = item.get("url", "")
        if item.get("channelCodeName") != "c100028" or "/csrc/c100028/" not in url:
            continue
        rows.append(
            {
                "id": str(item.get("manuscriptId") or url),
                "title": str(item.get("title") or "").strip(),
                "text": str(item.get("content") or item.get("memo") or "").strip(),
                "url": urljoin("https://www.csrc.gov.cn", url),
                "date": item.get("publishedTimeStr", ""),
            }
        )
    return filter_window(rows, "date"), total


def extract_sse_search_page(payload: dict) -> tuple[list[dict], int, int]:
    if payload.get("code") != "0":
        raise ValueError(f"SSE search returned code={payload.get('code')!r}")
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("knowledgeList"), list):
        raise ValueError("SSE search response has no data.knowledgeList")
    rows = []
    for item in data["knowledgeList"]:
        path = next(
            (
                part.get("value")
                for part in item.get("extend", [])
                if part.get("name") == "CURL"
            ),
            None,
        )
        if not isinstance(path, str) or not path:
            raise ValueError(
                f"SSE record {item.get('documentId')!r} has no original URL"
            )
        path = re.sub(r"/{2,}", "/", path)
        if not path.startswith("/disclosure/announcement/general/"):
            raise ValueError(f"SSE URL outside configured source: {path!r}")
        title = str(item.get("title") or "").strip()
        if not title:
            raise ValueError(f"SSE record {item.get('documentId')!r} has no title")
        rows.append(
            {
                "id": str(item.get("documentId") or item.get("id") or path),
                "title": title,
                "text": str(item.get("rtfContent") or "").strip(),
                "url": urljoin("https://www.sse.com.cn", path),
                "date": item.get("createTime", ""),
            }
        )
    return filter_window(rows, "date"), int(data["totalSize"]), int(data["totalPage"])


def extract_cfa_page(payload: dict) -> tuple[list[dict], int, bool]:
    if payload.get("errcode") != 0:
        raise ValueError(f"CFA returned errcode={payload.get('errcode')}")
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("dataList"), list):
        raise ValueError("CFA response has no data.dataList")
    total, rows, stop = int(data["total"]), [], False
    for item in data["dataList"]:
        stamp = item.get("docRelTime", "")
        if not isinstance(stamp, str):
            raise TypeError(f"published date is not text: {stamp!r}")
        try:
            day = datetime.strptime(stamp[:10], "%Y-%m-%d").date().isoformat()
        except ValueError as exc:
            raise ValueError(f"invalid published date: {stamp!r}") from exc
        if day < YEAR_START:
            stop = True
            continue
        if day > YEAR_END:
            continue
        path = str(item.get("docPubUrl") or "")
        if not path.startswith("/aboutassociation/associationannouncement/"):
            raise ValueError(f"CFA link outside configured source: {path!r}")
        rows.append(
            {
                "id": str(item.get("docId", "")),
                "title": str(item.get("docTitle") or "").strip(),
                "text": str(item.get("docContent") or "").strip(),
                "url": urljoin("https://www.cfachina.org", path),
                "date": stamp,
            }
        )
    return rows, total, stop


def _request(client: httpx.Client, url: str) -> httpx.Response:
    response = client.get(url)
    response.raise_for_status()
    return response


def _write_page(source: str, page: int, records: list[dict], metadata: dict) -> None:
    directory = OUT / source
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"page-{page:04}.json"
    temporary = target.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(
            {"source": source, "page": page, **metadata, "records": records},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    temporary.replace(target)


def _summary(records: list[dict], staged_source: str | None = None) -> dict:
    board = SOURCE_DETAILS[staged_source][0] if staged_source is not None else None
    urls, seen = set(), set()
    dates = []
    duplicate_rows = 0
    for row in records:
        urls.add(row["url"])
        if board is not None:
            stamp = row["date"]
            key = observation_key({
                "board": board, "url": row["url"], "created_at": stamp,
                "title": row.get("title"), "text": row.get("text"),
            })
        else:
            stamp = row["created_at"]
            key = observation_key(row)
        dates.append(stamp)
        if key is not None:
            duplicate_rows += key in seen
            seen.add(key)
    return {
        "staged_records": len(records),
        "unique_urls": len(urls),
        "duplicate_rows": duplicate_rows,
        "months": dict(sorted(Counter(stamp[:7] for stamp in dates).items())),
        "earliest": min(dates, default=None),
        "latest": max(dates, default=None),
    }


SOURCE_DETAILS = {
    "csrc": ("cn-csrc-news", "html"),
    "cfa": ("cn-cfachina-announcements", "json"),
    "sse_search": ("cn-sse-exchange-notices", "html"),
    "szse": ("cn-szse-official-news", "html"),
}


def clean_supplement(
    staged_sources: dict[str, list[dict]], live_observations: set[tuple]
) -> tuple[list[dict], int, int]:
    seen = set()
    rows = []
    removed_duplicates = skipped_live = 0
    for source, records in staged_sources.items():
        board, kind = SOURCE_DETAILS[source]
        for record in records:
            item = build_news_row(board, record["url"], record["title"], record.get("text"), record["date"], kind)
            key = observation_key(item)
            if key is not None:
                if key in live_observations:
                    skipped_live += 1
                    continue
                if key in seen:
                    removed_duplicates += 1
                    continue
                seen.add(key)
            rows.append(item)
    rows.sort(key=lambda row: (row["created_at"], row["board"], row["url"]))
    return rows, removed_duplicates, skipped_live


def clean_corpus(
    live_rows: list[dict], staged_rows: list[dict]
) -> tuple[list[dict], int]:
    seen = set()
    rows = []
    removed_duplicates = 0
    for row in chain(live_rows, staged_rows):
        key = observation_key(row)
        if key is not None:
            if key in seen:
                removed_duplicates += 1
                continue
            seen.add(key)
        rows.append(row)
    rows.sort(key=lambda row: tuple(row.get(k) or "" for k in ("created_at", "board", "url")))
    return rows, removed_duplicates


def _read_live_rows() -> list[dict]:
    root = ROOT / "data" / "parquet" / "board=news"
    rows = []
    for board, _ in SOURCE_DETAILS.values():
        for path in sorted(root.rglob(f"part-*-{board}-*.parquet")):
            rows.extend(
                row
                for row in pq.ParquetFile(path).read().to_pylist()
                if (row.get("created_at") or "").startswith("2026-")
            )
    return rows


def _write_clean_supplement(staged_sources: dict[str, list[dict]]) -> dict:
    live_rows = _read_live_rows()
    rows, removed_duplicates, skipped_live = clean_supplement(
        staged_sources, {key for row in live_rows if (key := observation_key(row)) is not None}
    )
    output = OUT / "official-2026-supplement.parquet"
    if rows:
        temporary = output.with_suffix(".tmp")
        pq.write_table(
            pa.Table.from_pylist(rows, schema=SCHEMA), temporary, compression="snappy"
        )
        temporary.replace(output)
    return {
        "path": output.relative_to(ROOT).as_posix(),
        "rows": len(rows),
        "removed_staged_duplicates": removed_duplicates,
        "skipped_existing_observations": skipped_live,
        **_summary(rows),
    }


def _write_clean_corpus(staged_sources: dict[str, list[dict]]) -> dict:
    staged_rows, duplicate_stage_rows, _ = clean_supplement(staged_sources, set())
    live_rows = _read_live_rows()
    rows, duplicate_corpus_rows = clean_corpus(live_rows, staged_rows)
    output = OUT / "official-2026-clean.parquet"
    temporary = output.with_suffix(".tmp")
    pq.write_table(
        pa.Table.from_pylist(rows, schema=SCHEMA), temporary, compression="snappy"
    )
    temporary.replace(output)
    return {
        "path": output.relative_to(ROOT).as_posix(),
        "rows": len(rows),
        "live_rows_read": len(live_rows),
        "removed_staged_duplicates": duplicate_stage_rows,
        "removed_corpus_duplicates": duplicate_corpus_rows,
        "body_rows": sum(bool(row["text"]) for row in rows),
        **_summary(rows),
    }


def _run_csrc(client: httpx.Client) -> dict:
    collected, pages, total = [], [], 0
    reached_boundary = False
    for page in range(1, 10):
        params = {
            "_isAgg": "true",
            "_isJson": "true",
            "_pageSize": "18",
            "_template": "index",
            "_rangeTimeGte": "",
            "_channelName": "",
            "page": str(page),
        }
        url = f"https://www.csrc.gov.cn/searchList/{CSRC_CHANNEL}?{urlencode(params)}"
        payload = _request(client, url).json()
        rows, total = extract_csrc_page(payload)
        raw = payload["data"]["results"]
        older = any(
            item.get("publishedTimeStr", "")[:10] < YEAR_START
            for item in raw
            if item.get("channelCodeName") == "c100028"
            and "/csrc/c100028/" in item.get("url", "")
        )
        if rows:
            _write_page(
                "csrc",
                page,
                rows,
                {"request_url": url, "reported_total_unfiltered": total},
            )
            collected.extend(rows)
        pages.append({"page": page, "raw_count": len(raw), **_summary(rows, "csrc")})
        print(f"CSRC page {page}: raw={len(raw)} staged_2026={len(rows)}", flush=True)
        if older:
            reached_boundary = True
            break
        if not raw:
            break
        time.sleep(0.15)
    return {
        "reported_total_unfiltered": total,
        "reached_2026_boundary": reached_boundary,
        **_summary(collected, "csrc"),
        "pages": pages,
    }


def _run_cfa(client: httpx.Client) -> dict:
    collected, pages, total = [], [], 0
    reached_boundary = False
    for page in range(1, 100):
        url = f"https://www.cfachina.org/qx-search/api/wcmSearch/searchDocsByProgram?pageNo={page}&pageSize=100&keyword=&programName=%E5%8D%8F%E4%BC%9A%E5%85%AC%E5%91%8A"
        payload = _request(client, url).json()
        rows, total, stop = extract_cfa_page(payload)
        raw = payload["data"]["dataList"]
        if rows:
            _write_page(
                "cfa",
                page,
                rows,
                {"request_url": url, "reported_total_all_years": total},
            )
            collected.extend(rows)
        pages.append({"page": page, "raw_count": len(raw), **_summary(rows, "cfa")})
        print(f"CFA page {page}: raw={len(raw)} staged_2026={len(rows)}", flush=True)
        if stop:
            reached_boundary = True
            break
        if not raw:
            break
        time.sleep(0.15)
    return {
        "reported_total_all_years": total,
        "reached_2026_boundary": reached_boundary,
        **_summary(collected, "cfa"),
        "pages": pages,
    }


def _run_sse(client: httpx.Client) -> dict:
    endpoint = "https://query.sse.com.cn/search/getESSearchDoc.do"
    channel_codes = "8319,13129,11796,12468,12635,13176"
    common = {
        "searchword": "",
        "limit": "500",
        "spaceId": "3",
        "siteName": "sse",
        "keywordPosition": "title,paper_content",
        "publishTimeStart": f"{YEAR_START} 00:00:00",
        "publishTimeEnd": f"{YEAR_END} 23:59:59",
        "channelId": "10001",
        "channelCode": channel_codes,
        "searchMode": "preciseMulti",
    }
    headers = {"Referer": "https://www.sse.com.cn/home/search/"}
    collected, pages = [], []
    expected_total = expected_pages = None
    for page in range(20):
        response = client.post(
            endpoint,
            data={**common, "page": str(page)},
            headers=headers,
        )
        response.raise_for_status()
        payload = response.json()
        rows, total, total_pages = extract_sse_search_page(payload)
        if expected_total is None:
            expected_total, expected_pages = total, total_pages
        if total != expected_total or total_pages != expected_pages:
            raise RuntimeError(
                "SSE search total/page count changed during the backfill"
            )
        raw_count = len(payload["data"]["knowledgeList"])
        if not raw_count:
            raise RuntimeError(f"SSE search page {page} unexpectedly had no rows")
        _write_page(
            "sse_search",
            page,
            rows,
            {
                "request_url": endpoint,
                "page_index": page,
                "reported_total": total,
                "reported_pages": total_pages,
                "channel_codes": channel_codes,
            },
        )
        collected.extend(rows)
        pages.append({"page": page, "raw_count": raw_count, **_summary(rows, "sse_search")})
        print(f"SSE search page {page + 1}/{total_pages}: {raw_count} rows", flush=True)
        if page + 1 >= total_pages:
            break
        time.sleep(0.15)
    else:
        raise RuntimeError("SSE search exceeded the 20-page safety bound")
    summary = _summary(collected, "sse_search")
    matches_total = len(collected) == expected_total
    if not matches_total or summary["duplicate_rows"]:
        print(
            f"SSE staging mismatch: fetched={len(collected)} total={expected_total} "
            f"duplicate_rows={summary['duplicate_rows']}",
            flush=True,
        )
    return {
        "reported_total": expected_total,
        "reported_pages": expected_pages,
        "fetched_pages": len(pages),
        "search_total_matches_staged": matches_total,
        "reached_2026_boundary": matches_total
        and summary["earliest"] is not None
        and summary["earliest"][:10] >= YEAR_START,
        "staging_folder": "sse_search",
        **summary,
        "pages": pages,
    }


def _run_szse(client: httpx.Client) -> dict:
    collected, pages = [], []
    reached_boundary = False
    for page in range(1, 100):
        suffix = "index.html" if page == 1 else f"index_{page}.html"
        url = f"https://www.szse.cn/www/aboutus/trends/news/{suffix}"
        response = _request(client, url)
        rows = parse_szse_page(response.text, url)
        if not rows:
            raise RuntimeError(f"SZSE archive page {page} has no parseable listings")
        older = any(row["date"] < YEAR_START for row in rows)
        selected = filter_window(rows, "date")
        if selected:
            _write_page("szse", page, selected, {"request_url": url})
            collected.extend(selected)
        pages.append({"page": page, "listed": len(rows), **_summary(selected, "szse")})
        print(
            f"SZSE page {page}: listed={len(rows)} staged_2026={len(selected)}",
            flush=True,
        )
        if older:
            reached_boundary = True
            break
        time.sleep(0.15)
    else:
        raise RuntimeError("SZSE archive exceeded the 99-page safety bound")
    return {
        "reached_2026_boundary": reached_boundary,
        **_summary(collected, "szse"),
        "pages": pages,
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = {"range": [YEAR_START, YEAR_END], "sources": {}}
    with httpx.Client(
        headers={"User-Agent": UA}, follow_redirects=True, timeout=30
    ) as client:
        failed = False
        for name, runner in (
            ("csrc", _run_csrc),
            ("cfa", _run_cfa),
            ("sse", _run_sse),
            ("szse", _run_szse),
        ):
            try:
                manifest["sources"][name] = runner(client)
            except (httpx.HTTPError, ValueError, TypeError, RuntimeError) as exc:
                failed = True
                manifest["sources"][name] = {"error": f"{type(exc).__name__}: {exc}"}
                print(f"{name} failed: {type(exc).__name__}: {exc}", flush=True)
        staged_sources = {}
        for source in SOURCE_DETAILS:
            staged_sources[source] = [
                record
                for page_path in sorted((OUT / source).glob("page-*.json"))
                for record in json.loads(page_path.read_text(encoding="utf-8"))[
                    "records"
                ]
            ]
        supplement = _write_clean_supplement(staged_sources)
        manifest["clean_supplement"] = supplement
        manifest["clean_corpus"] = _write_clean_corpus(staged_sources)
        incomplete = failed or any(
            "error" in result
            or not result.get("reached_2026_boundary", False)
            or result.get("duplicate_rows", 0) > 0
            or result.get("search_total_matches_staged") is False
            or result.get("archive_ends_before_year_start", False)
            for result in manifest["sources"].values()
        )
        manifest["status"] = "partial" if incomplete else "complete"
        path = OUT / "manifest.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(path)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

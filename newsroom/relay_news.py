"""Collect reference news from replay products or official Tushare cctv_news."""

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from nmd_runtime.acquisition_cache import capture
from cnnews.cctv_news import backfill as broadcast_backfill
from nmd_runtime.credentials import resolve
from operator_config.keys import resolve as resolve_operator
from newsroom.host_policy import HostPolicy

BASE = "https://ai-tool.indevs.in"
DB = Path(__file__).resolve().parent.parent / "data/ops/news-replay/candidates.sqlite3"
PATHS = {
    "news": "/tushare/pro/news",
    "major_news": "/tushare/pro/major_news",
    "tiingo": "/tiingo/news",
}
FIELDS = {"news": "datetime,title,content", "major_news": "pub_time,src,title,content"}
FLASH = {
    "sina",
    "wallstreetcn",
    "10jqka",
    "eastmoney",
    "yuncaijing",
    "fenghuang",
    "jinrongjie",
    "cls",
    "yicai",
}
MAJOR = {
    "新华网",
    "凤凰财经",
    "同花顺",
    "新浪财经",
    "华尔街见闻",
    "中证网",
    "财新网",
    "第一财经",
    "财联社",
}
UTC = timezone.utc
CN = timezone(timedelta(hours=8))


class InvalidPage(ValueError):
    pass


def require(ok, reason):
    if not ok:
        raise InvalidPage(reason)


def request_spec(product, day, src, hour, limit, offset):
    tiingo = product == "tiingo"
    require(product in PATHS and type(day) is date, "invalid request")
    require(hour is None or (not tiingo and 0 <= hour < 24), "invalid hour")
    lo = datetime.combine(
        day, datetime.min.time(), tzinfo=UTC if tiingo else CN
    ).replace(hour=hour or 0)
    hi = lo + (timedelta(days=1) if hour is None else timedelta(hours=1))
    if tiingo:
        require(
            src is None and 1 <= limit <= 1000 and offset >= 0, "invalid Tiingo scope"
        )
        return (
            lo,
            hi,
            dict(
                startDate=str(day),
                endDate=str(day),
                limit=limit,
                offset=offset,
                sortBy="publishedDate",
            ),
        )
    require(
        src in (FLASH if product == "news" else MAJOR) and offset == 0,
        "invalid Tushare source or offset",
    )
    return (
        lo,
        hi,
        dict(
            src=src,
            start_date=lo.strftime("%Y-%m-%d %H:%M:%S"),
            end_date=(hi - timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S"),
            fields=FIELDS[product],
        ),
    )


def page(product, payload):
    if product == "tiingo":
        require(
            isinstance(payload, list) and all(isinstance(r, dict) for r in payload),
            "expected Tiingo news array",
        )
        return payload, False
    require(
        isinstance(payload, dict)
        and payload.get("api_name") == product
        and type(payload.get("code")) is int
        and payload["code"] == 0,
        "unsuccessful or wrong Tushare product",
    )
    data = payload.get("data")
    require(isinstance(data, dict), "missing Tushare data")
    fields, items = data.get("fields"), data.get("items")
    require(
        isinstance(fields, list)
        and all(isinstance(f, str) for f in fields)
        and len(set(fields)) == len(fields)
        and set(FIELDS[product].split(",")) <= set(fields),
        "missing or ambiguous fields",
    )
    require(
        isinstance(items, list)
        and all(isinstance(i, list) and len(i) == len(fields) for i in items)
        and payload.get("count") == len(items),
        "row/count mismatch",
    )
    return [dict(zip(fields, i)) for i in items], bool(data.get("has_more"))


def normalize(product, r, lo, hi, src):
    td = product == "tiingo"
    field = "publishedDate" if td else ("datetime" if product == "news" else "pub_time")
    raw = r.get(field)
    require(isinstance(raw, str), "missing publication time")
    try:
        dt = (
            datetime.fromisoformat(raw)
            if td
            else datetime.strptime(raw, "%Y-%m-%d %H:%M:%S").replace(tzinfo=CN)
        )
    except ValueError:
        raise InvalidPage("invalid publication time") from None
    require(dt.utcoffset() is not None, "ambiguous publication timezone")
    require(
        lo <= dt < hi, "publication outside requested window: " + dt.date().isoformat()
    )
    text = r.get("description" if td else "content")
    title = r.get("title")
    require(
        all(v is None or isinstance(v, str) for v in (title, text))
        and any(v and v.strip() for v in (title, text)),
        "invalid title or content",
    )
    result = dict(
        title=title or "",
        text=text or "",
        published_at=dt.astimezone(UTC).isoformat(),
        published_at_raw=raw,
        published_at_precision="second",
        timestamp_provenance=field,
        body_complete=False,
        use_status="reference_only",
        material_role="description" if td else "content_candidate",
    )
    if td:
        uid, url, source = r.get("id"), r.get("url"), r.get("source")
        require(
            type(uid) is int
            and uid > 0
            and isinstance(url, str)
            and isinstance(source, str)
            and source.strip(),
            "invalid Tiingo item",
        )
        parsed = urlsplit(url)
        require(
            parsed.scheme in ("https", "http")
            and parsed.hostname
            and not parsed.username
            and not parsed.password,
            "invalid article URL",
        )
        result.update(
            upstream_id=str(uid),
            url=url,
            item_url=url,
            credit=source,
            crawl_date=r.get("crawlDate"),
            tags=r.get("tags"),
            tickers=r.get("tickers"),
        )
    else:
        if product == "major_news":
            require(r.get("src") == src, "source mismatch")
        # No publisher ID or permalink in this field set. Identical observations can be deduped, not articles.
        material = json.dumps(
            [product, src, raw, title, text], ensure_ascii=False, separators=(",", ":")
        ).encode()
        result.update(
            requested_source=src,
            reported_source=r.get("src"),
            observation_key=hashlib.sha256(material).hexdigest(),
        )
    return result


def collect(db, client, key, product, day, src=None, *, hour=None, limit=100, offset=0):
    lo, hi, params = request_spec(product, day, src, hour, limit, offset)
    source = "news:tiingo-replay" if product == "tiingo" else "news:tushare-" + product
    audit = dict(product=product, params=params)
    rows = None
    reason = None
    try:
        resp = client.get(
            BASE + PATHS[product],
            params=params,
            headers={"X-API-Key": key},
            follow_redirects=False,
            timeout=30,
        )
        audit["http"] = resp.status_code
        require(resp.is_success, "HTTP " + str(resp.status_code))
        require(key.encode() not in resp.content, "response contains credential")
        audit["response_sha256"] = hashlib.sha256(resp.content).hexdigest()
        items, more = page(product, resp.json())
        audit["received"] = len(items)
        rows = [normalize(product, r, lo, hi, src) for r in items]
        cap = {"news": 1500, "major_news": 400, "tiingo": limit}[product]
        status = (
            "possibly_truncated"
            if more or len(items) >= cap
            else ("candidates" if rows else "empty_unknown")
        )
    except (ValueError, httpx.RequestError) as e:
        rows = None
        status = "error"
        reason = str(e) if isinstance(e, InvalidPage) else type(e).__name__
    audit["status"] = status
    batch = capture(
        db,
        source,
        rows,
        stage="history_rows",
        scope=json.dumps(audit, ensure_ascii=False, sort_keys=True),
        error=reason,
    )
    return dict(**audit, retained=len(rows or []), batch=batch, reason=reason)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("product", choices=(*PATHS, "cctv_news"))
    p.add_argument("day", type=date.fromisoformat)
    p.add_argument(
        "--since",
        type=date.fromisoformat,
        help="cctv_news only: oldest broadcast day, inclusive",
    )
    p.add_argument("--src")
    p.add_argument("--hour", type=int)
    p.add_argument("--limit", type=int)
    p.add_argument("--offset", type=int)
    a = p.parse_args()
    if a.product == "cctv_news":
        if any(v is not None for v in (a.src, a.hour, a.limit, a.offset)):
            p.error("cctv_news accepts day and --since only")
        if not (token := resolve("tushare-pro")):
            p.error(
                "missing TUSHARE_TOKEN (official Tushare Pro; no data request sent)"
            )
        result = 0
        with httpx.Client(event_hooks=HostPolicy().hooks()) as client:
            try:
                for report in broadcast_backfill(
                    DB, client, token, a.day, a.since or a.day
                ):
                    print(json.dumps(report, ensure_ascii=False), flush=True)
                    if report["status"] in ("error", "empty_unknown"):
                        result = 2
            except ValueError as e:
                p.error(str(e))
        return result
    if a.since is not None:
        p.error("--since requires cctv_news")
    env_name = "TIINGO_RELAY_KEY" if a.product == "tiingo" else "TUSHARE_REPLAY_KEY"
    key = os.getenv(env_name) if a.product == "tiingo" else resolve_operator("tushare-replay")
    if not key:
        p.error("missing " + env_name)
    with httpx.Client(event_hooks=HostPolicy().hooks()) as client:
        try:
            report = collect(
                DB,
                client,
                key,
                a.product,
                a.day,
                a.src,
                hour=a.hour,
                limit=100 if a.limit is None else a.limit,
                offset=a.offset or 0,
            )
        except InvalidPage as e:
            p.error(str(e))
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "candidates" else 2


if __name__ == "__main__":
    raise SystemExit(main())

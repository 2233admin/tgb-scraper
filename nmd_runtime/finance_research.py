"""Same-period SEC research. Only an explicit online question opens a connection."""

from contextlib import closing
from datetime import date, datetime, timezone
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
import json
import re
import sqlite3
import time
from urllib.parse import urlsplit

from .sec_discussion import explain
from .sec_quarters import collect as _collect

_LIMIT = 16 * 1024 * 1024
_TICKERS = "https://www.sec.gov/files/company_tickers.json"


def valid_user_agent(value):
    return (
        isinstance(value, str)
        and len(value) <= 200
        and bool(
            re.fullmatch(r"[!-~][ -~]* +[^\s@]+@[^\s@]+\.[^\s@]+", value, re.ASCII)
        )
    )


def _transport(agent):
    if not valid_user_agent(agent):
        raise ValueError("请填写真实的英文机构名或姓名及联系邮箱。")
    last = 0.0
    requests = 0
    submissions = {}
    denied = False

    def get(url):
        nonlocal last, requests, denied
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or parts.netloc not in {"www.sec.gov", "data.sec.gov"}
            or parts.query
            or parts.fragment
        ):
            raise ValueError("非官方 SEC 请求地址")
        if url in submissions:
            return submissions[url]
        if requests >= 20 or denied:
            raise ValueError("SEC 请求已停止，请稍后再试。")
        time.sleep(max(0.0, 0.20 - (time.monotonic() - last)))
        last = time.monotonic()
        requests += 1
        try:
            with closing(HTTPSConnection(parts.netloc, timeout=12)) as conn:
                conn.request(
                    "GET",
                    parts.path,
                    headers={"User-Agent": agent, "Accept-Encoding": "identity"},
                )
                with conn.getresponse() as response:
                    if response.status != 200:
                        denied = response.status in (403, 429)
                        raise ValueError(f"SEC HTTP {response.status}")
                    size = response.length
                    if size is not None and size > _LIMIT:
                        raise ValueError("SEC 文件超出读取上限")
                    data = response.read(_LIMIT + 1)
                    if len(data) > _LIMIT or (size is not None and len(data) != size):
                        raise ValueError("SEC 文件过大或不完整")
        except HTTPException as exc:
            raise ValueError("SEC HTTP 响应不完整") from exc
        if parts.path.startswith("/submissions/"):
            submissions[url] = data
        return data

    return get


def _issuers(get):
    rows = json.loads(get(_TICKERS))
    if not isinstance(rows, dict):
        raise ValueError("SEC 证券代码表无效")
    result = {}
    for item in rows.values():
        symbol, cik = item["ticker"], str(item["cik_str"])
        if isinstance(symbol, str) and re.fullmatch("[0-9]{1,10}", cik):
            key = symbol.replace(".", "-").upper()
            if key in result and result[key] != cik.zfill(10):
                raise ValueError("SEC 证券代码标识冲突")
            result[key] = cik.zfill(10)
    return result


def _database(root):
    path = root.resolve() / "data" / "sec-research-v1" / "quarters.sqlite3"
    if path.resolve() != path:
        raise ValueError("财报缓存路径不能跨链接")
    return path


def _save(path, row):
    payload = json.dumps(
        row, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS quarters(symbol TEXT, start TEXT, end TEXT, narrative INTEGER, payload BLOB NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(symbol,start,end,narrative))"
        )
        db.execute(
            "INSERT OR REPLACE INTO quarters VALUES (?,?,?,?,?,?)",
            (
                row["symbol"],
                row["start"],
                row["end"],
                int("discussion" in row),
                payload,
                sha256(payload).hexdigest(),
            ),
        )


def _local(path, symbol, reasons):
    if not path.is_file():
        raise ValueError("本工作区还没有保存该公司的财报，请先联网查询。")
    result = {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        for start, end, payload, digest in db.execute(
            "SELECT start,end,payload,digest FROM quarters WHERE symbol=? ORDER BY narrative",
            (symbol,),
        ):
            if sha256(payload).hexdigest() != digest:
                raise ValueError("财报缓存校验失败；请重新联网查询。")
            row = json.loads(payload)
            if (row["symbol"], row["start"], row["end"]) != (symbol, start, end):
                raise ValueError("财报缓存身份不符")
            old = result.get((start, end))
            if (
                reasons
                and old
                and old.get("discussion", {}).get("quotes")
                and not row.get("discussion", {}).get("quotes")
                and (old["ocf"], old["capex"], old["filing_url"])
                == (row["ocf"], row["capex"], row["filing_url"])
            ):
                continue
            if (
                old
                and row["checked_at"] < old["checked_at"]
                and not (
                    reasons
                    and row.get("discussion", {}).get("quotes")
                    and (old["ocf"], old["capex"], old["filing_url"])
                    == (row["ocf"], row["capex"], row["filing_url"])
                )
            ):
                continue
            if not reasons:
                row.pop("discussion", None)
            result[start, end] = row
    return result


def _filter(periods, quarter):
    if quarter is None:
        return periods
    year, number = quarter
    return {
        k: v
        for k, v in periods.items()
        if (
            date.fromisoformat(k[1]).year,
            (date.fromisoformat(k[1]).month - 1) // 3 + 1,
        )
        == (year, number)
    }


def answer(root, symbols, quarter, *, offline, user_agent, reasons):
    if (
        not 1 <= len(symbols) <= 2
        or len(set(symbols)) != len(symbols)
        or not all(re.fullmatch("[A-Z]{1,5}(?:[.-][A-Z])?", s) for s in symbols)
    ):
        raise ValueError("请输入一到两个不同的证券代码。")
    if quarter is not None and (len(quarter) != 2 or not 1 <= quarter[1] <= 4):
        raise ValueError("季度范围应为 1 至 4")
    path = _database(root)
    result = dict(
        symbols=symbols,
        period=None,
        rows=[],
        errors={},
        comparable=False,
        mode="offline" if offline else "online",
    )
    get = None if offline else _transport(user_agent)
    issuers = {} if offline else _issuers(get)
    series = {}
    ids = {}
    for symbol in symbols:
        try:
            if offline:
                periods = _local(path, symbol, reasons)
            else:
                cik = issuers.get(symbol.replace(".", "-"))
                if not cik:
                    raise ValueError("SEC 代码表中未找到此公司。")
                ids[symbol] = cik
                if len(set(ids.values())) != len(ids):
                    raise ValueError("两个代码对应同一家发行人，不重复比较。")
                periods = _collect(cik, get)
            selected = _filter(periods, quarter)
            if not selected:
                raise ValueError("没有可核实的单季美元经营现金流及现金资本开支。")
            series[symbol] = selected
        except (
            KeyError,
            ValueError,
            TypeError,
            IndexError,
            OSError,
            sqlite3.Error,
        ) as exc:
            result["errors"][symbol] = str(exc)
    common = (
        set.intersection(*(set(s) for s in series.values()))
        if series and len(series) == len(symbols)
        else set()
    )
    shared = max(common, key=lambda k: k[1]) if common else None
    if shared:
        result["period"] = dict(start=shared[0], end=shared[1])
    for symbol, periods in series.items():
        key = shared or max(periods, key=lambda k: k[1])
        row = dict(periods[key], symbol=symbol)
        row["fcf"] = row["ocf"] - row["capex"]
        if not offline:
            row["cik"] = ids[symbol]
            row["checked_at"] = datetime.now(timezone.utc).isoformat()
            if reasons:
                row["discussion"] = explain(ids[symbol], *key, row["filing_url"], get)
            _save(path, row)
        result["rows"].append(row)
    result["comparable"] = (
        bool(shared)
        and len(symbols) == 2
        and len({r["cik"] for r in result["rows"]}) == 2
    )
    return result

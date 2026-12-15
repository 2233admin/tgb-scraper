"""Read one public market listing. All network I/O goes through the caller's get."""

from datetime import date, datetime, timedelta, timezone
import json
import re
from urllib.parse import urlencode

from .history_market import _AMOUNTS, _one, _trade_row
from .research_docs import _detail_url

HOSTS = frozenset(
    {
        "reportapi.eastmoney.com",
        "datacenter-web.eastmoney.com",
        "query1.finance.yahoo.com",
    }
)
_LIMIT = 20
_REPORTS = {
    "eastmoney-industry": ("industry", "list", 1),
    "eastmoney-strategy": ("strategy", "jg", 2),
}
MODES = {
    "eastmoney-industry": "行业研报目录，仅在第一页最多 20 条记录的标题中匹配关键词，不含正文。",
    "eastmoney-strategy": "策略研报目录，仅在第一页最多 20 条记录的标题中匹配关键词，不含正文。",
    "eastmoney-longhu": "龙虎榜按六位代码或证券简称精确查询；留空查看全市场，仅取最近 20 条明细，保留各条上榜原因。",
    "yahoo-gld": "仅 GLD 黄金 ETF 最近一个月的日线开高低收和成交量，最多返回最新 20 条。",
}


def _load(url, get):
    raw = get(url)
    if not isinstance(raw, bytes):
        raise ValueError("来源未返回字节数据")
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError("来源未返回 JSON 对象")
    return doc


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?)?",
        value,
    ):
        raise ValueError("无效的来源日期")
    day = datetime.fromisoformat(value).date()
    if day > datetime.now(timezone(timedelta(hours=8))).date():
        raise ValueError("来源日期在未来")
    return day


def _page(rows, count, pages):
    if (
        type(count) is not int
        or count < 0
        or type(pages) is not int
        or pages != (count + _LIMIT - 1) // _LIMIT
        or not isinstance(rows, list)
        or len(rows) != min(count, _LIMIT)
        or not all(isinstance(row, dict) for row in rows)
    ):
        raise ValueError("目录条数、页数或记录类型不符")
    return rows


def _unique(rows, field):
    if len({r[field] for r in rows}) != len(rows):
        raise ValueError("来源返回了重复记录")


def _reports(source, term, get):
    kind, path, qtype = _REPORTS[source]
    # Omitting these fields gives HTTP 400; empty values do not impose a date range.
    url = f"https://reportapi.eastmoney.com/report/{path}?qType={qtype}&pageNo=1&pageSize={_LIMIT}&beginTime=&endTime="
    doc = _load(url, get)
    if (
        type(doc["pageNo"]) is not int
        or doc["pageNo"] != 1
        or type(doc["size"]) is not int
        or doc["size"] != _LIMIT
    ):
        raise ValueError("研报目录页码或页大小不符")
    rows = []
    for row in _page(doc["data"], doc["hits"], doc["TotalPage"]):
        detail = _detail_url(kind, row)
        title = row["title"]
        if not detail or not isinstance(title, str) or not title.strip():
            raise ValueError("研报缺少有效详情标识或标题")
        if kind == "industry":
            if row["reportType"] != 3 or type(row["reportType"]) is not int:
                raise ValueError("研报类型与行业目录不符")
            identity = row["infoCode"]
        else:
            if type(row["id"]) is not int or row["id"] <= 0:
                raise ValueError("策略研报标识无效")
            identity = str(row["id"])
        rows.append(
            dict(
                date=_day(row["publishDate"]).isoformat(),
                source_id=identity,
                title=title,
                url=detail,
            )
        )
    _unique(rows, "source_id")
    needle = term.casefold()
    matches = [r for r in rows if needle in r["title"].casefold()]
    scope = f"{MODES[source]}上游目录共 {doc['hits']} 条，本页 {len(rows)} 条，匹配 {len(matches)} 条。"
    return matches, scope, url


def _longhu(term, get):
    params = dict(
        reportName="RPT_DAILYBILLBOARD_DETAILSNEW",
        columns=",".join(
            (
                "SECURITY_CODE",
                "TRADE_DATE",
                "TRADE_ID",
                "SECURITY_NAME_ABBR",
                "EXPLANATION",
                *_AMOUNTS,
            )
        ),
        pageNumber=1,
        pageSize=_LIMIT,
        sortColumns="TRADE_DATE,TRADE_ID",
        sortTypes="-1,-1",
    )
    field = "SECURITY_CODE" if re.fullmatch("[0-9]{6}", term) else "SECURITY_NAME_ABBR"
    if term:
        if field == "SECURITY_NAME_ABBR" and (
            term.isdecimal() or not re.fullmatch(r"[A-Za-z0-9*一-鿿 .\-]{1,32}", term)
        ):
            raise ValueError("请提供六位代码或准确的证券简称")
        params["filter"] = f'({field}="{term}")'
    url = "https://datacenter-web.eastmoney.com/api/data/v1/get?" + urlencode(params)
    doc = _load(url, get)
    scope = MODES["eastmoney-longhu"]
    if (
        doc["success"] is False
        and doc["result"] is None
        and type(doc["code"]) is int
        and doc["code"] == 9201
        and doc.get("message") == "返回数据为空"
    ):
        return [], scope + "上游返回 0 条。", url
    if doc["success"] is not True or type(doc["code"]) is not int or doc["code"] != 0:
        raise ValueError("龙虎榜目录未成功返回")
    page = doc["result"]
    rows = []
    for row in _page(page["data"], page["count"], page["pages"]):
        if term and row[field] != term:
            raise ValueError("龙虎榜记录与指定证券不符")
        record = _trade_row(row, _day(row["TRADE_DATE"]))
        record["url"] = (
            f"https://data.eastmoney.com/stock/lhb,{record['date']},{record['security_code']}.html"
        )
        rows.append(record)
    _unique(rows, "source_id")
    return rows, scope + f"上游共 {page['count']} 条，本页 {len(rows)} 条。", url


def _gld(term, get):
    if term.casefold() not in ("", "gld"):
        raise ValueError("此来源仅支持 GLD 日线")
    url = "https://query1.finance.yahoo.com/v8/finance/chart/GLD?range=1mo&interval=1d"
    chart = _load(url, get)["chart"]
    bar = _one(chart["result"])
    meta = bar["meta"]
    if (
        chart["error"] is not None
        or meta["symbol"] != "GLD"
        or meta["dataGranularity"] != "1d"
        or meta["range"] != "1mo"
        or meta["exchangeTimezoneName"] != "America/New_York"
    ):
        raise ValueError("GLD 代码、周期或时区不符")
    stamps, quote = bar["timestamp"], _one(bar["indicators"]["quote"])
    if not isinstance(stamps, list) or not 1 <= len(stamps) <= 32:
        raise ValueError("GLD 一个月窗口的日线条数无效")
    fields = ("open", "high", "low", "close", "volume")
    if any(
        not isinstance(quote[k], list) or len(quote[k]) != len(stamps) for k in fields
    ):
        raise ValueError("GLD 日线与时间戳长度不符")
    rows = []
    today = datetime.now(timezone.utc).date()
    for i, stamp in enumerate(stamps):
        if type(stamp) is not int or not 0 < stamp <= 253402300799:
            raise ValueError("GLD 时间戳无效")
        dt = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=stamp)
        # A regular NY session bar (EST or EDT) is on the same calendar day in UTC.
        if dt.hour < 5 or dt.date() > today:
            raise ValueError("GLD 交易日无效")
        o, h, low, c, volume = (quote[k][i] for k in fields)
        if (
            any(
                type(v) not in (int, float) or not 0 < v < float("inf")
                for v in (o, h, low, c)
            )
            or not low <= min(o, c) <= max(o, c) <= h
            or type(volume) is not int
            or volume < 0
        ):
            raise ValueError("GLD 日线价格或成交量无效")
        rows.append(
            dict(
                date=dt.date().isoformat(),
                symbol="GLD",
                open=o,
                high=h,
                low=low,
                close=c,
                volume=volume,
                url=url,
            )
        )
    _unique(rows, "date")
    days = [date.fromisoformat(row["date"]) for row in rows]
    if (max(days) - min(days)).days > 31:
        raise ValueError("GLD 日线超出一个月窗口")
    return rows, MODES["yahoo-gld"] + f"上游窗口共 {len(rows)} 条。", url


def query(source, term, get):
    """Return all verified matches in the bounded source window, newest first."""
    if (
        not isinstance(source, str)
        or source not in MODES
        or not isinstance(term, str)
        or len(term) > 128
    ):
        raise ValueError("无效的来源或查询词")
    term = term.strip()
    try:
        if source in _REPORTS:
            rows, scope, url = _reports(source, term, get)
        elif source == "eastmoney-longhu":
            rows, scope, url = _longhu(term, get)
        else:
            rows, scope, url = _gld(term, get)
    except (KeyError, TypeError) as exc:
        raise ValueError(f"{source} 返回的数据结构无效") from exc
    rows.sort(key=lambda r: r["date"], reverse=True)
    return dict(rows=rows, scope=scope, url=url)

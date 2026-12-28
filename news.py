"""新闻源采集：读 sources.json，按 kind 与选择器路由解析（rss/json_list/opencli/cdp_json/cdp_html；
任何带 itemSelector 的配置走 parse_web），落同一套 parquet。

x_search（需 X 授权）跳过。
"""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from pathlib import Path
from time import monotonic
from concurrent.futures import ThreadPoolExecutor
import threading

import feedparser
import httpx
from lxml import html as LH
import pyarrow as pa
import pyarrow.parquet as pq
from newsroom.host_policy import Deferred, HostPolicy, retry_deadline
from nmd_runtime.acquisition_cache import capture
import jin10.mcp_poll as jin10_mcp_poll

from newsroom.temporal import TIME_FIELDS, publication, record_observations
from nmd_runtime.opencli_run import run as run_opencli
from nmd_runtime.scrape import SCHEMA, dedup_rows, open_state

NEWS_BASE_SCHEMA = SCHEMA
for _temporal_field in TIME_FIELDS:
    NEWS_BASE_SCHEMA = NEWS_BASE_SCHEMA.append(pa.field(_temporal_field, pa.string()))
NEWS_SCHEMA = NEWS_BASE_SCHEMA.append(pa.field("body_complete", pa.bool_()))
MCP_FLASH_SCHEMA = NEWS_SCHEMA.append(pa.field("observed_at", pa.string())).append(
    pa.field("mcp_receipt", pa.int64())
)

ROOT = Path(__file__).parent
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
SKIP = {"x_search"}
TENCENT = "cn-tencent-724"
FASTBULL = "cn-fastbull-news"
MKTNEWS = "intl-mktnews-flash"
MICROSOFT = "rss-microsoft-news"
SEC_10K = "us-sec-edgar-10k"
HKEX_REGULATORY = "hk-hkex-regulatory"
METADATA_FEEDS = {SEC_10K, HKEX_REGULATORY}
SEC_ACCESSION = re.compile(r"urn:tag:sec\.gov,2008:accession-number=([0-9]{10}-[0-9]{2}-[0-9]{6})")
SEC_INDEX = re.compile(
    r"https://www\.sec\.gov/Archives/edgar/data/[0-9]+/([0-9]{18})/([0-9-]+)-index\.html?"
)
SEC_UPDATED = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.([0-9]+))?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
SEC_10K = "us-sec-edgar-10k"
HKEX_REGULATORY = "hk-hkex-regulatory"
METADATA_FEEDS = {SEC_10K, HKEX_REGULATORY}
SEC_ACCESSION = re.compile(r"urn:tag:sec\.gov,2008:accession-number=([0-9]{10}-[0-9]{2}-[0-9]{6})")
SEC_INDEX = re.compile(
    r"https://www\.sec\.gov/Archives/edgar/data/[0-9]+/([0-9]{18})/([0-9-]+)-index\.html?"
)
SEC_UPDATED = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.([0-9]+))?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
MICROSOFT_FEED = "https://news.microsoft.com/feed/"
MICROSOFT_ARTICLE = re.compile(
    r"https://news\.microsoft\.com/source/[0-9]{4}/[0-9]{2}/[0-9]{2}/[a-z0-9-]+/"
)
INCOMPLETE_ARTICLE = re.compile(
    r"\[\s*(?:…|\.{3})\s*\]|\b(?:read (?:the )?(?:full|original) (?:article|story)|continue reading)\b",
    re.I,
)
EXACT_DEDUP_SOURCES = {TENCENT, FASTBULL, "cn-cninfo-latest"}
WIRE_FEEDS = {TENCENT, FASTBULL}
VERSIONED_KINDS = {"rss", "json_list", "opencli"}
OBSERVATION_COLUMNS = ("board", "source", "url", "title", "text", "created_at")


def _auto_pipeline(source_id: str, batch_id: str, *, root: Path | None = None) -> None:
    """Push the committed capture into the local pipeline; a failure never fails the poll."""
    import asyncio

    from nmd_runtime import pipeline

    try:
        report = asyncio.run(pipeline.sync(root or ROOT, "news:" + source_id))
    except Exception as exc:
        print(
            f"pipeline skipped for {batch_id}: {type(exc).__name__}: {exc}",
            flush=True,
        )
        return
    print("pipeline " + json.dumps(report, ensure_ascii=False), flush=True)
TENCENT_ARTICLE = re.compile(
    r"https://view\.inews\.qq\.com/a/[A-Za-z0-9_-]+(?:[?#][^\s]*)?"
)
FASTBULL_ARTICLE = re.compile(
    r"https://www\.fastbull\.com/cn/news-?detail/[A-Za-z0-9_-]+(?:[?#][^\s]*)?"
)
WALL_CLOCK = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})?"
)
UTC_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class NonJson(RuntimeError):
    """返回的不是 JSON（登录页/验证页/HTML），需要站点专用解析。"""


class SourceUnavailable(RuntimeError):
    """This source cannot run without an operator-supplied identity."""


def sec_user_agent() -> str:
    agent = os.environ.get("SEC_USER_AGENT", "").strip()
    organization, _, contact = agent.rpartition(" ")
    if (not organization or not re.fullmatch(r"[ -~]+", organization)
            or "mozilla/" in organization.lower()
            or not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", contact)):
        raise SourceUnavailable("set SEC_USER_AGENT to your organization and contact email")
    return agent


# 注册路由：单个站点去 sources.json；批量家族、opencli 网关、cdp 和 X 去下方对应的 EXTRA 分区。
# id 全局唯一，EXTRA 与 sources.json 按 id 合并且 EXTRA 优先，撞 id 会静默覆盖。
# (a) opencli 网关首批：在网关已有命令的单源追加在此。
EXTRA = [
    {
        "id": "oc-eastmoney-kuaixun",
        "name": "东财 · 7x24 快讯",
        "kind": "opencli",
        "config": {"argv": ["eastmoney", "kuaixun", "-f", "json"]},
    },
    {
        "id": "oc-eastmoney-announcement",
        "name": "东财 · 沪深公告",
        "kind": "opencli",
        "config": {
            "argv": ["eastmoney", "announcement", "--limit", "100", "-f", "json"]
        },
    },
    {
        "id": "oc-36kr-news",
        "name": "36氪 · 最新",
        "kind": "opencli",
        "config": {"argv": ["36kr", "news", "-f", "json"]},
    },
    {
        "id": "oc-aibase-news",
        "name": "AIbase · 日报",
        "kind": "opencli",
        "config": {"argv": ["aibase", "news", "-f", "json"]},
    },
    {
        "id": "oc-ths-hotrank",
        "name": "同花顺 · 热股榜",
        "kind": "opencli",
        "config": {"argv": ["ths", "hot-rank", "-f", "json"]},
    },
    {
        "id": "oc-bloomberg-markets",
        "name": "彭博 · 市场",
        "kind": "opencli",
        "config": {"argv": ["bloomberg", "markets", "-f", "json"]},
    },
    {
        "id": "oc-hackernews-top",
        "name": "Hacker News · Top",
        "kind": "opencli",
        "config": {"argv": ["hackernews", "top", "-f", "json"]},
    },
    # (b) cdp_json 分区：走 cdp 抓 JSON 的源追加在此。
    {
        "id": "cn-xueqiu-hot",
        "name": "雪球 · 热门动态",
        "kind": "cdp_json",
        "config": {
            "domain": "xueqiu.com",
            "url": "https://www.xueqiu.com/statuses/hot/listV2.json?since_id=-1&max_id=-1&size=20",
            "itemsPath": "items",
            "titlePaths": ["original_status.title"],
            "summaryPaths": ["original_status.text"],
            "publishedAtPath": "original_status.created_at",
            "publishedAtUnit": "epoch_ms",
            "urlTemplate": "https://xueqiu.com/statuses/{raw:id}",
        },
    },
]

# (c) X 分区：加 X 账号改 X_WATCH，加 X 新流在下方两行追加。
X_WATCH = [
    "Reuters",
    "zerohedge",
    "Isalmwp",
    "LMDFinance",
    "NekoStranding",
    "nehalzzzz1",
    "cryptoxiao",
    "Balder13946731",
    "akitabtc",
    "LumaoDoggie",
    "solavia_A",
    "DeItaone",
    "FirstSquawk",
    "EliasVanceQuant",
    "LabSpeculation",
    "shtanga0x",
    "Boywus",
    "yourQuantGuy",
    "UST_mean",
    "0xDC_MA",
    "gch_enbsbxbs",
    "ApriloneHS",
    "Metabape",
    "brucexu_eth",
]

EXTRA += [
    {
        "id": f"x-{u.lower()}",
        "name": f"X · {u}",
        "kind": "opencli",
        "config": {
            "argv": ["twitter", "tweets", u, "-f", "json"],
            "urlTemplate": f"https://x.com/{u}/status/{{raw:id}}",
        },
    }
    for u in X_WATCH
]
EXTRA += [
    {
        "id": "x-following",
        "name": "X · 关注流",
        "kind": "opencli",
        "config": {
            "argv": ["twitter", "timeline", "--type", "following", "-f", "json"],
            "urlTemplate": "https://x.com/{raw:author}/status/{raw:id}",
        },
    }
]
# (d) opencli 批量家族：Crypto、A 股等同类批量源在此追加。
EXTRA += [
    {
        "id": f"oc-{n}",
        "name": f"Crypto · {n}",
        "kind": "opencli",
        "config": {"argv": argv},
    }
    for n, argv in [
        ("coingecko-trending", ["coingecko", "trending", "-f", "json"]),
        ("coingecko-global", ["coingecko", "global", "-f", "json"]),
        ("defillama-protocols", ["defillama", "protocols", "-f", "json"]),
        ("coingecko-derivatives", ["coingecko", "derivatives", "-f", "json"]),
    ]
]
for _s in EXTRA:
    # 快照类源无条目时间：用抓取时刻。
    if _s["id"] in {
        "oc-coingecko-trending",
        "oc-coingecko-global",
        "oc-coingecko-derivatives",
    }:
        _s["config"]["useObservedAt"] = True
EXTRA += [
    {"id": f"oc-{n}", "name": f"A股 · {n}", "kind": "opencli", "config": {"argv": argv}}
    for n, argv in [
        ("longhu", ["eastmoney", "longhu", "-f", "json"]),
        ("money-flow", ["eastmoney", "money-flow", "-f", "json"]),
        ("convertible", ["eastmoney", "convertible", "-f", "json"]),
        ("etf", ["eastmoney", "etf", "-f", "json"]),
    ]
]
EXTRA += [
    {
        "id": "oc-northbound",
        "name": "北向资金 · 分钟",
        "kind": "opencli",
        "config": {"argv": ["eastmoney", "northbound", "-f", "json"]},
    }
]
# (e) json_api 分区：巨潮类 JSON 接口源追加在此。
EXTRA += [
    {
        "id": "cn-bjse-announcements",
        "name": "北交所 · 公告",
        "kind": "json_list",
        "config": {
            "url": "http://www.cninfo.com.cn/new/hisAnnouncement/query",
            "mode": "json_api",
            "headers": {
                "accept": "*/*",
                "x-requested-with": "XMLHttpRequest",
                "referer": "http://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search",
            },
            "bodyForm": {
                "pageNum": "1",
                "pageSize": "30",
                "column": "bjse",
                "tabName": "fulltext",
                "plate": "bj",
                "stock": "",
                "searchkey": "",
                "secid": "",
                "category": "",
                "trade": "",
                "seDate": "",
                "sortName": "",
                "sortType": "",
                "isHLtitle": "true",
            },
            "itemsPath": "announcements",
            "titlePaths": ["announcementTitle"],
            "summaryTemplate": "{raw:secName}（{raw:secCode}）",
            "publishedAtPath": "announcementTime",
            "publishedAtUnit": "epoch_ms",
            "externalIdPath": "announcementId",
            "urlTemplate": "http://static.cninfo.com.cn/{raw:adjunctUrl}",
        },
    }
]
# (f) AI rss 批量：新增 AI rss 源在下方列表追加，hf-blog 正文补丁循环紧随其后勿动。
EXTRA += [
    {"id": n, "name": f"AI · {n}", "kind": "rss", "config": {"feedUrl": u}}
    for n, u in [
        ("openai-news", "https://openai.com/news/rss.xml"),
        ("deepmind-blog", "https://deepmind.google/blog/rss.xml"),
        ("hf-blog", "https://huggingface.co/blog/feed.xml"),
        ("qbitai", "https://www.qbitai.com/feed"),
    ]
]
for _s in EXTRA:
    if _s["id"] in {"hf-blog", "deepmind-blog"}:
        _s["config"]["bodyFromUrl"] = True
# (g) 热榜 opencli：新增热榜类网关源在此追加。
EXTRA += [
    {"id": n, "name": f"热榜 · {n}", "kind": "opencli", "config": {"argv": argv}}
    for n, argv in [
        ("toutiao", ["toutiao", "hot", "-f", "json"]),
        ("weibo", ["weibo", "hot", "-f", "json"]),
    ]
]
for _s in EXTRA:
    # 热榜无条目时间：用抓取时刻，语义为上榜时刻。
    if _s["id"] == "toutiao":
        _s["config"]["useObservedAt"] = True
# (h) 政策与 cdp_html：gov-policy 及走 cdp 抓 HTML 的源追加在此。
EXTRA += [
    {
        "id": "oc-gov-policy",
        "name": "国务院 · 政策文件",
        "kind": "opencli",
        "config": {"argv": ["gov-policy", "recent", "-f", "json"]},
    },
]

# 实时行情端点（无凭证公开 API）。均为 dict 单条回包，走 json_list。
_OKX = "https://www.okx.com"
EXTRA += [
    {
        "id": "mkt-okx-btc-ticker",
        "name": "OKX · BTC-USDT-SWAP 行情",
        "kind": "json_list",
        "interval_minutes": 5,
        "config": {
            "accessTier": "official",
            "url": f"{_OKX}/api/v5/market/ticker?instId=BTC-USDT-SWAP",
            "itemsPath": "data",
            "titlePaths": ["instId"],
            "summaryTemplate": "last={raw:last} bid={raw:bidPx} ask={raw:askPx} vol24h={raw:vol24h} high24h={raw:high24h} low24h={raw:low24h}",
            "publishedAtPath": "ts",
            "publishedAtUnit": "epoch_ms",
            "externalIdPath": "instId",
        },
    },
    {
        "id": "mkt-okx-btc-funding",
        "name": "OKX · BTC 资金费率",
        "kind": "json_list",
        "interval_minutes": 5,
        "config": {
            "accessTier": "official",
            "url": f"{_OKX}/api/v5/public/funding-rate?instId=BTC-USDT-SWAP",
            "itemsPath": "data",
            "titlePaths": ["instId"],
            "summaryTemplate": "fundingRate={raw:fundingRate} premium={raw:premium} next={raw:nextFundingRate} fundingTime={raw:fundingTime}",
            "publishedAtPath": "ts",
            "publishedAtUnit": "epoch_ms",
            "externalIdPath": "instId",
        },
    },
    {
        "id": "mkt-okx-btc-oi",
        "name": "OKX · BTC 持仓量",
        "kind": "json_list",
        "interval_minutes": 5,
        "config": {
            "accessTier": "official",
            "url": f"{_OKX}/api/v5/public/open-interest?instId=BTC-USDT-SWAP",
            "itemsPath": "data",
            "titlePaths": ["instId"],
            "summaryTemplate": "oi={raw:oi} oiCcy={raw:oiCcy} oiUsd={raw:oiUsd}",
            "publishedAtPath": "ts",
            "publishedAtUnit": "epoch_ms",
            "externalIdPath": "instId",
        },
    },
    {
        "id": "mkt-em-margin-600519",
        "name": "东财 · 两融余额（示例股 600519）",
        "kind": "json_list",
        "interval_minutes": 15,
        "config": {
            "accessTier": "contractless",
            "url": "https://datacenter-web.eastmoney.com/api/data/v1/get?reportName=RPTA_WEB_RZRQ_GGMX&columns=ALL&filter=(SCODE%3D%22600519%22)&sortColumns=DATE&sortTypes=-1&pageNumber=1&pageSize=3&source=WEB",
            "headers": {"referer": "https://data.eastmoney.com/rzrq/"},
            "itemsPath": "result.data",
            "titlePaths": ["SECNAME"],
            "summaryTemplate": "{raw:SECUCODE} rzrqYe={raw:RZRQYE} rzYe={raw:RZYE} rqYe={raw:RQYE} rzBuy={raw:RZMRE} close={raw:SPJ}",
            "publishedAtPath": "DATE",
            "publishedAtUtcOffset": "+08:00",
            "externalIdPath": "SECUCODE",
        },
    },
    {
        "id": "mkt-okx-btc-candles-1h",
        "name": "OKX · BTC 永续 1H K 线",
        "kind": "json_list",
        "interval_minutes": 5,
        "config": {
            "accessTier": "official",
            "url": "https://www.okx.com/api/v5/market/candles?instId=BTC-USDT-SWAP&bar=1H&limit=3",
            "itemsPath": "data",
            "arrayColumns": ["ts", "o", "h", "l", "c", "vol", "volCcy", "volCcyQuote", "confirm"],
            "titlePaths": ["confirm"],
            "summaryTemplate": "BTC-USDT-SWAP 1H o={raw:o} h={raw:h} l={raw:l} c={raw:c} vol={raw:vol} volCcy={raw:volCcy}",
            "publishedAtPath": "ts",
            "publishedAtUnit": "epoch_ms",
            "externalIdPath": "ts",
        },
    },
    {
        "id": "mkt-okx-btc-lsr",
        "name": "OKX · BTC 多空账户比",
        "kind": "json_list",
        "interval_minutes": 5,
        "config": {
            "accessTier": "official",
            "url": "https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio?ccy=BTC&period=5m",
            "itemsPath": "data",
            "arrayColumns": ["ts", "ratio"],
            "titlePaths": ["ratio"],
            "summaryTemplate": "BTC 5m long/short account ratio={raw:ratio}",
            "publishedAtPath": "ts",
            "publishedAtUnit": "epoch_ms",
            "externalIdPath": "ts",
        },
    },
    {
        "id": "mkt-binance-btc-klines-1h",
        "name": "Binance · BTC 现货 1H K 线",
        "kind": "json_list",
        "interval_minutes": 5,
        "config": {
            "accessTier": "official",
            "url": "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=3",
            "arrayColumns": ["openTime", "o", "h", "l", "c", "vol", "closeTime", "quoteVol", "trades", "takerBase", "takerQuote", "ignore"],
            "titlePaths": ["trades"],
            "summaryTemplate": "BTCUSDT 1h o={raw:o} h={raw:h} l={raw:l} c={raw:c} vol={raw:vol} quoteVol={raw:quoteVol} trades={raw:trades}",
            "publishedAtPath": "openTime",
            "publishedAtUnit": "epoch_ms",
        },
    },
    {
        "id": "mkt-ust-curve",
        "name": "美债 · 日度收益率曲线",
        "kind": "json_list",
        "interval_minutes": 15,
        "config": {
            "accessTier": "official",
            "url": "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/2026/all?type=daily_treasury_yield_curve&field_tdr_date_value=2026&page&_format=csv",
            "mode": "csv_rows",
            "titlePaths": ["Date"],
            "summaryTemplate": "1M={raw:1 Mo} 3M={raw:3 Mo} 2Y={raw:2 Yr} 5Y={raw:5 Yr} 10Y={raw:10 Yr} 20Y={raw:20 Yr} 30Y={raw:30 Yr}",
            "publishedAtPath": "Date",
        },
    },
    {
        "id": "mkt-us-cpi",
        "name": "美国 · CPI-U 月度",
        "kind": "json_list",
        "interval_minutes": 15,
        "config": {
            "accessTier": "official",
            "url": "https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0?startyear=2026&endyear=2026",
            "itemsPath": "Results.series.0.data",
            "titlePaths": ["periodName"],
            "summaryTemplate": "CPI-U {raw:year}-{raw:period} = {raw:value} latest={raw:latest}",
            "publishedAtPath": "year",
        },
    },
    {
        "id": "mkt-em-index-quotes",
        "name": "腾讯 · A股指数快照",
        "kind": "json_list",
        "interval_minutes": 15,
        "config": {
            "accessTier": "contractless",
            "url": "https://qt.gtimg.cn/q=s_sh000001,s_sz399001,s_sh000300",
            "mode": "text_rows",
            "linePattern": r'v_s_\w+="([^"]*)"',
            "arrayColumns": ["market", "name", "code", "close", "chg", "pct", "volHand", "volWan", "", "turnover", "type"],
            "titlePaths": ["name"],
            "summaryTemplate": "{raw:name}({raw:code}) close={raw:close} pct={raw:pct}% chg={raw:chg} vol={raw:volWan}万 turnover={raw:turnover}亿",
            "useObservedAt": True,
        },
    },
]


def code_of(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


def _null_publication() -> dict:
    return {k: None for k in TIME_FIELDS}

_CHINA_IDS: set[str] | None = None


def _china_ids() -> set[str]:
    global _CHINA_IDS
    if _CHINA_IDS is None:
        _CHINA_IDS = set()
        try:
            taxonomy = json.loads(
                (ROOT / "catalog" / "classification.json").read_text(encoding="utf-8")
            )
            for ids in (taxonomy.get("markets", {}).get("china") or {}).values():
                _CHINA_IDS.update(ids)
        except Exception:
            pass
    return _CHINA_IDS


def _source_offset(src: dict) -> str | None:
    cfg = src.get("config") or {}
    tz = cfg.get("timezone") or cfg.get("publishedAtUtcOffset")
    if isinstance(tz, str) and tz:
        return tz
    sid = str(src.get("id", ""))
    # china 归类或 cn- 前缀源按 +08:00 解释无时区墙钟；其余源不猜时区。
    china = _china_ids()
    if sid in china or sid.removeprefix("oc-") in china or sid.startswith("cn-"):
        return "+08:00"
    return None


def _now_observed_at() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _mark_discovery(
    item: dict, origin_key: str | None, observed_at: str | None = None
) -> dict:
    item["_observed_at"] = observed_at or _now_observed_at()
    if origin_key:
        item["_origin_key"] = origin_key
    return item


def _stable_url_key(url: str, *untrusted: str) -> str | None:
    if not url or not url.startswith("http") or url in untrusted:
        return None
    return f"url:{url}"


def row(source: str, url: str, title: str, text: str, ts: str, kind: str) -> dict:
    m = re.match(r"^(\d{2})-(\d{2})\s+(\d{2}:\d{2})$", ts or "")
    if m:
        ts = f"{time.strftime('%Y')}-{m.group(1)}-{m.group(2)} {m.group(3)}"
    item = {
        "code": code_of(url or f"{title}|{ts}"),
        "url": url,
        "board": source,
        "title": title,
        "floor": 1,
        "uid": "",
        "author": "",
        "created_at": ts,
        "text": text,
        "n_img": 0,
        "source": kind,
    }
    item.update(_null_publication())
    return item


def fetch_text(client: httpx.Client, url: str, limit: int = 3000) -> str:
    """RSS 没带正文时，抓文章页取 <p>。失败返回空串，不让整源失败。"""
    try:
        r = client.get(url, timeout=20)
        r.raise_for_status()
        doc = LH.fromstring(r.content)

    except Exception:  # noqa: BLE001
        return ""
    ps = doc.xpath("//p")
    txt = re.sub(
        r"\s+", " ", " ".join("".join(p.itertext()).strip() for p in ps)
    ).strip()
    return txt[:limit]


def fetch_article_body(client: httpx.Client, url: str, feed_title: str, selector: str) -> str | None:
    """bodyFromUrl 详情抓取：200/html、单 h1 与 feed 标题一致、正文按
    bodySelector（缺省块级元素）提取。任何不符返回 None，不落错误文本。"""
    try:
        r = client.get(url, timeout=20)
        r.raise_for_status()
        mime = r.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if not mime.startswith("text/html"):
            return None
        doc = LH.fromstring(r.content)
        h1s = doc.cssselect("h1")
        # feed 标题常带 "作者: 正文" 前缀或多余空白：规范化后互为子串即视为同文。
        norm = lambda s: " ".join(s.split())
        title_ok = h1s and norm(h1s[0].text_content()) and (
            norm(h1s[0].text_content()) == norm(feed_title)
            or norm(h1s[0].text_content()) in norm(feed_title)
            or norm(feed_title) in norm(h1s[0].text_content())
        )
        if not title_ok:
            return None
        nodes = doc.cssselect(selector) if selector else []
        if nodes:
            text = "\n".join(" ".join(n.text_content().split()) for n in nodes).strip()
        else:
            containers = doc.cssselect("[class*='blog-content']") or doc.cssselect("main")
            if len(containers) != 1:
                return None
            parts = containers[0].cssselect("p, h1, h2, h3, h4, li, blockquote")
            text = "\n".join(" ".join(x.text_content().split()) for x in parts).strip()
        return text or None
    except Exception:  # noqa: BLE001
        return None


def fill_rss_bodies(rows: list, client: httpx.Client, src: dict | None = None, max_workers: int = 8) -> int:
    """只给真正的新行抓正文；seen 里已有的行在主循环过滤掉了，到不了这里。
    bodyFromUrl 源走详情抓取（标题校验、body_complete）；其余走 <p> 兜底。
    详情页失败行保留列表信息（text 空），不落错误文本。"""
    missing = [r for r in rows if not r["text"] and r.get("url")]
    if not missing:
        return 0
    detail = bool(src and (src.get("config") or {}).get("bodyFromUrl"))
    selector = (src.get("config") or {}).get("bodySelector") or "" if src else ""
    urls = list(dict.fromkeys(r["url"] for r in missing))

    def _fetch(url: str) -> str | None:
        if not detail:
            return fetch_text(client, url) or None
        title = next((r.get("title") or "" for r in missing if r["url"] == url), "")
        return fetch_article_body(client, url, title, selector)

    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        bodies = dict(zip(urls, ex.map(_fetch, urls)))
    done = 0
    for r in missing:
        body = bodies[r["url"]]
        if body:
            r["text"] = body
            if detail:
                r["body_complete"] = True
            done += 1
    return done


def microsoft_detail(client: httpx.Client, url: str) -> dict | None:
    try:
        r = client.get(url, timeout=10, follow_redirects=False)
        mime = r.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if r.status_code != 200 or mime != "text/html":
            return None
        doc = LH.fromstring(
            r.content,
            parser=LH.HTMLParser(encoding=r.encoding or "utf-8", no_network=True),
        )
        if doc.xpath("//head/link[@rel='canonical']/@href") != [url]:
            return None
        headings = doc.cssselect("main h1")
        bodies = doc.cssselect("main section.mssrc-legacy .column--content")
        if (
            len(headings) != 1
            or len(bodies) != 1
            or doc.xpath("//head/link[@rel='next']")
        ):
            return None
        body = bodies[0]
        if any(
            node.xpath("ancestor-or-self::*[@hidden or @aria-hidden='true']")
            for node in (headings[0], body)
        ):
            return None
        if body.cssselect(
            "[aria-label='ellipsis'], [rel='next'], .page-links, .read-more, .more-link"
        ):
            return None
        for node in body.cssselect("script, style, [hidden], [aria-hidden='true']"):
            node.drop_tree()
        for node in body.cssselect("br, p, li, h2, h3, h4, h5, h6, td, th, blockquote"):
            node.tail = "\n" + (node.tail or "")
        title = headings[0].text_content().strip()
        text = body.text_content().strip()
        if not title or not text or INCOMPLETE_ARTICLE.search(text):
            return None
    except (httpx.HTTPError, LH.etree.LxmlError, LookupError, ValueError):
        return None
    stamps = doc.xpath("//head/meta[@property='article:published_time']/@content")
    stamp = stamps[0] if len(stamps) == 1 else ""
    try:
        if (
            not WALL_CLOCK.fullmatch(stamp)
            or datetime.fromisoformat(stamp).tzinfo is None
        ):
            stamp = None
    except ValueError:
        stamp = None
    item = row(MICROSOFT, url, title, text, stamp, "html")
    if stamp:
        try:
            item.update(
                dict(publication(stamp, field="article:published_time", kind="html"))
            )
        except (ValueError, TypeError):
            pass
    item["code"] = code_of(
        json.dumps((MICROSOFT, "html", url, title, text, stamp), ensure_ascii=False)
    )
    item["body_complete"] = True
    # 走到这里的正文已证实完整（单 h1/单正文/无分页/无省略/无占位）：设 _body_at。
    observed = _now_observed_at()
    _mark_discovery(item, f"url:{url}", observed)
    item["_body_at"] = observed
    return item


def microsoft_rss_code(url: str, title: str, text: str, stamp: str) -> str:
    return code_of(
        json.dumps((MICROSOFT, "rss", url, title, text, stamp), ensure_ascii=False)
    )


def microsoft_rss_history(outdir: Path) -> dict:
    history = {}
    columns = ["board", "source", "url", "code", "title", "text", "created_at"]
    parts = re.compile(rf"part-.*-{MICROSOFT}(?:-[0-9a-f]{{32}})?\.parquet")
    try:
        for path in outdir.rglob(f"part-*-{MICROSOFT}*.parquet"):
            if not parts.fullmatch(path.name):
                continue
            with pq.ParquetFile(path) as part:
                if not set(columns).issubset(part.schema_arrow.names):
                    return {}
                for batch in part.iter_batches(columns=columns):
                    for old in batch.to_pylist():
                        if old["board"] != MICROSOFT or old["source"] != "rss":
                            continue
                        url, code = old["url"], old["code"]
                        signature = old["title"], old["text"], old["created_at"]
                        if (
                            not isinstance(url, str)
                            or not url
                            or not all(isinstance(v, str) for v in signature)
                        ):
                            continue
                        legacy = code == code_of(url)
                        if legacy or code == microsoft_rss_code(url, *signature):
                            history.setdefault(url, set()).add((signature, legacy))
    except (OSError, ValueError):
        return {}
    return history


def already_observed_microsoft_rss(signature: tuple, prior: set) -> bool:
    title, text, stamp = signature
    for (old_title, old_text, old_stamp), legacy in prior:
        if (title, text) != (old_title, old_text):
            continue
        if stamp == old_stamp:
            return True
        # Old RSS parts recorded minutes only; finer precision is not an update.
        if legacy and (
            not stamp
            or not old_stamp
            or (len(old_stamp) == 16 and old_stamp == stamp[:16])
        ):
            return True
    return False


def observation(item: dict) -> tuple:
    return tuple(item[column] for column in OBSERVATION_COLUMNS)


def version_code(item: dict) -> str:
    payload = json.dumps(observation(item), ensure_ascii=False, separators=(",", ":"))
    return "nv1:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def seen_code(db, code: str) -> bool:
    return (
        db.execute("SELECT 1 FROM seen WHERE code = ? LIMIT 1", (code,)).fetchone()
        is not None
    )


def frozen_version_code(signature: tuple) -> str:
    sid, kind, url, title, text, stamp = signature
    if sid == MKTNEWS:
        fields = (sid, url, title, text, stamp)
    else:
        fields = (sid, kind, url, title, text, stamp or None)
    return code_of(json.dumps(fields, ensure_ascii=False))


def seen_frozen_version(db, item: dict) -> bool:
    code = frozen_version_code(observation(item))
    return (
        db.execute(
            "SELECT 1 FROM seen WHERE code = ? AND floor = 1 AND board = ?",
            (code, item["board"]),
        ).fetchone()
        is not None
    )


def has_legacy_url(db, sid: str, code: str) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM seen WHERE code = ? AND floor = 1 AND board IN (?, 'bbs')",
            (code, sid),
        ).fetchone()
        is not None
    )


def legacy_history(outdir: Path, sid: str, codes: set, microsoft_urls: set) -> dict:
    """Scan old parts for exact evidence that a versioned row was already stored."""
    history: dict = {}
    columns = ["code", *OBSERVATION_COLUMNS]
    part_name = re.compile(
        rf"part-.*-{re.escape(sid)}(?:-[0-9a-f]{{32}})?\.parquet"
    )
    for path in outdir.glob(f"*/part-*-{sid}*.parquet"):
        if not part_name.fullmatch(path.name):
            continue
        try:
            table = pq.read_table(path, columns=columns, partitioning=None)
        except (pa.ArrowInvalid, OSError):
            continue
        for item in table.to_pylist():
            signature = observation(item)
            if not all(signature):
                continue
            _, kind, url, *_ = signature
            url_only = item["code"] in codes or item["code"] == code_of(signature[2])
            frozen_rss = (
                kind == "rss"
                and url in microsoft_urls
                and item["code"] == frozen_version_code(signature)
            )
            if not (url_only or frozen_rss):
                continue
            history.setdefault(signature[:3], set()).add((signature[3:], url_only))
    return history


def _obs_keys(db, sid: str) -> set:
    db.execute("CREATE TABLE IF NOT EXISTS versioned_obs(board TEXT, key TEXT)")
    obs = db.execute("SELECT key FROM versioned_obs WHERE board = ?", (sid,)).fetchall()
    return {r[0] for r in obs if not r[0].startswith("u:")}


def _history_index(outdir: Path, sid: str, codes: set, microsoft_urls: set) -> dict:
    history = {}
    for key, evidence in legacy_history(outdir, sid, codes, microsoft_urls).items():
        history[key] = list(evidence)
    return history


def _replayed_content(db, sid: str, item: dict) -> str | None:
    """同 url+title+text 已落盘过时返回旧 created_at，否则 None。"""
    row = db.execute(
        "SELECT created_at FROM versioned_urls WHERE board = ? AND url = ?"
        " AND COALESCE(title,'') = ? AND COALESCE(text,'') = ?"
        " ORDER BY created_at DESC LIMIT 1",
        (sid, item["url"], item.get("title") or "", item.get("text") or ""),
    ).fetchone()
    return row[0] if row else None


def _coarser_replay(new: str, old: str | None) -> bool:
    """普通行回放判定：同内容跨轮重放不落新行，除非时间更精或倒退。

    滤：同串重放、精度降级（新串更短）、同精度时间前进。
    落：空时间戳（missing 行）、更精（新串更长）、同精度时间倒退
    （晚到的早期观察，如 updated 02 先落、original 01 后到）。
    vcode 完全相同的重放由 exact 集合先行过滤。
    """
    if not old or not old.strip():
        return False
    if not new or not new.strip():
        return False
    if len(new) > len(old):
        return False  # 更精的时间戳是新观察
    try:
        newer = datetime.fromisoformat(new).replace(tzinfo=None)
        older = datetime.fromisoformat(old).replace(tzinfo=None)
    except ValueError:
        return new >= old
    return newer >= older


def new_observations(rows: list, db, sid: str, outdir: Path) -> list:
    """版本化源：按 (board, source, url, title, text, created_at) 全签名判定新观察。"""
    db.execute(
        "CREATE TABLE IF NOT EXISTS versioned_urls"
        "(board TEXT, url TEXT, title TEXT, text TEXT, created_at TEXT)"
    )
    unique: dict = {}
    for item in rows:
        legacy_code = item["code"]
        vcode = version_code(item)
        item["_vcode"] = vcode
        if (
            item.get("_calendar_values")
            or item.get("_microsoft_detail")
            or item.get("_published_revision")
        ):
            # 版本化行（日历多版本/微软详情/已发布链接的跨轮修订）用 vcode
            # 区分同 url 的版本；批内首发行保留 url_code，共享 seen。
            item["code"] = vcode
        unique.setdefault(vcode, (item, legacy_code))
    candidates = [item for item, _ in unique.values()]
    db.execute("CREATE TABLE IF NOT EXISTS versioned_obs(board TEXT, key TEXT)")
    exact = _obs_keys(db, sid)
    if sid == MKTNEWS and candidates:
        db.execute(
            "CREATE TABLE IF NOT EXISTS mktnews_links(url TEXT PRIMARY KEY)"
        )
        candidates = dedup_mktnews(candidates, db, exact)
    # dedup_mktnews 在判定 published 修订链后打标；code 决策（上面 875-882
    # 先于 dedup 执行）在这里补应用到打标的行。
    for item in candidates:
        if item.get("_published_revision"):
            item["code"] = item["_vcode"]
    pending: list = []
    old_codes: set = set()
    microsoft_urls: set = set()
    for item in candidates:
        if item["_vcode"] in exact:
            continue
        if item["url"]:
            old_ca = _replayed_content(db, sid, item)
            versioned_row = (
                item["code"] == item["_vcode"]
                or item["code"] != code_of(item["url"])
            )
            if (
                old_ca is not None
                and not versioned_row
                and _coarser_replay(item.get("created_at") or "", old_ca)
            ):
                # 普通 url_code 行的同 url+title+text 跨轮回放不算新观察；
                # 版本化行（nv1 码）由全签名判重。
                # 版本证据由 record_observations 记入 news_time_versions。
                continue
        if (item.get("_calendar_values") or item.get("_microsoft_detail")) and seen_frozen_version(db, item):
            continue
        old_code = unique[item["_vcode"]][1]
        if item["url"] and has_legacy_url(db, sid, old_code):
            old_codes.add(old_code)
        if item.get("_microsoft_detail"):
            microsoft_urls.add(item["url"])
        pending.append(item)
    if not old_codes:
        return pending
    history = _history_index(outdir, sid, old_codes, microsoft_urls)
    admitted: list = []
    for item in pending:
        old_code = unique[item["_vcode"]][1]
        if item["url"] and old_code in old_codes and not item.get("_microsoft_detail"):
            signature = observation(item)
            title, text, stamp = signature[3:]
            prior = [old for old, _ in history.get(signature[:3], ())]
            if (title, text, stamp) in prior:
                continue
            if sid == MICROSOFT and not prior and not item.get("_microsoft_detail"):
                # url 已注册（legacy seen）但历史里没有任何证据行：rss 占位不落盘，
                # 等 html 详情抓到真实正文再落。
                continue
            stamps = [old[2] for old in prior if old[:2] == (title, text)]
            if (
                sid == MICROSOFT
                and stamps
                and stamp
                and any(stamp.startswith(old) for old in stamps if len(old) == 16)
            ):
                # 旧行只有分钟级时间戳，feed 的秒级时间戳是同一观察的展开。
                continue
        if item["url"] and has_legacy_url(db, sid, old_code):
            signature = observation(item)
            prior = history.get(signature[:3], ())
            if any(old == signature[3:] for old, _ in prior):
                continue
        if item.get("_microsoft_detail"):
            signature = observation(item)
            title, text, stamp = signature[3:]
            prior = history.get(signature[:3], ())
            if not prior or any(
                url_only
                and (title, text) == (old_title, old_text)
                and (
                    not stamp
                    or not old_stamp
                    or (len(old_stamp) == 16 and old_stamp == stamp[:16])
                )
                for (old_title, old_text, old_stamp), url_only in prior
            ):
                continue
        admitted.append(item)
    return admitted


_VALID_MONTH = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])(?:$|[^0-9])")


def news_month_bucket(item: dict) -> str:
    """按行内 created_at 字面前缀分月桶；绝不对无时区时间做时区换算。"""
    raw = item.get("created_at") or ""
    if isinstance(raw, str):
        m = _VALID_MONTH.match(raw.strip())
        if m:
            return f"{m.group(1)}-{m.group(2)}"
    return "unknown"


def partition_rows_by_month(rows: list[dict]) -> dict[str, list[dict]]:
    """将一批新闻行按各自 created_at 月份分桶，保留桶内相对顺序。"""
    buckets: dict[str, list[dict]] = {}
    for item in rows:
        buckets.setdefault(news_month_bucket(item), []).append(item)
    return buckets


class RssFeedCache:
    """单轮运行的线程安全 RSS feedUrl 抓取缓存（single-flight，去重同 URL 请求）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[bytes, str]] = {}
        self._inflight: dict[str, threading.Event] = {}

    def fetch(self, feed_url: str, client: httpx.Client) -> tuple[bytes, str]:
        while True:
            with self._lock:
                cached = self._entries.get(feed_url)
                if cached is not None:
                    return cached
                event = self._inflight.get(feed_url)
                if event is None:
                    event = threading.Event()
                    self._inflight[feed_url] = event
                    owner = True
                else:
                    owner = False
            if not owner:
                event.wait()
                continue
            try:
                r = client.get(feed_url, timeout=25)
                r.raise_for_status()
                result = (r.content, str(r.url))
            except Exception:
                with self._lock:
                    self._inflight.pop(feed_url, None)
                    event.set()
                raise
            with self._lock:
                self._entries[feed_url] = result
                self._inflight.pop(feed_url, None)
                event.set()
            return result


def recover_versioned_news(db, outdir: Path, sid: str) -> None:
    """从 pending part（崩溃残留）补登 seen/versioned_obs。"""
    db.execute(
        "CREATE TABLE IF NOT EXISTS pending_news_parts(source TEXT PRIMARY KEY, path TEXT NOT NULL)"
    )
    found = db.execute(
        "SELECT path FROM pending_news_parts WHERE source = ?", (sid,)
    ).fetchone()
    if not found:
        return
    relative = found[0]
    name = re.compile(
        f"(?:[0-9]{{4}}-[0-9]{{2}}|unknown)/part-[0-9]{{8}}-[0-9]{{6}}-{re.escape(sid)}-[0-9a-f]{{32}}\\.parquet"
    )
    if not name.fullmatch(relative):
        raise ValueError(f"invalid pending news path for {sid}: {relative}")
    part_path = outdir / relative
    if not part_path.exists():
        db.execute("DELETE FROM pending_news_parts WHERE source = ?", (sid,))
        db.commit()
        return
    with pq.ParquetFile(part_path) as part:
        cols = ["board", "code", "url", "title", "text"]
        if "created_at" in part.schema_arrow.names:
            cols.append("created_at")
        rows = part.read(columns=cols).to_pylist()
    if rows and any(
        r.get("board") != sid
        or "url" not in r
        or not isinstance(r.get("code"), str)
        or not re.fullmatch(r"(?:nv1:[0-9a-f]{64}|[0-9a-f]{12})", r["code"])
        for r in rows
    ):
        raise ValueError(f"invalid pending news part for {sid}: {relative}")
    db.executemany(
        "INSERT OR IGNORE INTO seen VALUES (?, ?, ?)", [(r["code"], 1, sid) for r in rows]
    )
    db.execute("CREATE TABLE IF NOT EXISTS versioned_obs(board TEXT, key TEXT)")
    db.executemany(
        "INSERT INTO versioned_obs VALUES (?, ?)",
        [(sid, r["code"]) for r in rows],
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS versioned_urls"
        "(board TEXT, url TEXT, title TEXT, text TEXT, created_at TEXT)"
    )
    db.executemany(
        "INSERT INTO versioned_urls VALUES (?, ?, ?, ?, ?)",
        [
            (
                sid,
                r["url"],
                r.get("title") or "",
                r.get("text") or "",
                r.get("created_at") or "",
            )
            for r in rows
            if r["url"]
        ],
    )
    if sid == MKTNEWS:
        db.execute("CREATE TABLE IF NOT EXISTS mktnews_links(url TEXT PRIMARY KEY)")
        db.executemany(
            "INSERT OR IGNORE INTO mktnews_links VALUES (?)",
            [(url,) for url in {r["url"] for r in rows} if url],
        )
    db.execute("DELETE FROM pending_news_parts WHERE source = ?", (sid,))
    db.commit()


def publish_versioned_news(db, outdir: Path, sid: str, rows: list) -> Path | None:
    """崩溃安全落盘：按行内月份分桶，逐桶先记 pending 再写盘，提交后清理。"""
    db.execute(
        "CREATE TABLE IF NOT EXISTS pending_news_parts(source TEXT PRIMARY KEY, path TEXT NOT NULL)"
    )
    db.execute("BEGIN IMMEDIATE")
    recover_versioned_news(db, outdir, sid)
    exact = _obs_keys(db, sid)
    rows[:] = [r for r in rows if r.get("_vcode") not in exact]
    if not rows:
        db.commit()
        return None
    buckets = partition_rows_by_month(rows)
    last_path: Path | None = None
    in_tx = True
    for month in sorted(buckets):
        chunk = buckets[month]
        if not in_tx:
            db.execute("BEGIN IMMEDIATE")
        sub = outdir / month
        path = sub / f"part-{time.strftime('%Y%m%d-%H%M%S')}-{sid}-{uuid.uuid4().hex}.parquet"
        relative = path.relative_to(outdir).as_posix()
        db.execute("INSERT OR REPLACE INTO pending_news_parts VALUES (?, ?)", (sid, relative))
        db.commit()
        in_tx = False
        staged = path.with_suffix(".tmp")
        staged.parent.mkdir(parents=True, exist_ok=True)
        try:
            pq.write_table(
                pa.Table.from_pylist(chunk, schema=NEWS_SCHEMA), staged, compression="snappy"
            )
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute(
                "SELECT path FROM pending_news_parts WHERE source = ?", (sid,)
            ).fetchone()
            if cur is None or cur[0] != relative:
                raise RuntimeError(f"news publication superseded for {sid}")
            staged.replace(path)
            db.executemany(
                "INSERT OR IGNORE INTO seen VALUES (?, ?, ?)", [(r["code"], 1, sid) for r in chunk]
            )
            db.executemany(
                "INSERT INTO versioned_obs VALUES (?, ?)",
                [(sid, r["_vcode"]) for r in chunk],
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS versioned_urls"
                "(board TEXT, url TEXT, title TEXT, text TEXT, created_at TEXT)"
            )
            db.executemany(
                "INSERT INTO versioned_urls VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        sid,
                        r["url"],
                        r.get("title") or "",
                        r.get("text") or "",
                        r.get("created_at") or "",
                    )
                    for r in chunk
                    if r["url"]
                ],
            )
            if sid == MKTNEWS:
                db.execute("CREATE TABLE IF NOT EXISTS mktnews_links(url TEXT PRIMARY KEY)")
                db.executemany(
                    "INSERT OR IGNORE INTO mktnews_links VALUES (?)",
                    [(url,) for url in {r["url"] for r in chunk} if url],
                )
            db.execute("DELETE FROM pending_news_parts WHERE source = ?", (sid,))
            db.commit()
            last_path = path
        except Exception:
            db.rollback()
            raise
        finally:
            staged.unlink(missing_ok=True)
    return last_path


def add_microsoft_details(rows: list, db, client: httpx.Client) -> None:
    urls = dict.fromkeys(r["url"] for r in rows if r.get("_microsoft_detail"))
    for url in urls:
        detail = microsoft_detail(client, url)
        if not detail:
            continue
        detail["code"] = version_code(detail)
        detail["_vcode"] = detail["code"]
        if seen_code(db, detail["code"]):
            continue
        if seen_frozen_version(db, detail):
            continue
        rows.append(detail)


def sec_user_agent() -> str:
    agent = os.environ.get("SEC_USER_AGENT", "").strip()
    organization, _, contact = agent.rpartition(" ")
    if (not organization or not re.fullmatch(r"[ -~]+", organization)
            or "mozilla/" in organization.lower()
            or not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", contact)):
        raise SourceUnavailable("set SEC_USER_AGENT to your organization and contact email")
    return agent


def fetch_rss(src: dict, client: httpx.Client):
    feed_url = src["config"]["feedUrl"]
    sec = src["id"] == SEC_10K
    if sec:
        if not feed_url.startswith("https://www.sec.gov/cgi-bin/browse-edgar?"):
            raise ValueError("SEC identity is restricted to the official EDGAR feed")
        r = client.get(feed_url, timeout=25, headers={"User-Agent": sec_user_agent()}, follow_redirects=False)
    else:
        r = client.get(feed_url, timeout=25)
    r.raise_for_status()
    return r, feedparser.parse(r.content)


def metadata_timestamp(entry: dict, sec: bool) -> str:
    """Use the actual field, not feedparser's aliases or lenient date rollover."""
    raw = dict.get(entry, "updated" if sec else "published", "")
    try:
        if sec:
            match = SEC_UPDATED.fullmatch(raw)
            if not match:
                return ""
            moment = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            fraction = (match[1] or "").rstrip("0")
        else:
            moment = parsedate_to_datetime(raw)
            fraction = ""
        if moment.tzinfo is None:
            return ""
        stamp = moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OverflowError):
        return ""
    return f"{stamp}.{fraction}" if fraction else stamp


def parse_metadata_rss(src: dict, client: httpx.Client) -> tuple[list, int]:
    """Reject malformed entries without losing valid siblings or reserving their keys."""
    _, feed = fetch_rss(src, client)
    sid = src["id"]
    sec = sid == SEC_10K
    if feed.bozo or not feed.version.startswith("atom" if sec else "rss"):
        raise ValueError("invalid syndication feed")
    by_code = {}
    rejected = 0
    for entry in feed.entries:
        accession = None
        url = entry.get("link") or ""
        title = (entry.get("title") or "").strip()
        if sec:
            forms = {tag.get("term") for tag in entry.get("tags", ()) if tag.get("term")}
            if forms and "10-K" not in forms:
                continue
            accession = SEC_ACCESSION.fullmatch(entry.get("id", ""))
            index = SEC_INDEX.fullmatch(url)
            valid_link = (forms and accession and index and index[2] == accession[1]
                          and index[1] == accession[1].replace("-", ""))
        else:
            valid_link = url.startswith("https://www.hkex.com.hk/")
        stamp = metadata_timestamp(entry, sec) if valid_link and title else ""
        if not stamp:
            rejected += 1
            continue
        body = "" if sec else entry.get("summary") or ""
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()
        item = row(sid, url, title, text, stamp, "rss")
        if accession:
            item["uid"] = accession[1]
            item["code"] = code_of(f"{SEC_10K}:{accession[1]}")
        by_code.setdefault(item["code"], item)
    return list(by_code.values()), rejected


def parse_rss(
    src: dict,
    client: httpx.Client,
    seen: "set | SeenSet | None" = None,
    outdir: Path | None = None,
    feed_cache: RssFeedCache | None = None,
) -> list:
    feed_url = src["config"]["feedUrl"]
    if feed_cache is not None:
        raw_content, final_url = feed_cache.fetch(feed_url, client)
    else:
        r = client.get(feed_url, timeout=25)
        r.raise_for_status()
        raw_content, final_url = r.content, str(r.url)
    feed = feedparser.parse(raw_content)
    if not feed.entries and (not feed.version or feed.bozo):
        raise ValueError("unrecognized RSS response")
    out = []
    verify_details = src["id"] == MICROSOFT and feed_url == final_url == MICROSOFT_FEED
    requested = set()
    history = None
    # 正文缺失的行只记列表信息；正文在主循环 seen 过滤后补抓，
    # 已入库的行不再付一次 GET。
    for e in feed.entries:
        url = e.get("link") or ""
        if not url:
            continue
        title = (e.get("title") or "").strip()
        body = e.get("summary") or e.get("content", [{}])[0].get("value") or ""
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()
        ts = ""
        pub = _null_publication()
        # published 与 updated 语义不同：只用实际命中的原始串进 helper，由它解析 RFC 日期。
        date_field = "published" if e.get("published_parsed") else "updated"
        if parsed := e.get(f"{date_field}_parsed"):
            ts = time.strftime("%Y-%m-%d %H:%M:%S", parsed)
            # Feedparser normalizes to UTC but drops fractional seconds.
            fraction = re.search(
                r"[Tt ]\d{2}:\d{2}:\d{2}\.(\d+)", e.get(date_field) or ""
            )
            if fraction and (digits := fraction[1].rstrip("0")):
                ts += "." + digits
            elif ts.endswith(":00") and not re.search(
                r"[Tt ]\d{2}:\d{2}:\d{2}", e.get(date_field) or ""
            ):
                # 源只给了分钟精度时保留原精度，避免发明 ":00"。
                ts = ts[:-3]
        raw_stamp = e.get(date_field) or ""
        if raw_stamp:
            try:
                pub = dict(publication(raw_stamp, field=date_field, kind="rss"))
            except (ValueError, TypeError):
                pub = _null_publication()
        listed = row(src["id"], url, title, text, ts, "rss")
        listed.update(pub)
        # 列表 summary 不是已证实的完整正文：不设 _body_at，只记发现时刻与来源身份。
        _mark_discovery(listed, f"url:{url}")
        out.append(listed)
        if not (
            verify_details
            and MICROSOFT_ARTICLE.fullmatch(url)
            and any(tag.get("term") == "Press Releases" for tag in e.get("tags", ()))
        ):
            continue
        url_code = listed["code"]
        version = microsoft_rss_code(url, title, text, ts)
        if seen is not None and version in seen:
            listed["code"] = version
            continue
        if seen is not None and url_code in seen:
            if history is None:
                history = microsoft_rss_history(outdir) if outdir is not None else {}
            previous = history.get(url)
            if not previous or already_observed_microsoft_rss(
                (title, text, ts), previous
            ):
                continue
        listed["code"] = version
        listed["_url_code"] = url_code
        if url not in requested:
            requested.add(url)
            if detail := microsoft_detail(client, url):
                out.append(detail)
    return out


def ce_publication_time(stamp: str, domestic_url: str | None) -> str:
    stamp = stamp.strip()
    article = None
    if domestic_url is not None:
        article = re.fullmatch(
            r"https?://www\.ce\.cn/xwzx/[^?#]+/t(\d{4})(\d{2})(\d{2})_\d+\.shtml",
            domestic_url,
        )
        if article is None:
            return ""
        stamp = f"{article[1]}/{stamp}"
    else:
        stamp = stamp.removeprefix("[").removesuffix("]").strip()
    try:
        published = datetime.strptime(stamp, "%Y/%m/%d %H:%M")
    except ValueError:
        return ""
    if article and published.date().isoformat() != "-".join(article.groups()):
        return ""
    return published.isoformat(sep=" ", timespec="minutes")


def parse_fastbull(src: dict, doc) -> list:
    from urllib.parse import urljoin

    cfg = src["config"]
    out = []
    for card in doc.cssselect(cfg["itemSelector"]):
        href = card.get("href") or ""
        if not href or any(ch.isspace() for ch in href):
            continue
        try:
            url = urljoin(cfg["url"], href)
        except ValueError:
            continue
        if not FASTBULL_ARTICLE.fullmatch(url):
            continue
        titles = card.cssselect(cfg["titleSelector"])
        summaries = card.cssselect(cfg["summarySelector"])
        times = card.cssselect(cfg["publishedAtSelector"])
        clock = (times[0].get(cfg["publishedAtAttribute"]) or "") if times else ""
        title = " ".join(titles[0].text_content().split()) if titles else ""
        body = " ".join(summaries[0].text_content().split()) if summaries else ""
        ts = ""
        if re.fullmatch(r"[0-9]{13}", clock):
            ts = (UTC_EPOCH + timedelta(milliseconds=int(clock))).isoformat(
                timespec="milliseconds"
            )
        item = row(FASTBULL, url, title, body, ts, "html")
        if re.fullmatch(r"[0-9]{13}", clock):
            try:
                item.update(
                    dict(
                        publication(
                            clock,
                            field=cfg.get("publishedAtAttribute", "data-time"),
                            kind="html",
                            unit="epoch_ms",
                        )
                    )
                )
            except (ValueError, TypeError):
                pass
        item["code"] = code_of(
            json.dumps((FASTBULL, url, title, body, ts), ensure_ascii=False)
        )
        # 列表摘要不是已证实的完整正文：不设 _body_at。
        _mark_discovery(item, f"url:{url}")
        out.append(item)
    return out


def parse_10jqka_time(href: str, published: str) -> str:
    stamp = re.fullmatch(r"([0-9]{1,2})月([0-9]{1,2})日\s+([0-9]{2}):([0-9]{2})", published)
    if not stamp:
        return ""
    url = urlsplit(href)
    host = url.hostname or ""
    if url.scheme not in ("http", "https") or not (
        host == "10jqka.com.cn" or host.endswith(".10jqka.com.cn")
    ):
        return ""
    link_date = re.search(r"/([0-9]{4})([0-9]{2})([0-9]{2})/c[0-9]+\.shtml$", url.path)
    if not link_date:
        return ""
    year, month, day = map(int, link_date.groups())
    pub_month, pub_day, hour, minute = map(int, stamp.groups())
    if (month, day) != (pub_month, pub_day):
        return ""
    try:
        return datetime(year, month, day, hour, minute).isoformat(" ", timespec="minutes")
    except ValueError:
        return ""


def parse_web_html(src: dict, html: str) -> list:
    """按配置里的选择器从 HTML 抽列表。"""
    from urllib.parse import urljoin

    cfg = src["config"]
    source = src["id"]
    is_ce = source in ("cn-ce-xwzx", "cn-ce-rolling")
    doc = LH.fromstring(html)
    if source == "cn-szse-official-news":
        # 深交所列表项没有 <a>：链接/标题在项内 <script> 的 curHref/curTitle 变量里。
        import ast as _ast

        def _js(script: str, var: str) -> str:
            m = re.search(rf"\bvar\s+{var}\s*=\s*(['\"])(.*?)\1", script, re.DOTALL)
            if not m:
                return ""
            try:
                return str(_ast.literal_eval(script[m.start(1) : m.end(2) + 1]))
            except (SyntaxError, ValueError):
                return m.group(2)

        out = []
        for item in doc.cssselect(cfg.get("itemSelector", ".newslist.date-right > li")):
            script = "\n".join(item.xpath(".//script/text()"))
            href, title = _js(script, "curHref"), _js(script, "curTitle")
            dates = item.cssselect(cfg.get("publishedAtSelector", ".time"))
            if not (href and title and dates):
                continue
            url = urljoin(cfg["url"], href)
            prefixes = tuple(cfg.get("allowUrlPrefixes") or ())
            if prefixes and not url.startswith(prefixes):
                continue
            ts = dates[0].text_content().strip()
            listed = row(source, url, title.strip(), title.strip(), ts, "html")
            try:
                listed.update(
                    dict(publication(ts, field="publishedAt", kind="html", offset=_source_offset(src)))
                )
            except (ValueError, TypeError):
                pass
            _mark_discovery(listed, _stable_url_key(url, cfg.get("url", "")))
            out.append(listed)
        return out
    if cfg.get("adapter") == "barrons_market":
        out = []
        seen_urls = set()
        prefixes = tuple(cfg.get("allowUrlPrefixes") or ())
        for a in doc.cssselect("h2 a[href*='/articles/']"):
            url = urljoin(cfg["url"], a.get("href") or "")
            title = " ".join(a.text_content().split())
            if not title or url in seen_urls:
                continue
            if prefixes and not url.startswith(prefixes):
                continue
            seen_urls.add(url)
            listed = row(source, url, title, title, "", "html")
            _mark_discovery(listed, _stable_url_key(url, cfg.get("url", "")))
            out.append(listed)
        return out
    if source == "cn-jiuyangongshe":
        posts = {}
        for item in doc.cssselect(cfg["itemSelector"]):
            links = item.cssselect(cfg["linkSelector"])
            titles = item.cssselect(cfg["titleSelector"])
            dates = item.cssselect(cfg["publishedAtSelector"])
            if not (links and titles and dates):
                continue
            href = urljoin(cfg["url"], links[0].get("href") or "")
            title = titles[0].text_content().strip()
            stamp = dates[0].text_content().strip()
            if not title or not re.fullmatch(
                r"https://www\.jiuyangongshe\.com/a/[a-z0-9]+", href
            ):
                continue
            try:
                published = datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            # The listing preview is not the article body.
            listed = row(source, href, title, "", published.isoformat(sep=" "), "html")
            try:
                listed.update(
                    dict(
                        publication(
                            stamp,
                            field=cfg.get("publishedAtSelector", "publishedAt"),
                            kind="html",
                            offset=_source_offset(src),
                        )
                    )
                )
            except (ValueError, TypeError):
                pass
            _mark_discovery(listed, f"url:{href}")
            posts[href] = listed
        return list(posts.values())
    if src["id"] == FASTBULL:
        return parse_fastbull(src, doc)
    out = []
    ce_filtered = 0
    prefix_filtered = 0
    prefixes = tuple(cfg.get("allowUrlPrefixes") or ())
    items = doc.cssselect(cfg["itemSelector"])
    for it in items:
        a = it.cssselect(cfg["linkSelector"])
        if is_ce and not a:
            continue
        if not a:
            txt = re.sub(r"\s+", " ", it.text_content()).strip()
            if txt:

                out.append(row(src["id"], cfg["url"], txt[:60], txt, "", "html"))
            continue
        href = urljoin(cfg["url"], a[0].get("href") or "")
        if prefixes and not href.startswith(prefixes):
            prefix_filtered += 1
            continue
        raw_text_title = re.sub(r"\s+", " ", a[0].text_content() or "").strip()
        attr_title = re.sub(r"\s+", " ", a[0].get("title") or "").strip()
        if attr_title and (
            not raw_text_title
            or raw_text_title.endswith(("...", "…"))
            or (
                len(attr_title) > len(raw_text_title)
                and attr_title.startswith(raw_text_title.rstrip(".… "))
            )
        ):
            title = attr_title
        else:
            title = raw_text_title
        t = (
            it.cssselect(cfg["publishedAtSelector"])
            if cfg.get("publishedAtSelector")
            else []
        )
        ts = (t[0].text_content() or "").strip() if t else ""
        explicit_raw = ts
        m_slash = re.fullmatch(
            r"(\d{4})/(\d{2})/(\d{2})(?:\s+(\d{2}:\d{2}(?::\d{2})?))?", ts
        )
        if m_slash:
            ts = f"{m_slash.group(1)}-{m_slash.group(2)}-{m_slash.group(3)}" + (
                f" {m_slash.group(4)}" if m_slash.group(4) else ""
            )
        if source == "cn-10jqka-news":
            # 站方只在列表标注发稿时分；链接日期与列表不一致时留空，但行仍登记 seen 防止反复重扫。
            ts = parse_10jqka_time(href, ts) if len(t) == 1 else ""
        elif is_ce:
            ts = ce_publication_time(ts, href if source == "cn-ce-xwzx" else None)
            if not ts:
                # 跨年/异日条目合法地被时间过滤掉，不是选择器失配。
                ce_filtered += 1
                continue
        else:
            if not re.match(r"\d{4}-\d{2}-\d{2}", ts):
                blob = re.sub(r"\s+", " ", it.text_content())
                m2 = re.search(
                    r"\d{4}[-/]\d{2}[-/]\d{2}(?:\s+\d{2}:\d{2})?"
                    r"|\d{2}月\d{2}日(?:\s+\d{2}:\d{2})?",
                    blob,
                )
                ts = m2.group(0).replace("/", "-") if m2 else ""
            if not ts:
                # 文章 URL 里常带日期（21jingji: /article/20261204/…）；非法月日抛掉防误伤纯数字 ID
                from datetime import date as _date

                mu = re.search(
                    r"/(20\d{2})[/_-]?([01]\d)[/_-]?([0-3]\d)(?![0-9])", href
                )
                if mu:
                    try:
                        ts = _date(
                            int(mu.group(1)), int(mu.group(2)), int(mu.group(3))
                        ).isoformat()
                    except ValueError:
                        pass
                if not ts:
                    # 金融界式 /2026/12/04230159390014.shtml：斜杠定界年月，日取后段前两位再校验
                    mu2 = re.search(r"/(20\d{2})/([01]\d)/?([0-3]\d)", href)
                    if mu2:
                        try:
                            ts = _date(
                                int(mu2.group(1)), int(mu2.group(2)), int(mu2.group(3))
                            ).isoformat()
                        except ValueError:
                            pass
                if not ts:
                    # 证券之星式 IG2026120400043507：无分隔 8 位日期串，校验年月日防误伤纯数字 ID
                    mu3 = re.search(r"(?<![0-9])(20\d{2})([01]\d)([0-3]\d)", href)
                    if mu3:
                        try:
                            ts = _date(
                                int(mu3.group(1)), int(mu3.group(2)), int(mu3.group(3))
                            ).isoformat()
                        except ValueError:
                            pass
            if ts in ("今天", "昨天"):
                from datetime import date, timedelta

                ts = str(date.today() - timedelta(days=1 if ts == "昨天" else 0))
            m = re.match(r"(\d{2})月(\d{2})日(?:\s+(\d{2}:\d{2}))?", ts)
            if m:
                ts = f"{time.strftime('%Y')}-{m.group(1)}-{m.group(2)} {m.group(3) or '00:00'}"
            if not ts:
                # Finviz 式 Dec-05-25：英文月缩写 + 两位年
                m0 = re.search(
                    r"\b[A-Z][a-z]{2}-\d{2}-\d{2}\b", it.text_content() or ""
                )
                if m0:
                    try:
                        ts = datetime.strptime(m0.group(0), "%b-%d-%y").strftime(
                            "%Y-%m-%d"
                        )
                    except ValueError:
                        pass
            if not ts:
                # 相对时间（21jingji: 10分钟前/1小时前）；按抓取时刻换算
                from datetime import datetime as _now, timedelta as _delta

                _t = it.text_content() or ""
                _m = re.search(r"刚刚|刚才|(\d+)\s*秒前", _t)
                if _m:
                    ts = _now.now().strftime("%Y-%m-%d %H:%M")
                else:
                    for _pat, _kw in (
                        (r"(\d+)\s*分钟前", "minutes"),
                        (r"(\d+)\s*小时前", "hours"),
                        (r"(\d+)\s*天前", "days"),
                    ):
                        _m = re.search(_pat, _t)
                        if _m:
                            ts = (
                                _now.now() - _delta(**{_kw: int(_m.group(1))})
                            ).strftime("%Y-%m-%d %H:%M")
                            break
            # shortcut: 只有 HH:MM 的实时榜按今天算，跨天会偏一天
            if not ts:
                # 时间后可跟 AM/PM（Finviz 同天只给 10:30AM）；12 小时制转 24 小时
                m3 = re.search(
                    r"\b([01]?\d|2[0-3]):([0-5]\d)(?![0-9])(?:\s*([APap])\.?\s*[Mm]\.?)?",
                    it.text_content() or "",
                )
                if m3:
                    hour, minute, ap = (
                        int(m3.group(1)),
                        m3.group(2),
                        (m3.group(3) or "").upper(),
                    )
                    if ap == "P" and hour < 12:
                        hour += 12
                    elif ap == "A" and hour == 12:
                        hour = 0
                    ts = f"{time.strftime('%Y-%m-%d')} {hour:02d}:{minute}"
        body = (
            re.sub(r"\s+", " ", it.text_content()).strip()
            if cfg.get("bodyFromItem")
            else title
        )
        listed = row(src["id"], href, title, body, ts, "html")
        # 只有显式选择器命中的原始串才能进 canonical；URL/相对时间/HH:MM 推断只留 created_at。
        if explicit_raw and (not is_ce or ts):
            try:
                listed.update(
                    dict(
                        publication(
                            explicit_raw,
                            field=cfg.get("publishedAtSelector", "publishedAt"),
                            kind="html",
                            offset=_source_offset(src),
                        )
                    )
                )
            except (ValueError, TypeError):
                pass
        # bodyFromItem 只是条目文本聚合，不是已证实的完整正文：不设 _body_at。
        _mark_discovery(listed, _stable_url_key(href, cfg["url"]))
        out.append(listed)
    if items and not out and not ce_filtered and not prefix_filtered:
        raise CapabilityGap(source)
    return out


def parse_opencli_web(src: dict) -> list:
    cfg = src["config"]
    command = ["web", "read"]
    command.extend(
        [
            "--url",
            cfg["url"],
            "--wait-for",
            cfg.get("waitFor", "#list > li"),
            "--wait-until",
            "networkidle",
            "--stdout",
            "--window",
            "background",
            "--site-session",
            "ephemeral",
            "-f",
            "md",
        ]
    )
    result = run_opencli(command, timeout=90)
    if result.returncode:
        # opencli 的错误 JSON 在 stdout，stderr 常为空，两边都看。
        detail = result.stderr or result.stdout or b""
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        raise RuntimeError(
            f"opencli web read failed ({result.returncode}): {detail[:300]}"
        )
    markdown = (
        result.stdout.decode("utf-8", errors="replace")
        if isinstance(result.stdout, bytes)
        else result.stdout
    )
    prefixes = tuple(cfg.get("allowUrlPrefixes") or ())
    out = []
    pattern = re.compile(
        r"^\s*-?\s*(?:(\d{4}-\d{2}-\d{2})\s+)?"
        r'\[([^\]]+)\]\((https?://[^\s)]+)(?:\s+"[^"]*")?\)'
        r"\s*(\d{4}-\d{2}-\d{2})?(?:\s|$)"
    )
    for line in markdown.splitlines():
        match = pattern.match(line)
        if not match:
            continue
        before_date, title, url, after_date = match.groups()
        if prefixes and not url.startswith(prefixes):
            continue
        published = after_date or before_date or ""
        if published:
            listed = row(
                src["id"], url, title.strip(), title.strip(), published, "html"
            )
            try:
                listed.update(
                    dict(publication(published, field="publishedAt", kind="opencli", offset=_source_offset(src)))
                )
            except (ValueError, TypeError):
                pass
            _mark_discovery(listed, _stable_url_key(url, cfg.get("url", "")))
            out.append(listed)
    return out


def parse_web(src: dict, client: httpx.Client | None) -> list:
    cfg = src["config"]
    if cfg.get("via") == "opencli":
        return parse_opencli_web(src)
    r = client.get(cfg["url"], headers=cfg.get("headers") or {}, timeout=25)
    if "CertPage" in str(r.url):
        raise NonJson("WAF 挑战页")
    r.raise_for_status()
    # 部分站点（证券之星）按 GBK 发 response，httpx 按 utf-8 解会乱码；源配置 encoding 覆盖。
    html = (
        r.content.decode(cfg["encoding"], errors="replace")
        if cfg.get("encoding")
        else r.text
    )
    return parse_web_html(src, html)


def parse_miit(src: dict, client: httpx.Client | None) -> list:
    """工信部 jpaas 接口：JSON 里包一层列表 HTML，再用选择器解析。"""
    from urllib.parse import urljoin

    cfg = src["config"]
    r = client.get(cfg["apiUrl"], headers=cfg.get("headers") or {}, timeout=25)
    r.raise_for_status()
    payload = load_payload(r, cfg)
    html_body = dig(payload, "data.html") if isinstance(payload, dict) else None
    if (
        not isinstance(payload, dict)
        or payload.get("success") is False
        or not isinstance(html_body, str)
        or not html_body.strip()
    ):
        raise ValueError("unexpected MIIT jpaas response")
    doc = LH.fromstring(html_body)
    prefixes = tuple(cfg.get("allowUrlPrefixes") or ())
    items = doc.cssselect(cfg.get("itemSelector", "li"))
    out = []
    for it in items:
        a = it.cssselect(cfg.get("linkSelector", "a"))
        if not a:
            continue
        href = urljoin(cfg.get("articleBase", ""), a[0].get("href") or "")
        if prefixes and not href.startswith(prefixes):
            continue
        title = re.sub(
            r"\s+", " ", (a[0].get("title") or a[0].text_content() or "")
        ).strip()
        t = (
            it.cssselect(cfg["publishedAtSelector"])
            if cfg.get("publishedAtSelector")
            else []
        )
        explicit_raw = (t[0].text_content() or "").strip() if t else ""
        ts = explicit_raw if re.match(r"\d{4}-\d{2}-\d{2}", explicit_raw) else ""
        if not title or not href:
            continue
        listed = row(src["id"], href, title, title, ts, "html")
        if ts:
            try:
                listed.update(
                    dict(
                        publication(
                            explicit_raw,
                            field=cfg.get("publishedAtSelector", "publishedAt"),
                            kind="html",
                            offset=_source_offset(src),
                        )
                    )
                )
            except (ValueError, TypeError):
                pass
        _mark_discovery(listed, _stable_url_key(href, cfg.get("articleBase", "")))
        out.append(listed)
    if items and not out:
        raise CapabilityGap(src["id"])
    return out


def parse_cdp_html(src: dict) -> list:
    """需要登录态的列表页：在 Kaze 的真实标签里取 HTML，再用同样的选择器解析。"""
    from nmd_runtime.browser_fetch import fetch

    cfg = src["config"]
    html = fetch(cfg["url"], wait=float(cfg.get("wait", 3.0)), domain=cfg.get("domain", "jiuyangongshe.com"))
    return parse_web_html(src, html)


def dig(obj, path: str):
    cur = obj
    for part in path.split("."):
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
                continue
            except (ValueError, IndexError):
                return None
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


SCRIPT_ASSIGNMENT = re.compile(
    r"(?:(?:var|let|const)\s+|window\s*\.\s*)?([\w$]+)\s*=\s*"
)


def script_values(script):
    """Accept JSON or consecutive literal assignments; never run JavaScript."""
    cursor = 0
    values = []
    while cursor < len(script):
        if script[cursor].isspace() or script[cursor] == ";":
            cursor += 1
            continue
        binding = SCRIPT_ASSIGNMENT.match(script, cursor)
        try:
            obj, cursor = json.JSONDecoder().raw_decode(
                script, binding.end() if binding else cursor
            )
        except ValueError:
            return []
        values.append((binding[1] if binding else None, obj))
        if script[cursor:].lstrip() and not script[cursor:].lstrip().startswith(";"):
            return []
    return values


def named_values(obj, name):
    if isinstance(obj, dict):
        if name in obj:
            yield obj[name]
        for child in obj.values():
            yield from named_values(child, name)
    elif isinstance(obj, list):
        for child in obj:
            yield from named_values(child, name)


def embedded_payload(text, cfg):
    name = cfg.get("windowVar") or cfg["jsonKey"]
    matches = []
    for script in LH.fromstring(text).xpath("//script[not(@src)]/text()"):
        if name not in script:
            continue
        for variable, value in script_values(script):
            if cfg.get("windowVar"):
                if variable == name:
                    matches.append(value)
            elif variable == name:
                matches.append({name: value})
            else:
                matches.extend({name: v} for v in named_values(value, name))
    if len(matches) != 1 and not cfg.get("windowVar"):
        import ast as _ast

        parts = []
        for script in LH.fromstring(text).xpath("//script[not(@src)]/text()"):
            for m in re.finditer(r'__next_f\.push\(\[\d+,"((?:[^"\\]|\\.)*)"\]\)', script):
                try:
                    parts.append(_ast.literal_eval('"' + m.group(1) + '"'))
                except (ValueError, SyntaxError):
                    continue
        blob = "".join(parts)
        at = blob.find(f'"{name}":')
        if at >= 0:
            try:
                value, _ = json.JSONDecoder().raw_decode(blob[blob.find("[", at):])
                return {name: value}
            except ValueError:
                pass
    if len(matches) != 1 and cfg.get("windowVar"):
        found = []
        for script in LH.fromstring(text).xpath("//script[not(@src)]/text()"):
            m = re.search(rf"\b(?:var|let|const)\s+{re.escape(name)}\s*=\s*", script)
            if not m:
                continue
            try:
                value, _ = json.JSONDecoder().raw_decode(script[m.end():])
            except ValueError:
                continue
            found.append(value)
        if len(found) == 1:
            return found[0]
    if len(matches) != 1:
        raise ValueError("missing or ambiguous configured script")
    return matches[0]


def load_payload(r, cfg: dict):
    if cfg.get("mode") in ("html_window_var", "html_json_key"):
        return embedded_payload(r.text, cfg)
    if "json" in r.headers.get("content-type", "").lower():
        return r.json()
    try:
        return json.loads(r.text)
    except ValueError as exc:
        raise NonJson("expected a JSON document") from exc


def configured_list(payload, path, cfg=None):
    items = dig(payload, path) if path else payload
    if not isinstance(items, list):
        raise ValueError("missing configured JSON list")
    if any(isinstance(row, list) for row in items):
        # 数组回包（OKX candles、Binance klines 等）：按 cfg arrayColumns 映射成 dict。
        columns = (cfg or {}).get("arrayColumns")
        if not columns or len(columns) < 2:
            raise ValueError("array rows without arrayColumns mapping")
        return [dict(zip(columns, row)) for row in items if isinstance(row, list)]
    if not all(isinstance(row, dict) for row in items):
        raise ValueError("missing configured JSON list")
    return items


def parse_tencent(payload) -> list:
    tabs = dig(payload, "data.tabs")
    articles = dig(tabs[0], "articleList") if isinstance(tabs, list) and tabs else None
    if not isinstance(articles, list):
        raise ValueError("missing Tencent article list")

    out = []
    for article in articles:

        url = dig(article, "link_info.url")
        if not isinstance(url, str) or not TENCENT_ARTICLE.fullmatch(url):
            continue
        desc = dig(article, "desc")
        body = (
            " ".join(
                LH.fragment_fromstring(desc, create_parent=True).text_content().split()
            )
            if isinstance(desc, str) and desc.strip()
            else ""
        )
        title = dig(article, "title")
        title = " ".join(title.split()) if isinstance(title, str) else ""
        author = dig(article, "media_info.chl_name")
        clock = dig(article, "publish_time")
        ts = ""
        if isinstance(clock, str) and WALL_CLOCK.fullmatch(clock):
            try:
                datetime.fromisoformat(clock)
            except ValueError:
                ts = ""
            else:
                ts = clock
        item = row(TENCENT, url, title or body, body, ts, "json")
        if ts:
            try:
                item.update(dict(publication(clock, field="publish_time", kind="json", offset="+08:00")))
            except (ValueError, TypeError):
                pass
        item["author"] = author.strip() if isinstance(author, str) else ""
        # desc 只是列表摘要，不是已证实的完整正文：不设 _body_at。
        _mark_discovery(item, f"url:{url}")
        out.append(item)
    return out


def parse_json(src: dict, client: httpx.Client) -> list:
    cfg = src["config"]
    if cfg.get("bodyForm"):
        r = client.post(
            cfg["url"],
            headers=cfg.get("headers") or {},
            data=cfg["bodyForm"],
            timeout=25,
        )
    else:
        r = client.get(cfg["url"], headers=cfg.get("headers") or {}, timeout=25)
    r.raise_for_status()
    if cfg.get("mode") == "csv_rows":
        # CSV 表格数据（Treasury 收益率曲线等）：首行作列名，后续行映射成 dict。
        import csv as _csv
        import io as _io

        records = list(_csv.DictReader(_io.StringIO(r.text)))
        return map_items(src, records)
    if cfg.get("mode") == "text_rows":
        # 变量赋值文本行（腾讯行情 v_s_sh000001="1~上证指数~..." 等）：按行捕获，~ 切列。
        rows = []
        for m in re.finditer(cfg["linePattern"], r.text):
            fields = m.group(1).split("~")
            rows.append(dict(zip(cfg["arrayColumns"], fields)))
        if not rows:
            raise ValueError("text_rows matched nothing")
        return map_items(src, rows)
    payload = load_payload(r, cfg)
    if src["id"] == TENCENT:
        return parse_tencent(payload)
    return map_items(src, configured_list(payload, cfg.get("itemsPath"), cfg))


def _raw_field(item, match):
    value = dig(item, match.group(1))
    return "" if value is None else str(value)


def map_items(src: dict, items: list) -> list:
    cfg = src["config"]
    out = []
    for it in items:
        title = next(
            (str(dig(it, p)) for p in cfg.get("titlePaths", []) if dig(it, p)), ""
        )
        title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", title)).strip()
        body = next(
            (str(dig(it, p)) for p in cfg.get("summaryPaths", []) if dig(it, p)), ""
        )
        if cfg.get("summaryTemplate"):
            body = re.sub(
                r"\{raw:([^{}]+)\}",
                lambda m: _raw_field(it, m),
                cfg["summaryTemplate"],
            )
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()
        url = (
            re.sub(
                r"\{raw:([^{}]+)\}",
                lambda m: _raw_field(it, m),
                cfg.get("urlTemplate", ""),
            )
            or cfg["url"]
        )
        # 裸 {path} 段（非 raw）也按路径展开；缺失的模板段清空，
        # 只留可用的 url 前缀（如 .../{article_id} 缺 → .../）。
        if "{" in url:
            url = re.sub(r"\{([^{}:/]+)\}", lambda m: _raw_field(it, m), url)
        if src["id"] == "cn-gelonghui-live":
            item_id = str(dig(it, cfg["externalIdPath"]))
            if item_id.isdecimal():
                url = f"https://www.gelonghui.com/live/{item_id}"
        if src["id"] == "cn-cninfo-latest" and not str(dig(it, "adjunctUrl") or "").strip():
            url = ""
        raw_clock = (
            dig(it, cfg["publishedAtPath"]) if cfg.get("publishedAtPath") else None
        )
        ts = str(raw_clock or "")
        unit = cfg.get("publishedAtUnit")
        if ts.isdigit() and unit in ("epoch_s", "epoch_ms"):
            ts = time.strftime(
                "%Y-%m-%d %H:%M",
                time.localtime(int(ts) / (1000 if unit == "epoch_ms" else 1)),
            )
        values = []
        if src["id"] == MKTNEWS and dig(it, "type") == 1:
            data = dig(it, "data")
            if isinstance(data, dict):
                title = title or str(data.get("name") or "")
                for field in ("actual", "previous", "consensus", "revised"):
                    value = data.get(field)
                    if type(value) in (int, float, str) and (
                        value := str(value).strip()
                    ):
                        values.append(f"{field}={value}")
        body = text or title
        if values:
            body = " ".join(filter(None, (body, *values)))
        item = row(src["id"], url, title, body, ts, "json")
        if cfg.get("uidPath"):
            uid_val = dig(it, cfg["uidPath"])
            if uid_val not in (None, ""):
                item["uid"] = str(uid_val).strip()
        # canonical 只吃 publishedAtPath 的原始输入（含 unit/offset）；无配置或无原始值留空。
        if cfg.get("publishedAtPath") and raw_clock not in (None, ""):
            try:
                pub = dict(
                    publication(
                        raw_clock,
                        field=cfg["publishedAtPath"],
                        kind="json",
                        **(
                            {"unit": unit}
                            if unit in ("epoch_s", "epoch_ms")
                            else {}
                        ),
                        offset=(
                            cfg["publishedAtUtcOffset"]
                            if isinstance(cfg.get("publishedAtUtcOffset"), str)
                            and cfg["publishedAtUtcOffset"]
                            else _source_offset(src)
                        ),
                    )
                )
                item.update(pub)
                if pub.get("published_at"):
                    raw_text = str(raw_clock)
                    # ISO 8601 原样保留（版本对齐冻结行）；epoch 数字才换规范 ISO。
                    item["created_at"] = (
                        raw_text
                        if "T" in raw_text or (len(raw_text) >= 16 and raw_text[10] in " T")
                        else pub["published_at"]
                    )
            except (ValueError, TypeError):
                pass
        if values:
            # Legacy URL-only title shells must not suppress a numeric observation.
            item["code"] = code_of(
                json.dumps((MKTNEWS, url, title, body, ts), ensure_ascii=False)
            )
            item["_versioned"] = True
        # 原生 id 优先（source 内 scoped），否则已确认的单条 URL；列表页/共享 home/空串不设。
        native_id = (
            str(dig(it, cfg["externalIdPath"]) or "")
            if cfg.get("externalIdPath")
            else ""
        )
        origin = (
            f"id:{native_id}"
            if native_id
            else _stable_url_key(url, cfg.get("url", ""), cfg.get("home", ""))
        )
        # 摘要即正文的源（summaryIsBody 显式 true）且正文有效完整时，正文时钟等于发现时刻。
        _mark_discovery(item, origin)
        markers = (cfg.get("ingestNoiseFilter") or {}).get("dropMarkers", ())
        if (
            cfg.get("summaryIsBody") is True
            and text
            and not it.get("vip")
            and not it.get("is_priced")
            and not INCOMPLETE_ARTICLE.search(text)
            and not any(m in text for m in markers)
        ):
            item["_body_at"] = item["_observed_at"]
        out.append(item)
    return out


def parse_cdp_json(src: dict) -> list:
    """在 Kaze 的真实标签里 fetch，绕开按域名生效的 WAF 挑战。"""
    from nmd_runtime.browser_fetch import fetch_json

    cfg = src["config"]
    payload = json.loads(fetch_json(cfg["url"], cfg.get("domain", "xueqiu.com")))
    return map_items(src, configured_list(payload, cfg.get("itemsPath"), cfg))


def parse_opencli(src: dict) -> list:
    p = run_opencli(src["config"]["argv"], timeout=180)
    if p.returncode != 0:
        raise RuntimeError(
            (p.stderr.decode("utf-8", "replace") or f"exit {p.returncode}")[:200]
        )
    payload = json.loads(p.stdout.decode("utf-8"))
    if isinstance(payload, dict) and payload.get("ok") is False:
        raise ValueError("OpenCLI reported failure")
    data = configured_list(payload, "data")
    out = []
    for it in data:
        title = (
            it.get("title")
            or it.get("word")
            or it.get("text")
            or it.get("name")
            or it.get("desc")
            or ""
        )
        if not title:
            title = " ".join(
                f"{k}={v}"
                for k, v in list(it.items())[:3]
                if not isinstance(v, (dict, list))
            )
        body = (
            it.get("summary")
            or it.get("abstract")
            or it.get("desc")
            or it.get("text")
            or it.get("content")
            or it.get("tags")
            or title
        )
        direct_key, raw_direct = "", None
        for k in (
            "time",
            "created",
            "created_at",
            "pubTime",
            "showTime",
            "publishTime",
            "date",
            "published_at",
        ):
            if it.get(k):
                direct_key, raw_direct = k, it[k]
                break
        ts = str(raw_direct) if raw_direct is not None else ""
        if ts and not ts[:4].isdigit():
            from datetime import datetime

            try:
                ts = (
                    datetime.strptime(ts, "%a %b %d %H:%M:%S %z %Y")
                    .astimezone()
                    .strftime("%Y-%m-%d %H:%M")
                )
            except ValueError:
                pass
        if not ts and src["config"].get("useObservedAt"):
            # 热榜/快照类源没有条目时间：用抓取时刻，语义为“该条在此时上榜/快照”。
            ts = time.strftime("%Y-%m-%d %H:%M")
        # 直出字段有值但解析不出完整日期（如裸 HH:MM）：不发明日期，created_at 留空。
        if ts and not ts[:4].isdigit():
            ts = ""
        url = (
            re.sub(
                r"\{raw:(\w+)\}",
                lambda m: str(it.get(m.group(1), "")),
                src["config"].get("urlTemplate", ""),
            )
            or it.get("url")
            or it.get("link")
            or src["config"].get("home", "")
        )
        # 裸 {path} 段同样按路径展开；缺失清空（missing.path → 空）。
        if "{" in url:
            url = re.sub(
                r"\{raw:([^{}]+)\}",
                lambda m: "" if dig(it, m.group(1)) is None else str(dig(it, m.group(1))),
                url,
            )
            url = re.sub(r"\{([^{}:/]+)\}", lambda m: _raw_field(it, m), url)
        listed = row(src["id"], url, title, body, ts, "opencli")
        # canonical 只吃直出字段的原始输入；HH:MM 补全/useObservedAt/推断年份只留 created_at。
        if direct_key and not re.fullmatch(r"\d{2}:\d{2}", str(raw_direct or "")):
            try:
                pub = dict(
                    publication(raw_direct, field=direct_key, kind="opencli", offset=_source_offset(src))
                )
                listed.update(pub)
                if pub.get("published_at"):
                    listed["created_at"] = pub["published_at"]
            except (ValueError, TypeError):
                pass
        home = src["config"].get("home", "")
        _mark_discovery(listed, _stable_url_key(url, home))
        out.append(listed)
    return out


HEALTH = ROOT / "data" / "health.json"

class CapabilityGap(ValueError):
    """版式漂移：选择器命中条目但一条都抽不出，不冒充合法零新闻。"""


class SeenSet:
    def __init__(self, db):
        self._db = db
        self._cache = {}

    def __contains__(self, code) -> bool:
        if code in self._cache:
            return self._cache[code]
        hit = (
            self._db.execute("SELECT 1 FROM seen WHERE code = ?", (code,)).fetchone()
            is not None
        )
        self._cache[code] = hit
        return hit

    def update(self, codes) -> None:
        for code in codes:
            self._cache[code] = True


def load_health() -> dict:
    try:
        return json.loads(HEALTH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


PROBE_SECONDS = 6 * 3600


def mark(
    h: dict,
    sid: str,
    ok: bool,
    now: float,
    failed: bool = False,
    *,
    written=0,
    parsed=None,
    reason=None,
    retry_at=None,
) -> None:
    st = h.setdefault(sid, {})
    failures = st.get("fail", 0) + 1 if failed else 0
    if failed:
        outcome = "error"
        if failures >= 5:
            retry_at = max(now + PROBE_SECONDS, retry_at or 0)
    elif ok:
        outcome = "updated" if written else "unchanged"
    else:
        outcome = "empty"
    st.pop("quiet", None)
    st.update(
        last=now,
        last_success_at=now if ok else st.get("last_success_at"),
        outcome=outcome,
        reason=reason,
        parsed_rows=parsed,
        written_rows=written,
        retry_at=retry_at,
        state="dead" if failures >= 5 else "ok",
        fail=failures,
        empty=0 if ok else st.get("empty", 0) + 1,
    )


def retry_time(st):
    if st.get("retry_at") is not None:
        return st["retry_at"]
    if st.get("state") == "dead" and st.get("fail", 0) >= 5:
        return st.get("last", 0) + PROBE_SECONDS
    return None


def failure_details(exc, now):
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        deadline = exc.response.extensions.get("news_retry_at")
        if deadline is None and status in (429, 503):
            deadline = retry_deadline(exc.response.headers.get("Retry-After", ""), now)
        return f"HTTP {status}", deadline
    if isinstance(exc, NonJson):
        return "non JSON response", None
    if isinstance(exc, httpx.ConnectError) and "SSL" in str(exc).upper():
        return "TLS connection error", None
    if isinstance(exc, CapabilityGap):
        return f"capability gap: {exc.args[0]}", None
    if type(exc) is ValueError and exc.args in (
        ("missing configured JSON list",),
        ("missing Tencent article list",),
        ("unrecognized RSS response",),
    ):
        return exc.args[0], None
    return type(exc).__name__, None


def save_health(h):
    HEALTH.parent.mkdir(parents=True, exist_ok=True)
    tmp = HEALTH.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(h, ensure_ascii=False), encoding="utf-8")
        tmp.replace(HEALTH)
    finally:
        tmp.unlink(missing_ok=True)

def registry_sha(path=None) -> str:
    p = path or (ROOT / "sources.json")
    return hashlib.sha256(p.read_bytes()).hexdigest()[:12]


def load_sources() -> list:
    sources = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))["sources"]
    extra_ids = {s["id"] for s in EXTRA}
    return [s for s in sources if s["id"] not in extra_ids] + EXTRA


def _db_count(path, sql):
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:

        return db.execute(sql).fetchone()[0]
    except sqlite3.Error:
        return None
    finally:
        db.close()


def source_state(health=None, *, state_db=None, cache_db=None) -> dict:
    h = health if health is not None else load_health()
    dead = [
        {
            "id": sid,
            "fail": st.get("fail", 0),
            "reason": st.get("reason"),
            "last_success_at": st.get("last_success_at"),
        }
        for sid, st in h.items()
        if st.get("state") == "dead"
    ]
    dead.sort(key=lambda d: (-d["fail"], d["id"]))
    return {
        "health_entries": len(h),
        "dead": dead,
        "seen": _db_count(state_db or (ROOT / "data" / "state.db"), "SELECT COUNT(*) FROM seen"),
        "batches": _db_count(
            cache_db or (ROOT / "data" / "acquisition-cache.sqlite3"),
            "SELECT COUNT(*) FROM batches",
        ),
    }


def print_status() -> None:
    st = source_state()
    print(f"注册表 sha256:{registry_sha()} 源 {len(load_sources())} 个")
    print(f"健康条目 {st['health_entries']}；已见 {st['seen']} 条；采集批次 {st['batches']} 个")
    print(f"死源 {len(st['dead'])} 个：")
    for d in st["dead"]:
        ls = d["last_success_at"]
        when = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ls)) if ls else "从未成功"
        print(f"  {d['id']} fail={d['fail']} reason={d['reason'] or '-'} last_success={when}")


def dedup_mktnews(rows: list, db, exact: set) -> list:
    counts = Counter(item["url"] for item in rows)
    representatives = {}
    for item in rows:
        if item["text"] and not item.get("_calendar_values"):
            representatives.setdefault(item["url"], item)
    protected, contested, fresh = set(), [], []
    for url, item in representatives.items():
        published = url and (
            db.execute("SELECT 1 FROM mktnews_links WHERE url = ?", (url,)).fetchone()
            or has_legacy_url(db, MKTNEWS, code_of(url))
        )
        if not published and counts[url] <= 1:
            fresh.append(url)
            continue
        protected.add(url)
        # 已发布链接的修订行（跨轮重来的同 url 行）用 nv1 版本码落盘，
        # 同 url 的 title 修订各占一行 seen；批内首发行保留 url_code。
        if published:
            for r in rows:
                if r["url"] == url and not r.get("_calendar_values"):
                    r["_published_revision"] = True
        # A confirmed link with an unseen revision in this batch competes in the
        # minhash cluster so a first-seen neighbor cannot steal its slot; one
        # whose versions are all already recorded does not.
        if any(item["_vcode"] not in exact for item in rows
               if item["url"] == url and item["text"] and not item.get("_calendar_values")):
            contested.append(url)
    # fresh 孤行也要与 protected 代表同场聚类：全 exact 轮里 revision 已登记，
    # 没有锚 first-seen 邻居会单独成簇漏进来。锚只认 seen 里留有落盘证据的
    # 代表——--reset 清空 seen 后重新接纳（不吞重放的邻居）。
    anchors = [
        representatives[u]
        for u in sorted(protected)
        if db.execute(
            "SELECT 1 FROM seen WHERE code IN (?, ?) AND floor = 1 AND board = ?",
            (representatives[u]["_vcode"], code_of(representatives[u]["url"]),
             MKTNEWS),
        ).fetchone()
    ]
    kept = {r["url"] for r in dedup_rows(
        anchors + [representatives[u] for u in contested + fresh]
    )}
    return [r for r in rows if not r["text"] or r.get("_calendar_values")
            or r["url"] in protected or r["url"] in kept]


# 整轮并行只敢碰纯 HTTP 的源：opencli 吃守护进程、cdp 吃 Kaze 共享标签、
# MICROSOFT 有版本链语义，都留在串行道。陶股吧游标在 worker.py，不在这条路上。
PARALLEL_KINDS = {"rss", "json_list"}


def _parallel_safe(src: dict) -> bool:
    if src["id"] in (MICROSOFT, jin10_mcp_poll.SOURCE):
        return False
    cfg = src.get("config") or {}
    return src["kind"] in PARALLEL_KINDS or "itemSelector" in cfg


def _guarded_parse(
    src: dict,
    client: httpx.Client,
    seen: "set | SeenSet",
    outdir: Path,
    feed_cache: RssFeedCache | None = None,
):
    # The same dispatch serves the prefetch workers and the serial sources.
    try:
        if src["id"] in METADATA_FEEDS:
            return ("meta", parse_metadata_rss(src, client))
        if src["kind"] == "miit_list":
            return ("rows", parse_miit(src, client))
        if src["kind"] == "rss":
            return ("rows", parse_rss(src, client, seen, outdir, feed_cache=feed_cache))
        if src["kind"] == "opencli":
            return ("rows", parse_opencli(src))
        if src["kind"] == "cdp_json":
            return ("rows", parse_cdp_json(src))
        if src["kind"] == "cdp_html":
            return ("rows", parse_cdp_html(src))
        if src["kind"] == "json_list":
            return ("rows", parse_json(src, client))
        if "itemSelector" in (src.get("config") or {}) or (src.get("config") or {}).get("adapter"):
            return ("rows", parse_web(src, client))
        return ("rows", parse_json(src, client))
    except Exception as e:  # noqa: BLE001
        return ("exc", e)


def _capture_parse(src, client, seen, outdir, feed_cache: RssFeedCache | None = None):
    if src["id"] == jin10_mcp_poll.SOURCE:
        try:
            rows, batch = jin10_mcp_poll.poll(ROOT / "data")
            return "rows", rows, batch
        except Exception as exc:
            return "exc", exc, None
    kind, value = _guarded_parse(src, client, seen, outdir, feed_cache=feed_cache)
    if isinstance(value, Deferred):
        return "deferred", value, None
    if kind == "meta":
        return "meta", value, capture(
            ROOT / "data" / "acquisition-cache.sqlite3",
            "news:" + src["id"],
            value[0],
            stage="parsed_rows",
        )
    batch_id = capture(
        ROOT / "data" / "acquisition-cache.sqlite3",
        "news:" + src["id"],
        value if kind == "rows" else None,
        stage="parsed_rows",
        error=type(value).__name__ if kind == "exc" else None,
    )
    return kind, value, batch_id


def write_part(path, rows, schema):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    try:
        pq.write_table(
            pa.Table.from_pylist(rows, schema=schema), tmp, compression="snappy"
        )
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def run_snapshot(selector: str) -> None:
    """快照式读取：按源 id 或 accessTier 拉当下数据，stdout 输出 JSON。

    不写 parquet、不记 seen、不进 pipeline、不动 health——有接口就行，
    数据按需现取，跟人打开页面看一眼一样。限流仍走 HostPolicy 事件钩子。
    """
    sources = load_sources()
    if selector in ("official", "contractless"):
        picked = [
            s for s in sources if (s.get("config") or {}).get("accessTier") == selector
        ]
        if not picked:
            raise SystemExit(f"no sources tagged accessTier={selector}")
    else:
        picked = [s for s in sources if s["id"] == selector]
        if not picked:
            raise SystemExit(f"unknown source id: {selector}")
    out = []
    feed_cache = RssFeedCache()
    with httpx.Client(
        headers={"User-Agent": UA},
        follow_redirects=True,
        timeout=25,
    ) as client:
        for src in picked:
            kind, value = _guarded_parse(src, client, set(), ROOT / "data", feed_cache=feed_cache)
            entry = {"source": src["id"], "tier": (src.get("config") or {}).get("accessTier")}
            if kind == "rows":
                entry["ok"] = True
                entry["rows"] = value
            elif kind == "meta":
                entry["ok"] = True
                entry["rows"] = value[0]
                entry["rejected"] = value[1]
            else:
                entry["ok"] = False
                entry["error"] = f"{type(value).__name__}: {value}"
            out.append(entry)
    print(json.dumps(out, ensure_ascii=False, indent=2))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", help="只跑一个 source id")
    ap.add_argument("--limit", type=int, default=0, help="最多跑几个源，0=全部")
    ap.add_argument("--reset", help="清掉该 board 的 seen 后重抓")
    ap.add_argument(
        "--followup-once",
        action="store_true",
        help="本轮新入库的金十快讯最多触发两项发行人公告核对（不回访金十）",
    )
    ap.add_argument(
        "--x-limit", type=int, default=0, help="每轮只跑 N 个 X 源，轮换；0=全部"
    )
    ap.add_argument(
        "--tier",
        help="只跑该 accessTier（official/contractless）的源，配合 interval_minutes 门控",
    )
    ap.add_argument("--status", action="store_true", help="只输出源状态视图后退出")
    ap.add_argument(
        "--snapshot",
        help="快照式读取：按源 id 或 accessTier（official/contractless）拉当下数据，"
        "stdout 输出 JSON，不落 parquet、不记 seen、不进 pipeline；与 --reset/--followup-once/--x-limit 互斥",
    )
    a = ap.parse_args()
    if a.snapshot and (a.reset or a.followup_once or a.x_limit):
        ap.error(
            "--snapshot cannot be combined with --reset/--followup-once/--x-limit"
        )
    if a.followup_once and (a.source != "jin10-flash" or a.reset):
        ap.error(
            "--followup-once requires --source jin10-flash and cannot be used with --reset"
        )
    followup_run = uuid.uuid4().hex if a.followup_once else None
    if a.status:
        print_status()
        return
    if a.snapshot:
        run_snapshot(a.snapshot)
        return
    followup_new = followup_queued = 0
    if a.source == SEC_10K and not a.reset:
        try:
            sec_user_agent()
        except SourceUnavailable as e:
            print(f"unavailable {SEC_10K}: {e}", flush=True)
            raise SystemExit(2) from None

    sources = load_sources()
    print(f"注册表 sha256:{registry_sha()} 源 {len(sources)}", flush=True)
    next_x_offset = None
    if a.x_limit > 0 and not (a.source or a.reset):
        offset_path = ROOT / "data" / "x_offset.json"
        xs = [s for s in sources if s["id"].startswith("x-")]
        rest = [s for s in sources if not s["id"].startswith("x-")]
        off = 0
        try:
            off = json.loads(offset_path.read_text(encoding="utf-8")).get("n", 0) % max(
                len(xs), 1
            )
        except FileNotFoundError:
            pass
        pick = xs[off : off + a.x_limit]
        if pick and not a.limit:
            next_x_offset = off + len(pick)
        sources = rest + pick
        print(f"X 轮换：本轮 {len(pick)} 个，offset {off}", flush=True)
    db = open_state(ROOT / "data" / "state.db")
    if a.reset:
        n = db.execute("DELETE FROM seen WHERE board = ?", (a.reset,)).rowcount
        # 加 board 列之前的新闻行都挂在 'bbs' 下，按 12 位 hex 的 code 识别
        n += db.execute(
            "DELETE FROM seen WHERE board = 'bbs' AND length(code) = 12 "
            "AND code NOT GLOB '*[^0-9a-f]*'"
        ).rowcount
        db.commit()
        print(f"已清 {a.reset} 的 seen: {n} 条")
        return
    seen = SeenSet(db)
    gate = HostPolicy(ROOT / "data/news-host-policy.sqlite3")
    client = httpx.Client(
        headers={"User-Agent": UA}, follow_redirects=True, event_hooks=gate.hooks()
    )
    outdir = ROOT / "data" / "parquet" / "board=news"

    done = skipped = 0
    selected_feed_failed = False
    h = load_health()
    now = time.time()
    jobs = []
    for src in sources:
        if a.source and src["id"] != a.source:
            continue
        if a.tier and (src.get("config") or {}).get("accessTier") != a.tier:
            continue
        metadata_feed = src["id"] in METADATA_FEEDS
        rejected = 0
        st = h.get(src["id"], {})
        if src["id"] == jin10_mcp_poll.SOURCE and st.get("adapter") != "jin10_mcp":
            # A hold on the retired HTTP endpoint does not describe the guarded MCP service.
            st = h[src["id"]] = {"adapter": "jin10_mcp"}
        if (
            st.get("reason") in ("HTTP 401", "HTTP 403")
            and not st.get("response_host")
            and gate.legacy_blocked("news:" + src["id"], st.get("last") or 0)
        ):
            print(
                f"deferred {src['id']}: permission review (legacy source receipt)",
                flush=True,
            )
            skipped += 1
            continue
        retry_at = retry_time(st)
        if (
            retry_at is not None
            and now < retry_at
            and (
                not a.source
                or a.followup_once
                or st.get("reason") in ("HTTP 429", "HTTP 503")
            )
        ):
            print(f"backoff {src['id']} (retry_at={retry_at})", flush=True)
            skipped += 1
            continue
        interval = src.get("interval_minutes")
        # interval_minutes 门控：距上次成功不足间隔就跳过；显式 --source 不受限。
        last_ok = st.get("last_success_at")
        if (
            type(interval) is int
            and not a.source
            and last_ok
            and now - last_ok < interval * 60
        ):
            print(f"deferred {src['id']} (interval={interval}m)", flush=True)
            skipped += 1
            continue
        if src["kind"] in SKIP:
            print(f"skip {src['id']} ({src['kind']})", flush=True)
            skipped += 1
            continue
        jobs.append(src)
    if a.limit:
        jobs = jobs[: a.limit]
    # 解析预热：纯 HTTP 源并发抓，主循环只取结果；提交仍按源顺序串行，
    # seen/去重/落盘/health 的字节与串行一致。限流类异常照原样走慢道分支。
    feed_cache = RssFeedCache()
    warmed: dict[str, tuple] = {}
    todo = [s for s in jobs if _parallel_safe(s)]
    if todo:
        with ThreadPoolExecutor(max_workers=4) as ex:
            for src, outcome in zip(
                todo,
                ex.map(
                    lambda s: _capture_parse(s, client, seen, outdir, feed_cache=feed_cache),
                    todo,
                ),
            ):
                warmed[src["id"]] = outcome
    for src in jobs:
        regular_jin10 = src["id"] == "jin10-flash" and not (a.source or a.reset)
        if regular_jin10:
            import flash.followup as flash_followup

            followup_run = "poll-" + uuid.uuid4().hex
        st = h.setdefault(src["id"], {})
        started = monotonic()
        print(
            f"start {src['id']} at={time.strftime('%Y-%m-%dT%H:%M:%S%z')}",
            flush=True,
        )
        kind, payload, batch_id = (
            warmed.pop(src["id"])
            if src["id"] in warmed
            else _capture_parse(src, client, seen, outdir, feed_cache=feed_cache)
        )
        if kind == "deferred":
            st["deferred"] = dict(
                at=time.time(),
                host=payload.host,
                reason=payload.reason,
                retry_at=payload.retry_at,
            )
            save_health(h)
            print(f"deferred {src['id']}: {payload}", flush=True)
            skipped += 1
            continue
        st.pop("deferred", None)
        st.pop("response_host", None)
        if kind == "exc":
            exc = payload
            checked_at = time.time()
            reason, retry_at = failure_details(exc, checked_at)
            print(
                f"fail {src['id']}: {reason} elapsed={monotonic() - started:.2f}s",
                flush=True,
            )
            mark(
                h,
                src["id"],
                False,
                checked_at,
                failed=True,
                reason=reason,
                retry_at=retry_at,
            )
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.extensions.get(
                "news_access_hold"
            ):
                st["response_host"] = exc.request.url.host
            if regular_jin10:
                with db:
                    flash_followup.record_poll(
                        db, followup_run, sys.argv, outcome="parse_error", reason=reason
                    )
            selected_feed_failed = bool(a.source and src["id"] in METADATA_FEEDS)
            save_health(h)
            skipped += 1
            continue
        if src["id"] == jin10_mcp_poll.SOURCE:
            import flash.followup as flash_followup

            parsed = len(payload)
            with db:
                written, followup_queued = jin10_mcp_poll.publish(
                    db,
                    ROOT,
                    payload,
                    batch_id,
                    run_id=followup_run,
                    regular=regular_jin10,
                )
            followup_new = written
            mark(
                h,
                src["id"],
                bool(parsed),
                time.time(),
                parsed=parsed,
                written=written,
                reason=None if parsed else "no parsed items",
            )
            st["mcp_snapshot"] = batch_id
            save_health(h)
            print(
                f"{st['outcome']} {src['id']} snapshot={batch_id} written={written}",
                flush=True,
            )
            if (
                regular_jin10
                and (ROOT / "data/ops/jin10-mcp/flash-history.sqlite3").is_file()
            ):
                import jin10.mcp_history as jin10_mcp_history

                try:
                    print(
                        "jin10 history",
                        jin10_mcp_history.maintain(ROOT / "data", 8),
                        flush=True,
                    )
                except (RuntimeError, ValueError, OSError, sqlite3.Error) as exc:
                    print(
                        f"jin10 history paused: {type(exc).__name__}: {exc}", flush=True
                    )
            done += 1
            continue
        if kind == "meta":
            rows, rejected = payload
        else:
            rows = payload
            rejected = 0
        parsed = len(rows)
        # 先记 journal（真见即记，含预 seen 重复），后过滤 seen：parquet 成败不影响 sightings。
        # _legacy_known 按同源同 board 的旧 seen 逐行判定，不是一律 True。
        for r in rows:
            r["_legacy_known"] = (
                db.execute(
                    "SELECT 1 FROM seen WHERE code = ? AND board = ?",
                    (r.get("code"), src["id"]),
                ).fetchone()
                is not None
            )
        with db:
            record_observations(db, "news:" + src["id"], rows)
        if (
            src["id"] in VERSIONED_KINDS
            or src["kind"] in VERSIONED_KINDS
        ) and not metadata_feed and src["id"] not in WIRE_FEEDS:
            # 版本化源按全签名判定新观察，不走 legacy seen 短路。
            # bodyFromUrl 详情抓取放在滤重之前：404 空正文先落盘，
            # 恢复轮的全文对空正文是"更精"观察，能自然落盘（无需 --reset）。
            if (
                src["kind"] == "rss"
                and src["id"] != MICROSOFT
                and (src.get("config") or {}).get("bodyFromUrl")
            ):
                fill_rss_bodies(rows, client, src)
            recover_versioned_news(db, outdir, src["id"])
            rows = new_observations(rows, db, src["id"], outdir)
            if src["id"] == MICROSOFT:
                add_microsoft_details(rows, db, client)
            p = publish_versioned_news(db, outdir, src["id"], rows)
            if p is None:
                rows = []
            else:
                seen.update(r["code"] for r in rows)
            mark(h, src["id"], bool(parsed), time.time(), parsed=parsed,
                 written=len(rows), reason=None if parsed else "no parsed items")
            print(
                f"ok   {src['id']:26s} {len(rows):4d} 行"
                f" elapsed={monotonic() - started:.2f}s",
                flush=True,
            )
            save_health(h)
            if parsed:
                _auto_pipeline(src["id"], batch_id)
            if parsed and not (a.source or a.reset) and src["id"] == "cn-gelonghui-live":
                import jin10.backfill as jin10_backfill

                try:
                    result = jin10_backfill.after_poll(
                        ROOT / "data", db, src, batch_id, client
                    )
                    if result:
                        print(
                            f"{src['id']} history {result['status']}: {result['receipt']}",
                            flush=True,
                        )
                except Exception as exc:
                    # A history failure does not invalidate the committed live poll.
                    print(
                        f"{src['id']} history incomplete for {batch_id}: {exc}", flush=True
                    )
            done += 1
            if a.limit and done >= a.limit:
                break
            continue
        rows = [r for r in rows if r["code"] not in seen]
        if (
            src["kind"] == "rss"
            and src["id"] != MICROSOFT
            and (src.get("config") or {}).get("bodyFromUrl")
        ):
            fill_rss_bodies(rows, client, src)
        if src["kind"] == "rss":
            # Same-URL observations may differ within this batch despite sharing a persistent code.
            by_observation = {}
            for item in rows:
                key = (
                    item["source"],
                    item["url"],
                    item["title"],
                    item["text"],
                    item["created_at"],
                )
                by_observation.setdefault(key, item)
            rows = list(by_observation.values())
        elif src["id"] == MKTNEWS:
            rows = dedup_mktnews(rows)
        elif src["id"] in EXACT_DEDUP_SOURCES:
            # Text-only MinHash would discard distinct URLs or clock-only revisions.
            by_code = {}
            for item in rows:
                by_code.setdefault(item["code"], item)
            rows = list(by_code.values())
        else:
            rows = dedup_rows(rows)
        if rejected and not rows:
            print(f"fail {src['id']}: kept=0 rejected={rejected}", flush=True)
            mark(
                h,
                src["id"],
                False,
                time.time(),
                parsed=0,
                reason=f"{rejected} rejected entries",
            )
            save_health(h)
            selected_feed_failed = bool(a.source)
            done += 1
            if a.limit and done >= a.limit:
                break
            continue
        if rejected:
            print(
                f"partial {src['id']}: kept={len(rows)} rejected={rejected}",
                flush=True,
            )
            selected_feed_failed = bool(a.source)
        if rows:
            schema = NEWS_SCHEMA if src["id"] == MICROSOFT else NEWS_BASE_SCHEMA
            buckets = partition_rows_by_month(rows)
            written_months = []
            for month in sorted(buckets):
                chunk = buckets[month]
                p = (
                    outdir
                    / month
                    / f"part-{time.strftime('%Y%m%d-%H%M%S')}-{src['id']}-{uuid.uuid4().hex}.parquet"
                )
                write_part(p, chunk, schema)
                written_months.append(month)
            checkpoints = [r["code"] for r in rows]
            if src["id"] == MICROSOFT:
                checkpoints.extend(r["_url_code"] for r in rows if "_url_code" in r)
            insert_seen = "INSERT OR IGNORE INTO seen VALUES (?, ?, ?)"
            db.executemany(insert_seen, [(code, 1, src["id"]) for code in checkpoints])
            db.commit()
            seen.update(checkpoints)
            mark(h, src["id"], True, time.time(), parsed=parsed, written=len(rows))
            print(
                f"ok   {src['id']:26s} {len(rows):4d} 行 -> {','.join(written_months)} [{st.get('state', 'ok')}]"
                f" elapsed={monotonic() - started:.2f}s",
                flush=True,
            )
        else:
            mark(
                h,
                src["id"],
                bool(parsed),
                time.time(),
                parsed=parsed,
                reason=None if parsed else "no parsed items",
            )
            print(
                f"{st['outcome']} {src['id']} [{st['state']}] elapsed={monotonic() - started:.2f}s",
                flush=True,
            )
        save_health(h)
        if parsed:
            _auto_pipeline(src["id"], batch_id)
        if parsed and not (a.source or a.reset) and src["id"] == "cn-gelonghui-live":
            import jin10.backfill as jin10_backfill

            try:
                result = jin10_backfill.after_poll(
                    ROOT / "data", db, src, batch_id, client
                )
                if result:
                    print(
                        f"{src['id']} history {result['status']}: {result['receipt']}",
                        flush=True,
                    )
            except Exception as exc:
                # A history failure does not invalidate the committed live poll.
                print(
                    f"{src['id']} history incomplete for {batch_id}: {exc}", flush=True
                )
        done += 1
        if a.limit and done >= a.limit:
            break
    if next_x_offset is not None:
        tmp = offset_path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            tmp.write_text(json.dumps({"n": next_x_offset}), encoding="utf-8")
            tmp.replace(offset_path)
        finally:
            tmp.unlink(missing_ok=True)
    print(f"完成 {done} 个源，跳过 {skipped}")
    if followup_run:
        receipts = []
        if followup_queued:
            with httpx.Client(
                timeout=8, follow_redirects=False, event_hooks=gate.hooks()
            ) as public:
                receipts = flash_followup.drain(
                    db,
                    followup_run,
                    public,
                    artifact_root=ROOT / "data/ops/filing-objects",
                )
        print(
            "followup "
            + json.dumps(
                dict(
                    run_id=followup_run,
                    new=followup_new,
                    queued=followup_queued,
                    results=receipts,
                ),
                ensure_ascii=False,
            ),
            flush=True,
        )
    if selected_feed_failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

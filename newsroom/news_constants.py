"""Schemas, source registries, constants, and exception types for news collection."""

import re
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa

from newsroom.temporal import TIME_FIELDS
from nmd_runtime.scrape import SCHEMA

NEWS_BASE_SCHEMA = SCHEMA
for _temporal_field in TIME_FIELDS:
    NEWS_BASE_SCHEMA = NEWS_BASE_SCHEMA.append(pa.field(_temporal_field, pa.string()))
NEWS_SCHEMA = NEWS_BASE_SCHEMA.append(pa.field("body_complete", pa.bool_()))
MCP_FLASH_SCHEMA = NEWS_SCHEMA.append(pa.field("observed_at", pa.string())).append(
    pa.field("mcp_receipt", pa.int64())
)

ROOT = Path(__file__).resolve().parent.parent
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

_VALID_MONTH = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])(?:$|[^0-9])")

SCRIPT_ASSIGNMENT = re.compile(
    r"(?:(?:var|let|const)\s+|window\s*\.\s*)?([\w$]+)\s*=\s*"
)

HEALTH = ROOT / "data" / "health.json"

class CapabilityGap(ValueError):
    """版式漂移：选择器命中条目但一条都抽不出，不冒充合法零新闻。"""

PROBE_SECONDS = 6 * 3600

# 整轮并行只敢碰纯 HTTP 的源：opencli 吃守护进程、cdp 吃 Kaze 共享标签、
# MICROSOFT 有版本链语义，都留在串行道。陶股吧游标在 worker.py，不在这条路上。
PARALLEL_KINDS = {"rss", "json_list"}

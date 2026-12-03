"""新闻源采集：读 sources.json，按 kind 与选择器路由解析（rss/json_list/opencli/cdp_json/cdp_html；
任何带 itemSelector 的配置走 parse_web），落同一套 parquet。

x_search（需 X 授权）跳过。
"""
import argparse
import hashlib
import json
import os
import re
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

import feedparser
import httpx
from lxml import etree
from lxml import html as LH
import pyarrow as pa
import pyarrow.parquet as pq

from scrape import SCHEMA, dedup_rows, open_state

ROOT = Path(__file__).parent
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
SKIP = {"x_search"}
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
TENCENT = "cn-tencent-724"
FASTBULL = "cn-fastbull-news"
VERSIONED_KINDS = {"rss", "json_list", "opencli"}
MKTNEWS = "intl-mktnews-flash"
MICROSOFT = "rss-microsoft-news"
MICROSOFT_FEED = "https://news.microsoft.com/feed/"
MICROSOFT_ARTICLE = re.compile(r"https://news\.microsoft\.com/source/[0-9]{4}/[0-9]{2}/[0-9]{2}/[a-z0-9-]+/")
INCOMPLETE_ARTICLE = re.compile(
    r"\[\s*(?:…|\.{3})\s*\]|\b(?:read (?:the )?(?:full|original) (?:article|story)|continue reading)\b",
    re.I,
)
RSS_CLOCK = re.compile(r"(?<!\d)\d{2}:\d{2}(?::(\d{2})(?:\.(\d+))?)?")
RSS_INDEX_ARTICLES = {
    "www.chinanews.com.cn": r"/[a-z]+/[0-9]{4}/[0-9]{2}-[0-9]{2}/[0-9]+\.shtml",
    "www.ifanr.com": r"/[0-9]+/?",
    "www.oschina.net": r"/news/[0-9]+(?:/[A-Za-z0-9-]+)?",
    "www.leiphone.com": r"/category/industrynews/[A-Za-z0-9]+\.html",
}
RSS_INDEX_PUBDATE = re.compile(
    r"(?:[A-Za-z]{3},\s+)?[0-9]{1,2}\s+[A-Za-z]{3}\s+[0-9]{4}\s+"
    r"[0-9]{2}:[0-9]{2}:[0-9]{2}\s+(?:[+-](?:[01][0-9]|2[0-3])[0-5][0-9]|GMT|UT|UTC)"
)
WIRE_FEEDS = {TENCENT, FASTBULL}
ARTICLE_KEY = re.compile(r"[A-Za-z0-9_-]+(?:[?#][^\s]*)?")
TENCENT_ARTICLE_PREFIX = "https://view.inews.qq.com/a/"
TENCENT_CLOCK = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})?"
)
UTC_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class NonJson(RuntimeError):
    """返回的不是 JSON（登录页/验证页/HTML），需要站点专用解析。"""


class SourceUnavailable(RuntimeError):
    """The source cannot run without its operator-supplied identity."""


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
    {"id": "oc-eastmoney-kuaixun", "name": "东财 · 7x24 快讯", "kind": "opencli",
     "config": {"argv": ["eastmoney", "kuaixun", "-f", "json"]}},
    {"id": "oc-eastmoney-announcement", "name": "东财 · 沪深公告", "kind": "opencli",
     "config": {"argv": ["eastmoney", "announcement", "--limit", "100", "-f", "json"]}},
    {"id": "oc-36kr-news", "name": "36氪 · 最新", "kind": "opencli",
     "config": {"argv": ["36kr", "news", "-f", "json"]}},
    {"id": "oc-aibase-news", "name": "AIbase · 日报", "kind": "opencli",
     "config": {"argv": ["aibase", "news", "-f", "json"]}},
    {"id": "oc-ths-hotrank", "name": "同花顺 · 热股榜", "kind": "opencli",
     "config": {"argv": ["ths", "hot-rank", "-f", "json"]}},
    {"id": "oc-bloomberg-markets", "name": "彭博 · 市场", "kind": "opencli",
     "config": {"argv": ["bloomberg", "markets", "-f", "json"]}},
    {"id": "oc-hackernews-top", "name": "Hacker News · Top", "kind": "opencli",
     "config": {"argv": ["hackernews", "top", "-f", "json"]}},
    # (b) cdp_json 分区：走 cdp 抓 JSON 的源追加在此。
    {"id": "cn-xueqiu-hot", "name": "雪球 · 热门动态", "kind": "cdp_json",
     "config": {"domain": "xueqiu.com",
                "url": "https://www.xueqiu.com/statuses/hot/listV2.json?since_id=-1&max_id=-1&size=20",
                "itemsPath": "items",
                "titlePaths": ["original_status.title"],
                "summaryPaths": ["original_status.text"],
                "publishedAtPath": "original_status.created_at",
                "publishedAtUnit": "epoch_ms",
                "urlTemplate": "https://xueqiu.com/statuses/{raw:id}"}},
]

# (c) X 分区：加 X 账号改 X_WATCH，加 X 新流在下方两行追加。
X_WATCH = ["Reuters", "zerohedge", "Isalmwp", "LMDFinance", "NekoStranding",
           "nehalzzzz1", "cryptoxiao", "Balder13946731", "akitabtc",
           "LumaoDoggie", "solavia_A", "DeItaone", "FirstSquawk", "EliasVanceQuant",
           "LabSpeculation",
           "shtanga0x", "Boywus", "yourQuantGuy", "UST_mean", "0xDC_MA",
           "gch_enbsbxbs", "ApriloneHS", "Metabape", "brucexu_eth"]

EXTRA += [{"id": f"x-{u.lower()}", "name": f"X · {u}", "kind": "opencli",
           "config": {"argv": ["twitter", "tweets", u, "-f", "json"],
                      "urlTemplate": f"https://x.com/{u}/status/{{raw:id}}"}} for u in X_WATCH]
EXTRA += [{"id": "x-following", "name": "X · 关注流", "kind": "opencli",
           "config": {"argv": ["twitter", "timeline", "--type", "following", "-f", "json"],
                      "urlTemplate": "https://x.com/{raw:author}/status/{raw:id}"}}]
# (d) opencli 批量家族：Crypto、A 股等同类批量源在此追加。
EXTRA += [{"id": f"oc-{n}", "name": f"Crypto · {n}", "kind": "opencli",
           "config": {"argv": argv}} for n, argv in [
    ("coingecko-trending", ["coingecko", "trending", "-f", "json"]),
    ("coingecko-global", ["coingecko", "global", "-f", "json"]),
    ("defillama-protocols", ["defillama", "protocols", "-f", "json"]),
    ("coingecko-derivatives", ["coingecko", "derivatives", "-f", "json"]),
]]
EXTRA += [{"id": f"oc-{n}", "name": f"A股 · {n}", "kind": "opencli",
           "config": {"argv": argv}} for n, argv in [
    ("longhu", ["eastmoney", "longhu", "-f", "json"]),
    ("money-flow", ["eastmoney", "money-flow", "-f", "json"]),
    ("convertible", ["eastmoney", "convertible", "-f", "json"]),
    ("etf", ["eastmoney", "etf", "-f", "json"]),
]]
EXTRA += [{"id": "oc-northbound", "name": "北向资金 · 分钟", "kind": "opencli",
           "config": {"argv": ["eastmoney", "northbound", "-f", "json"]}}]
# (e) json_api 分区：巨潮类 JSON 接口源追加在此。
EXTRA += [{"id": "cn-bjse-announcements", "name": "北交所 · 公告", "kind": "json_list",
           "config": {"url": "http://www.cninfo.com.cn/new/hisAnnouncement/query",
                      "mode": "json_api",
                      "headers": {"accept": "*/*", "x-requested-with": "XMLHttpRequest",
                                  "referer": "http://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclosure/list/search"},
                      "bodyForm": {"pageNum": "1", "pageSize": "30", "column": "bjse",
                                   "tabName": "fulltext", "plate": "bj", "stock": "",
                                   "searchkey": "", "secid": "", "category": "", "trade": "",
                                   "seDate": "", "sortName": "", "sortType": "", "isHLtitle": "true"},
                      "itemsPath": "announcements",
                      "titlePaths": ["announcementTitle"],
                      "summaryTemplate": "{raw:secName}（{raw:secCode}）",
                      "publishedAtPath": "announcementTime", "publishedAtUnit": "epoch_ms",
                      "externalIdPath": "announcementId",
                      "urlTemplate": "http://static.cninfo.com.cn/{raw:adjunctUrl}"}}]
# (f) AI rss 批量：新增 AI rss 源在下方列表追加，hf-blog 正文补丁循环紧随其后勿动。
EXTRA += [{"id": n, "name": f"AI · {n}", "kind": "rss",
           "config": {"feedUrl": u}} for n, u in [
    ("openai-news", "https://openai.com/news/rss.xml"),
    ("deepmind-blog", "https://deepmind.google/blog/rss.xml"),
    ("hf-blog", "https://huggingface.co/blog/feed.xml"),
    ("qbitai", "https://www.qbitai.com/feed"),
]]
for _s in EXTRA:
    if _s["id"] == "hf-blog":
        _s["config"]["bodyFromUrl"] = True
        _s["config"]["bodySelector"] = "div.blog-content"
# (g) 热榜 opencli：新增热榜类网关源在此追加。
EXTRA += [{"id": n, "name": f"热榜 · {n}", "kind": "opencli",
           "config": {"argv": argv}} for n, argv in [
    ("toutiao", ["toutiao", "hot", "-f", "json"]),
    ("weibo", ["weibo", "hot", "-f", "json"]),
]]
# (h) 政策与 cdp_html：gov-policy 及走 cdp 抓 HTML 的源追加在此。
EXTRA += [{"id": "oc-gov-policy", "name": "国务院 · 政策文件", "kind": "opencli",
           "config": {"argv": ["gov-policy", "recent", "-f", "json"]}},
          {"id": "cn-jiuyangongshe", "name": "韭研公社 · 异动", "kind": "cdp_html",
           "config": {"url": "https://www.jiuyangongshe.com/action",
                      "itemSelector": "li.row", "linkSelector": "a",
                      "bodyFromItem": True}},
          {"id": "cn-jiqizhixin", "name": "机器之心 · 最新", "kind": "cdp_html",
           "config": {"url": "https://www.jiqizhixin.com/articles",
                      "domain": "jiqizhixin.com",
                      "itemSelector": ".article-card", "linkSelector": "a",
                      "publishedAtSelector": ".article-card__time"}}]


def code_of(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


def row(source: str, url: str, title: str, text: str, ts: str, kind: str) -> dict:
    return {"code": code_of(url or f"{title}|{ts}"), "url": url, "board": source, "title": title,
            "floor": 1, "uid": "", "author": "", "created_at": ts,
            "text": text, "n_img": 0, "source": kind}


def fetch_rss(src: dict, client: httpx.Client) -> httpx.Response:
    feed_url = src["config"]["feedUrl"]
    sec = src["id"] == SEC_10K
    if sec:
        if not feed_url.startswith("https://www.sec.gov/cgi-bin/browse-edgar?"):
            raise ValueError("SEC identity is restricted to the official EDGAR feed")
        r = client.get(feed_url, timeout=25, headers={"User-Agent": sec_user_agent()}, follow_redirects=False)
    elif src["config"].get("indexOnly") is True:
        r = client.get(feed_url, timeout=25, follow_redirects=False)
    else:
        r = client.get(feed_url, timeout=25)
    r.raise_for_status()
    return r


def metadata_timestamp(raw: str, sec: bool) -> str:
    """Parse the original source field without lenient date rollover."""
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
    feed = feedparser.parse(fetch_rss(src, client).content)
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
        raw = dict.get(entry, "updated" if sec else "published", "")
        stamp = metadata_timestamp(raw, sec) if valid_link and title else ""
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


def rss_index_field(entry: etree._Element, tag: str) -> str:
    fields = entry.findall(tag)
    if len(fields) != 1 or len(fields[0]):
        return ""
    return (fields[0].text or "").strip()


def parse_rss_index(src: dict, client: httpx.Client) -> tuple[list, int]:
    feed_url = urlsplit(src["config"]["feedUrl"])
    path = RSS_INDEX_ARTICLES.get(feed_url.netloc)
    if feed_url.scheme != "https" or path is None:
        raise ValueError("not an official RSS index host")
    article = re.compile(rf"https://{re.escape(feed_url.netloc)}{path}(?:[?#][^\s\\<>\x00-\x1f\x7f]*)?")
    response = fetch_rss(src, client)
    # Read literal RSS fields; feedparser can synthesize links and dates from other tags.
    root = etree.fromstring(response.content, parser=etree.XMLParser(resolve_entities=False, no_network=True))
    channels = root.findall("channel")
    if (root.tag != "rss" or root.get("version") != "2.0"
            or root.getroottree().docinfo.doctype or len(channels) != 1):
        raise ValueError("invalid RSS 2.0 index feed")

    rows, rejected = [], 0
    for entry in channels[0].iterfind("item"):
        url = rss_index_field(entry, "link")
        title = rss_index_field(entry, "title")
        published = rss_index_field(entry, "pubDate")
        stamp = metadata_timestamp(published, sec=False) if RSS_INDEX_PUBDATE.fullmatch(published) else ""
        if article.fullmatch(url) and title and stamp:
            rows.append(row(src["id"], url, title, "", stamp, "rss"))
        else:
            rejected += 1
    return rows, rejected


def rss_timestamp(entry: dict) -> str:
    for field in ("published", "updated"):
        raw = dict.get(entry, field, "")
        parsed = dict.get(entry, f"{field}_parsed")
        if not parsed:
            continue
        if clock := RSS_CLOCK.search(raw):
            stamp = time.strftime("%Y-%m-%d %H:%M:%S" if clock[1] else "%Y-%m-%d %H:%M", parsed)
            fraction = (clock[2] or "").rstrip("0")
            return f"{stamp}.{fraction}" if fraction else stamp
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            return raw
    return ""


def microsoft_detail(client: httpx.Client, url: str) -> dict | None:
    try:
        response = client.get(url, timeout=10, follow_redirects=False)
        mime = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if response.status_code != 200 or str(response.url) != url or mime != "text/html":
            return None
        doc = LH.fromstring(response.content, parser=LH.HTMLParser(encoding=response.encoding, no_network=True))
        if doc.xpath("//head/link[@rel='canonical']/@href") != [url] or doc.xpath("//head/link[@rel='next']"):
            return None
        headings = doc.cssselect("main h1")
        bodies = doc.cssselect("main section.mssrc-legacy .column--content")
        if len(headings) != 1 or len(bodies) != 1:
            return None
        heading, body = headings[0], bodies[0]
        if any(node.xpath("ancestor-or-self::*[@hidden or @aria-hidden='true']") for node in (heading, body)):
            return None
        for block in (heading, body):
            for node in block.cssselect("script, style, [hidden], [aria-hidden='true']"):
                node.drop_tree()
        if body.cssselect("[aria-label='ellipsis'], [rel='next'], .page-links, .read-more, .more-link"):
            return None
        for node in body.cssselect("br, p, li, h2, h3, h4, h5, h6, td, th, blockquote"):
            node.tail = "\n" + (node.tail or "")
        title, text = heading.text_content().strip(), body.text_content().strip()
        if not title or not text or INCOMPLETE_ARTICLE.search(text):
            return None
    except (httpx.HTTPError, LH.etree.LxmlError, LookupError, ValueError):
        return None
    stamps = doc.xpath("//head/meta[@property='article:published_time']/@content")
    stamp = stamps[0] if len(stamps) == 1 else ""
    try:
        if not TENCENT_CLOCK.fullmatch(stamp) or datetime.fromisoformat(stamp).tzinfo is None:
            stamp = ""
    except ValueError:
        stamp = ""
    return {**row(MICROSOFT, url, title, text, stamp, "html"), "body_complete": True}


def normalize_title(value: str) -> str:
    return re.sub(r"[^0-9a-z一-鿿]+", " ", (value or "").casefold()).strip()


def title_variants(value: str) -> set[str]:
    """Feed titles may carry a publisher prefix the article page drops."""
    variants = {normalize_title(value)}
    if ": " in value:
        variants.add(normalize_title(value.split(": ", 1)[1]))
    return {v for v in variants if v}


def same_article(page_title: str, feed_title: str) -> bool:
    return bool(title_variants(page_title) & title_variants(feed_title))


def fetch_text(client: httpx.Client, url: str, selector: str, title: str) -> str:
    """Fetch the article body from its main container; fail closed on anything unconfirmed."""
    try:
        response = client.get(url, timeout=20)
    except Exception:  # noqa: BLE001
        return ""
    if response.status_code != 200:
        return ""
    mime = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if mime != "text/html":
        return ""
    try:
        doc = LH.fromstring(response.content, parser=LH.HTMLParser(no_network=True))
        containers = doc.cssselect(selector)
    except Exception:  # noqa: BLE001
        return ""
    if len(containers) != 1:
        return ""
    headings = [node.text_content().strip() for node in doc.cssselect("h1")]
    candidates = doc.xpath("//head/meta[@property='og:title']/@content") + headings
    if not any(same_article(candidate, title) for candidate in candidates):
        return ""
    paragraphs = [" ".join(node.text_content().split()) for node in containers[0].cssselect("p")]
    text = re.sub(r"\s+", " ", " ".join(part for part in paragraphs if part)).strip()
    if not text or INCOMPLETE_ARTICLE.search(text):
        return ""
    return text


def parse_rss(src: dict, client: httpx.Client) -> list:
    response = fetch_rss(src, client)
    feed = feedparser.parse(response.content)
    official = src["id"] == MICROSOFT and src["config"]["feedUrl"] == str(response.url) == MICROSOFT_FEED
    config = src["config"]
    out = []
    for e in feed.entries:
        url = e.get("link") or ""
        if not url:
            continue
        title = (e.get("title") or "").strip()
        body = e.get("summary") or e.get("content", [{}])[0].get("value") or ""
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()
        item = row(src["id"], url, title, text, rss_timestamp(e), "rss")
        if not text and config.get("bodyFromUrl") and config.get("bodySelector"):
            detail = fetch_text(client, url, config["bodySelector"], title)
            if detail:
                item["text"] = detail
                item["body_complete"] = True
        if (official and MICROSOFT_ARTICLE.fullmatch(url)
                and any(tag.get("term") == "Press Releases" for tag in e.get("tags", ()))):
            item["_microsoft_detail"] = True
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


def parse_fastbull(cfg: dict, doc) -> list:
    out = []
    for card in doc.cssselect(cfg["itemSelector"]):
        href = card.get("href") or ""
        if not href or not href.isprintable() or any(ch.isspace() for ch in href):
            continue
        try:
            url = urljoin(cfg["url"], href)
        except ValueError:
            continue
        if not any(url.startswith(prefix) and ARTICLE_KEY.fullmatch(url[len(prefix):])
                   for prefix in cfg["allowUrlPrefixes"]):
            continue

        titles = card.cssselect(cfg["titleSelector"])
        summaries = card.cssselect(cfg["summarySelector"])
        times = card.cssselect(cfg["publishedAtSelector"])
        clock = (times[0].get(cfg["publishedAtAttribute"]) or "") if len(times) == 1 else ""
        title = " ".join(titles[0].text_content().split()) if titles else ""
        body = " ".join(summaries[0].text_content().split()) if summaries else ""
        ts = ""
        if re.fullmatch(r"[0-9]{13}", clock):
            ts = (UTC_EPOCH + timedelta(milliseconds=int(clock))).isoformat(timespec="milliseconds")
        item = row(FASTBULL, url, title, body, ts, "html")
        item["code"] = code_of(json.dumps((FASTBULL, url, title, body, ts), ensure_ascii=False))
        out.append(item)
    return out


def parse_web_html(src: dict, html: str) -> list:
    """按配置里的选择器从 HTML 抽列表。"""
    cfg = src["config"]
    doc = LH.fromstring(html)
    if src["id"] == FASTBULL:
        return parse_fastbull(cfg, doc)
    out = []
    for it in doc.cssselect(cfg["itemSelector"]):
        a = it.cssselect(cfg["linkSelector"])
        if not a:
            txt = re.sub(r"\s+", " ", it.text_content()).strip()
            if txt:
                out.append(row(src["id"], cfg["url"], txt[:60], txt, "", "html"))
            continue
        href = urljoin(cfg["url"], a[0].get("href") or "")
        title = (a[0].text_content() or "").strip()
        t = it.cssselect(cfg["publishedAtSelector"]) if cfg.get("publishedAtSelector") else []
        ts = (t[0].text_content() or "").strip() if t else ""
        if src["id"] == "cn-10jqka-news":
            ts = parse_10jqka_time(href, ts) if len(t) == 1 else ""
        elif ts in ("今天", "昨天"):
            from datetime import date, timedelta
            ts = str(date.today() - timedelta(days=1 if ts == "昨天" else 0))
        body = re.sub(r"\s+", " ", it.text_content()).strip() if cfg.get("bodyFromItem") else title
        out.append(row(src["id"], href, title, body, ts, "html"))
    return out


def parse_web(src: dict, client: httpx.Client) -> list:
    cfg = src["config"]
    r = client.get(cfg["url"], headers=cfg.get("headers") or {}, timeout=25)
    if "CertPage" in str(r.url):
        raise NonJson("WAF 挑战页")
    r.raise_for_status()
    return parse_web_html(src, r.text)


def parse_cdp_html(src: dict) -> list:
    """需要登录态的列表页：在 Kaze 的真实标签里取 HTML，再用同样的选择器解析。"""
    from browser_fetch import fetch
    cfg = src["config"]
    html = fetch(cfg["url"], wait=3.0, domain=cfg.get("domain", "jiuyangongshe.com"))
    return parse_web_html(src, html)



def dig(obj, path: str):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def expand_template(template: str, item: dict) -> str:
    """Resolve raw-prefixed or bare paths, omitting missing and null values."""
    def replace(match):
        value = dig(item, match.group(1))
        return "" if value is None else str(value)

    return re.sub(r"\{(?:raw:)?(\w+(?:\.\w+)*)\}", replace, template)


def first_json(text: str):
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                return dec.raw_decode(text[i:])[0]
            except Exception:  # noqa: BLE001
                continue
    return None


def json_after(text: str, key: str):
    """找 `key` 后面紧跟的 JSON 数组/对象（HTML 里内嵌的 initialArticles 之类）。"""
    dec = json.JSONDecoder()
    i = text.find(key)
    while i != -1:
        j = i + len(key)
        while j < len(text) and text[j] in " \t\r\n=:'\"":
            j += 1
        if j < len(text) and text[j] in "[{":
            try:
                obj = dec.raw_decode(text[j:])[0]
                if obj not in ([], {}, ""):
                    return obj
            except Exception:  # noqa: BLE001
                pass
        i = text.find(key, i + 1)
    return None


def load_payload(r, cfg: dict):
    if "json" in r.headers.get("content-type", ""):
        return r.json()
    text = r.text
    if "aliyun_waf" in text[:3000] or "renderData" in text[:3000]:
        raise NonJson("阿里云 WAF 挑战页")
    key = cfg.get("itemsPath")
    obj = json_after(text, key) if key else None
    if obj is None:
        obj = first_json(text)
    if obj is None:
        raise NonJson(r.headers.get("content-type") or "no content-type")
    return obj


def parse_tencent(payload) -> list:
    tabs = dig(payload, "data.tabs")
    if not isinstance(tabs, list):
        return []

    out = []
    for tab in tabs:
        articles = dig(tab, "articleList")
        if not isinstance(articles, list):
            continue
        for article in articles:
            url = dig(article, "link_info.url")
            if (not isinstance(url, str) or not url.startswith(TENCENT_ARTICLE_PREFIX)
                    or not ARTICLE_KEY.fullmatch(url[len(TENCENT_ARTICLE_PREFIX):])):
                continue
            desc = dig(article, "desc")
            body = (" ".join(LH.fragment_fromstring(desc, create_parent=True).text_content().split())
                    if isinstance(desc, str) and desc.strip() else "")
            title = dig(article, "title")
            title = " ".join(title.split()) if isinstance(title, str) else ""
            author = dig(article, "media_info.chl_name")
            clock = dig(article, "publish_time")
            ts = ""
            if isinstance(clock, str) and TENCENT_CLOCK.fullmatch(clock):
                try:
                    datetime.fromisoformat(clock)
                except ValueError:
                    pass
                else:
                    ts = clock
            item = row(TENCENT, url, title or body, body, ts, "json")
            item["author"] = author.strip() if isinstance(author, str) else ""
            out.append(item)
    return out


def parse_json(src: dict, client: httpx.Client) -> list:
    cfg = src["config"]
    if cfg.get("bodyForm"):
        r = client.post(cfg["url"], headers=cfg.get("headers") or {},
                        data=cfg["bodyForm"], timeout=25)
    else:
        r = client.get(cfg["url"], headers=cfg.get("headers") or {}, timeout=25)
    r.raise_for_status()
    payload = load_payload(r, cfg)
    if src["id"] == TENCENT:
        return parse_tencent(payload)
    items = payload if isinstance(payload, list) else dig(payload, cfg.get("itemsPath") or "")
    if items is None:
        items = next((v for v in payload.values() if isinstance(v, list)), [])
    return map_items(src, items)


def clean_json_text(body: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()


def json_timestamp(item: dict, src: dict) -> str:
    cfg = src["config"]
    value = dig(item, cfg["publishedAtPath"]) if cfg.get("publishedAtPath") else None
    unit = cfg.get("publishedAtUnit")
    if unit not in ("epoch_s", "epoch_ms"):
        return str(value or "")
    if src["kind"] != "json_list":
        stamp = str(value or "")
        if stamp.isdigit():
            stamp = time.strftime("%Y-%m-%d %H:%M",
                                  time.localtime(int(stamp) / (1000 if unit == "epoch_ms" else 1)))
        return stamp
    if type(value) not in (str, int) or not re.fullmatch(r"-?[0-9]+", str(value)):
        return ""
    try:
        seconds = int(value)
        seconds, millis = divmod(seconds, 1000) if unit == "epoch_ms" else (seconds, 0)
        clock = time.localtime(seconds)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", clock)
        return f"{stamp}.{millis:03d}" if millis else stamp
    except (ValueError, OSError, OverflowError):
        return ""


def mktnews_calendar(entry: dict, title: str, text: str) -> tuple[str, str, bool]:
    data = dig(entry, "data")
    if dig(entry, "type") != 1 or not isinstance(data, dict):
        return title, text, False
    title = title or str(data.get("name") or "")
    values = []
    for field in ("actual", "previous", "consensus", "revised"):
        value = data.get(field)
        if type(value) in (int, float, str) and (value := str(value).strip()):
            values.append(f"{field}={value}")
    return title, " ".join(filter(None, (text or title, *values))), bool(values)


def map_items(src: dict, items: list) -> list:
    cfg = src["config"]
    out = []
    for it in items:
        title = next((str(dig(it, p)) for p in cfg.get("titlePaths", []) if dig(it, p)), "")
        if src["id"] == "cn-cls-telegraph":
            text = ""
            for path in cfg["summaryPaths"]:
                value = dig(it, path)
                if isinstance(value, str):
                    text = clean_json_text(value)
                    if text:
                        break
        else:
            body = next((str(dig(it, p)) for p in cfg.get("summaryPaths", []) if dig(it, p)), "")
            if cfg.get("summaryTemplate"):
                body = expand_template(cfg["summaryTemplate"], it)
            text = clean_json_text(body)
        url = expand_template(cfg.get("urlTemplate", ""), it) or cfg["url"]
        calendar_values = False
        if src["id"] == MKTNEWS:
            title, text, calendar_values = mktnews_calendar(it, title, text)
        item = row(src["id"], url, title, text or title, json_timestamp(it, src), "json")
        if calendar_values:
            item["_calendar_values"] = True
        out.append(item)
    return out


def parse_cdp_json(src: dict) -> list:
    """在 Kaze 的真实标签里 fetch，绕开按域名生效的 WAF 挑战。"""
    from browser_fetch import fetch_json
    cfg = src["config"]
    payload = json.loads(fetch_json(cfg["url"], cfg.get("domain", "xueqiu.com")))
    items = payload if isinstance(payload, list) else dig(payload, cfg.get("itemsPath") or "")
    return map_items(src, items or [])


def parse_opencli(src: dict) -> list:
    import subprocess
    exe = Path.home() / "AppData/Roaming/npm/opencli.cmd"
    p = subprocess.run([str(exe) if exe.exists() else "opencli"] + src["config"]["argv"],
                       capture_output=True, timeout=180)
    if p.returncode != 0:
        raise RuntimeError((p.stderr.decode("utf-8", "replace") or f"exit {p.returncode}")[:200])
    data = json.loads(p.stdout.decode("utf-8"))["data"]
    out = []
    for it in data:
        title = it.get("title") or it.get("text") or it.get("name") or ""
        body = it.get("summary") or it.get("text") or it.get("tags") or title
        ts = next((str(it[k]) for k in ("time", "created", "created_at", "pubTime",
                                        "showTime", "publishTime", "date", "published_at")
                   if it.get(k)), "")
        if ts:
            try:
                if re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T]|$)", ts):
                    datetime.fromisoformat(ts)
                else:
                    ts = datetime.strptime(ts, "%a %b %d %H:%M:%S %z %Y").astimezone().strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                ts = ""
        url = (expand_template(src["config"].get("urlTemplate", ""), it)
               or it.get("url") or it.get("link") or src["config"].get("home", ""))
        out.append(row(src["id"], url, title, body, ts, "opencli"))
    return out



HEALTH = ROOT / "data" / "health.json"


def load_health() -> dict:
    try:
        return json.loads(HEALTH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def mark(h: dict, sid: str, ok: bool, now: float) -> None:
    """ok=True 清零；连续 5 轮空/失败判死，死后每 6 小时放一次探针。"""
    st = h.get(sid, {})
    st["last"] = now
    if ok:
        st.update(state="ok", empty=0)
    else:
        st["empty"] = st.get("empty", 0) + 1
        st["state"] = "dead" if st["empty"] >= 5 else ("probe" if st.get("state") == "probe" else "ok")
    h[sid] = st


def news_path(outdir: Path, sid: str, rows: list, *, unique: bool = False) -> Path:
    month = rows[0]["created_at"][:7]
    sub = outdir / (month if re.fullmatch(r"\d{4}-\d{2}", month) else "unknown")
    sub.mkdir(parents=True, exist_ok=True)
    suffix = f"-{uuid4().hex}" if unique else ""
    return sub / f"part-{time.strftime('%Y%m%d-%H%M%S')}-{sid}{suffix}.parquet"


def publish_news_rows(path: Path, rows: list, *, finalize=None) -> Path:
    staged = path.with_suffix(".tmp")
    try:
        schema = SCHEMA.append(pa.field("body_complete", pa.bool_())) if any("body_complete" in r for r in rows) else SCHEMA
        pq.write_table(pa.Table.from_pylist(rows, schema=schema), staged, compression="snappy")
        if finalize is None:
            staged.replace(path)
        else:
            finalize(staged)
    finally:
        staged.unlink(missing_ok=True)
    return path


def checkpoint_news(db, sid: str, rows: list, proven=()) -> None:
    db.executemany("INSERT OR IGNORE INTO seen VALUES (?, ?, ?)",
                   [(code, 1, sid) for code in proven] + [(r["code"], 1, sid) for r in rows])
    if sid == MKTNEWS and rows:
        db.execute("CREATE TABLE IF NOT EXISTS mktnews_links(url TEXT PRIMARY KEY)")
        db.executemany("INSERT OR IGNORE INTO mktnews_links VALUES (?)",
                       [(url,) for url in {r["url"] for r in rows} if url])


def pending_path(db, sid: str) -> str | None:
    found = db.execute("SELECT path FROM pending_news_parts WHERE source = ?", (sid,)).fetchone()
    return found[0] if found else None


def recover_pending_part(db, outdir: Path, sid: str) -> None:
    """Recover one reservation while holding the SQLite write lock."""
    relative = pending_path(db, sid)
    if relative is None:
        return
    name = rf"(?:[0-9]{{4}}-[0-9]{{2}}|unknown)/part-[0-9]{{8}}-[0-9]{{6}}-{re.escape(sid)}-[0-9a-f]{{32}}\.parquet"
    if not re.fullmatch(name, relative):
        raise ValueError(f"invalid pending news path for {sid}: {relative}")
    try:
        part = pq.ParquetFile(outdir / relative)
    except FileNotFoundError:
        return  # Only a publisher with new rows may replace an unfinished reservation.
    with part:
        rows = part.read(columns=["board", "code", "url"]).to_pylist()
    if not rows or any(r.get("board") != sid or "url" not in r
                       or not isinstance(r.get("code"), str)
                       or not re.fullmatch(r"nv1:[0-9a-f]{64}", r["code"]) for r in rows):
        raise ValueError(f"invalid pending news part for {sid}: {relative}")
    checkpoint_news(db, sid, rows)
    db.execute("DELETE FROM pending_news_parts WHERE source = ?", (sid,))


def recover_versioned_news(db, outdir: Path, sid: str) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS pending_news_parts(source TEXT PRIMARY KEY, path TEXT NOT NULL)")
    if pending_path(db, sid) is not None:
        with db:
            db.execute("BEGIN IMMEDIATE")
            recover_pending_part(db, outdir, sid)


def publish_versioned_news(db, outdir: Path, sid: str, rows: list, proven: list) -> Path | None:
    # Persist the exact target before staging; the unique path fences an older writer.
    with db:
        db.execute("BEGIN IMMEDIATE")
        recover_pending_part(db, outdir, sid)
        rows[:] = [r for r in rows if not seen_code(db, r["code"])]
        if not rows:
            checkpoint_news(db, sid, rows, proven)
            return None
        path = news_path(outdir, sid, rows, unique=True)
        relative = path.relative_to(outdir).as_posix()
        db.execute("INSERT OR REPLACE INTO pending_news_parts VALUES (?, ?)", (sid, relative))

    def finalize(staged):
        with db:
            db.execute("BEGIN IMMEDIATE")
            if pending_path(db, sid) != relative:
                raise RuntimeError(f"news publication superseded for {sid}")
            staged.replace(path)
            checkpoint_news(db, sid, rows, proven)
            db.execute("DELETE FROM pending_news_parts WHERE source = ?", (sid,))

    return publish_news_rows(path, rows, finalize=finalize)


OBSERVATION_COLUMNS = ("board", "source", "url", "title", "text", "created_at")


def observation(item: dict) -> tuple:
    return tuple(item[key] for key in OBSERVATION_COLUMNS)


def version_code(item: dict) -> str:
    payload = json.dumps(observation(item), ensure_ascii=False, separators=(",", ":"))
    return "nv1:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def seen_code(db, code: str) -> bool:
    return db.execute("SELECT 1 FROM seen WHERE code = ? LIMIT 1", (code,)).fetchone() is not None


def frozen_version_code(signature: tuple) -> str:
    # These two adapters previously checkpointed exact observations with 12 hex digits.
    sid, kind, url, title, text, stamp = signature
    if sid == MKTNEWS:
        fields = (sid, url, title, text, stamp)
    else:
        fields = (sid, kind, url, title, text, (stamp or None) if kind == "html" else stamp)
    return code_of(json.dumps(fields, ensure_ascii=False))


def seen_frozen_version(db, item: dict) -> bool:
    code = frozen_version_code(observation(item))
    return db.execute(
        "SELECT 1 FROM seen WHERE code = ? AND floor = 1 AND board = ?",
        (code, item["board"]),
    ).fetchone() is not None


def legacy_news(outdir: Path, sid: str, codes: set, microsoft_urls: set) -> dict:
    # Project only evidence columns and let Parquet skip groups without these old keys.
    history = {}
    columns = ["code", *OBSERVATION_COLUMNS]
    filters = [[("board", "=", sid), ("code", "in", list(codes))]]
    if microsoft_urls:
        filters.append([("board", "=", sid), ("source", "=", "rss"), ("url", "in", list(microsoft_urls))])
    part_name = re.compile(rf"part-.*-{re.escape(sid)}(?:-[0-9a-f]{{32}})?\.parquet")
    for path in outdir.glob(f"*/part-*-{sid}*.parquet"):
        if not part_name.fullmatch(path.name):
            continue
        try:
            table = pq.read_table(path, columns=columns, filters=filters, partitioning=None)
            for item in table.to_pylist():
                signature = observation(item)
                if not all(isinstance(v, str) for v in signature):
                    continue
                _, kind, url, *_ = signature
                url_only = item["code"] in codes and item["code"] == code_of(url)
                frozen_rss = (kind == "rss" and url in microsoft_urls
                              and item["code"] == frozen_version_code(signature))
                if url_only or frozen_rss:
                    history.setdefault(signature[:3], set()).add((signature[3:], url_only))
        except (OSError, ValueError):
            continue
    return history


def has_legacy_url(db, sid: str, code: str) -> bool:
    return db.execute(
        "SELECT 1 FROM seen WHERE code = ? AND floor = 1 AND board IN (?, 'bbs')",
        (code, sid),
    ).fetchone() is not None


def dedup_mktnews(rows: list, db) -> list:
    counts = Counter(item["url"] for item in rows)
    representatives = {}
    for item in rows:
        if item["text"] and not item.get("_calendar_values"):
            representatives.setdefault(item["url"], item)
    protected, new_links = {}, {}
    for url, item in representatives.items():
        published = url and (
            db.execute("SELECT 1 FROM mktnews_links WHERE url = ?", (url,)).fetchone()
            or has_legacy_url(db, MKTNEWS, code_of(url))
        )
        group = protected if published or counts[url] > 1 else new_links
        group[url] = item
    # A confirmed link cannot lose a revision to a first-seen neighbor.
    kept = {r["url"] for r in dedup_rows([*protected.values(), *new_links.values()])}
    return [r for r in rows if not r["text"] or r.get("_calendar_values")
            or r["url"] in protected or r["url"] in kept]


def new_observations(rows: list, db, outdir: Path, sid: str) -> tuple[list, list]:
    unique = {}
    for item in rows:
        legacy_code = item["code"]
        code = item["code"] = version_code(item)
        if code not in unique:
            unique[code] = item, legacy_code
        elif item.get("_microsoft_detail"):
            unique[code][0]["_microsoft_detail"] = True

    candidates = [item for item, _ in unique.values()]
    if sid == MKTNEWS and candidates:
        db.execute("CREATE TABLE IF NOT EXISTS mktnews_links(url TEXT PRIMARY KEY)")
        candidates = dedup_mktnews(candidates, db)
    pending, old_codes, microsoft_urls = [], set(), set()
    for item in candidates:
        code = item["code"]
        if seen_code(db, code):
            continue
        if (item.get("_calendar_values") or item.get("_microsoft_detail")) and seen_frozen_version(db, item):
            continue
        old_code = unique[code][1]
        has_legacy = item["url"] and has_legacy_url(db, sid, old_code)
        if has_legacy:
            old_codes.add(old_code)
            if item.get("_microsoft_detail"):
                microsoft_urls.add(item["url"])
        pending.append((item, bool(has_legacy)))
    history = legacy_news(outdir, sid, old_codes, microsoft_urls) if old_codes else {}
    admitted, proven = [], []
    for item, has_legacy in pending:
        if has_legacy:
            signature = observation(item)
            prior = history.get(signature[:3], ())
            if any(old == signature[3:] for old, _ in prior):
                proven.append(item["code"])
                continue
            if item.get("_microsoft_detail"):
                title, text, stamp = signature[3:]
                # The Microsoft detail gate requires an existing RSS observation to prove a correction.
                if not prior or any(
                    url_only and (title, text) == (old_title, old_text)
                    and (not stamp or not old_stamp or (len(old_stamp) == 16 and old_stamp == stamp[:16]))
                    for (old_title, old_text, old_stamp), url_only in prior
                ):
                    continue
        admitted.append(item)
    return admitted, proven


def add_microsoft_details(rows: list, db, client: httpx.Client) -> None:
    urls = dict.fromkeys(item["url"] for item in rows if item.get("_microsoft_detail"))
    for url in urls:
        if detail := microsoft_detail(client, url):
            detail["code"] = version_code(detail)
            if not seen_code(db, detail["code"]) and not seen_frozen_version(db, detail):
                rows.append(detail)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", help="只跑一个 source id")
    ap.add_argument("--limit", type=int, default=0, help="最多跑几个源，0=全部")
    ap.add_argument("--reset", help="清掉该 board 的 seen 后重抓")
    ap.add_argument("--x-limit", type=int, default=0,
                    help="每轮只跑 N 个 X 源，轮换；0=全部")
    a = ap.parse_args()
    if a.source == SEC_10K and not a.reset:
        try:
            sec_user_agent()
        except SourceUnavailable as e:
            print(f"unavailable {SEC_10K}: {e}", flush=True)
            raise SystemExit(2) from None

    sources = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))["sources"]
    extra_ids = {s["id"] for s in EXTRA}
    sources = [s for s in sources if s["id"] not in extra_ids] + EXTRA
    if a.x_limit:
        xs = [s for s in sources if s["id"].startswith("x-")]
        rest = [s for s in sources if not s["id"].startswith("x-")]
        off = 0
        try:
            off = json.loads((ROOT / "data" / "x_offset.json").read_text()).get("n", 0) % max(len(xs), 1)
        except FileNotFoundError:
            pass
        pick = xs[off:off + a.x_limit] or xs[:a.x_limit]
        (ROOT / "data" / "x_offset.json").write_text(json.dumps({"n": off + a.x_limit}))
        sources = rest + pick
        print(f"X 轮换：本轮 {len(pick)} 个，offset {off}", flush=True)
    db = open_state(ROOT / "data" / "state.db")
    if a.reset:
        n = db.execute("DELETE FROM seen WHERE board = ?", (a.reset,)).rowcount
        # 加 board 列之前的新闻行都挂在 'bbs' 下，按 12 位 hex 的 code 识别
        n += db.execute("DELETE FROM seen WHERE board = 'bbs' AND length(code) = 12 "
                        "AND code NOT GLOB '*[^0-9a-f]*'").rowcount
        if a.reset == MKTNEWS:
            db.execute("DROP TABLE IF EXISTS mktnews_links")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_news_parts'").fetchone():
            db.execute("DELETE FROM pending_news_parts WHERE source = ?", (a.reset,))
        db.commit()
        print(f"已清 {a.reset} 的 seen: {n} 条")
        return
    client = httpx.Client(headers={"User-Agent": UA}, follow_redirects=True)
    outdir = ROOT / "data" / "parquet" / "board=news"

    done = skipped = 0
    selected_feed_failed = False
    h = load_health()
    now = time.time()
    for src in sources:
        if a.source and src["id"] != a.source:
            continue
        sid = src["id"]
        metadata_feed = sid in METADATA_FEEDS
        index_feed = src["kind"] == "rss" and src["config"].get("indexOnly") is True
        strict_feed = metadata_feed or index_feed
        wire_feed = sid in WIRE_FEEDS
        versioned = src["kind"] in VERSIONED_KINDS and not (metadata_feed or wire_feed)
        publish_first = metadata_feed or wire_feed or versioned
        if versioned:
            recover_versioned_news(db, outdir, sid)
        rejected = 0
        st = h.get(src["id"], {})
        if st.get("state") == "dead" and not a.source:
            if now - st.get("last", 0) < 6 * 3600:
                print(f"dead {src['id']} (空 {st.get('empty')} 轮，跳过)", flush=True)
                skipped += 1
                continue
            st["state"] = "probe"
            print(f"probe {src['id']} (死了，放探针)", flush=True)
        if src["kind"] in SKIP:
            print(f"skip {src['id']} ({src['kind']})", flush=True)
            skipped += 1
            continue
        try:
            if metadata_feed:
                rows, rejected = parse_metadata_rss(src, client)
            elif index_feed:
                rows, rejected = parse_rss_index(src, client)
            else:
                rows = (parse_rss(src, client) if src["kind"] == "rss"
                        else parse_opencli(src) if src["kind"] == "opencli"
                        else parse_cdp_json(src) if src["kind"] == "cdp_json"
                        else parse_cdp_html(src) if src["kind"] == "cdp_html"
                        else parse_json(src, client) if src["kind"] == "json_list"
                        else parse_web(src, client) if "itemSelector" in src["config"]
                        else parse_json(src, client))
        except SourceUnavailable as e:
            print(f"unavailable {src['id']}: {e}", flush=True)
            skipped += 1
            continue
        except NonJson as e:
            print(f"skip {src['id']} (非 JSON: {e})", flush=True)
            mark(h, src["id"], False, now)
            skipped += 1
            continue
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if "429" in msg or "rate-limit" in msg.lower():
                print(f"slow {src['id']} (限流，稍后重试)", flush=True)
            else:
                print(f"fail {src['id']}: {type(e).__name__}: {msg[:120]}", flush=True)
            mark(h, src["id"], False, now)
            selected_feed_failed = bool(a.source and strict_feed)
            continue
        if rejected and not rows:
            print(f"fail {src['id']}: kept=0 rejected={rejected}", flush=True)
            mark(h, src["id"], False, now)
            selected_feed_failed = bool(a.source)
            continue
        listed = len(rows)
        proven = []
        if versioned:
            rows, proven = new_observations(rows, db, outdir, sid)
            if sid == MICROSOFT:
                add_microsoft_details(rows, db, client)
        else:
            rows = [r for r in rows if not seen_code(db, r["code"])]
            if wire_feed:
                by_code = {}
                for item in rows:
                    by_code.setdefault(item["code"], item)
                rows = list(by_code.values())
            elif not metadata_feed:
                rows = dedup_rows(rows)
        if versioned and rows:
            p = publish_versioned_news(db, outdir, sid, rows, proven)
        else:
            if rows and publish_first:
                p = publish_news_rows(news_path(outdir, sid, rows, unique=True), rows)
            if rows or proven:
                with db:
                    checkpoint_news(db, sid, rows, proven)
        if not strict_feed:
            mark(h, sid, bool(listed) if wire_feed or versioned else bool(rows), now)
        if rows and not publish_first:
            p = news_path(outdir, src["id"], rows)
            pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), p, compression="snappy")
        if rejected:
            print(f"partial {src['id']}: kept={len(rows)} valid={listed} rejected={rejected}", flush=True)
            selected_feed_failed = bool(a.source)
        elif rows:
            print(f"ok   {src['id']:26s} {len(rows):4d} 行 -> {p.parent.name} [{st.get('state', 'ok')}]", flush=True)
        elif strict_feed and listed:
            print(f"unchanged {src['id']} (all entries already seen)", flush=True)
        else:
            print(f"empty {src['id']} [{st.get('state', 'ok')}]", flush=True)
        if strict_feed:
            mark(h, src["id"], True, now)  # A valid empty feed or replay is not an outage.
        done += 1
        if a.limit and done >= a.limit:
            break
    (ROOT / "data" / "health.json").parent.mkdir(parents=True, exist_ok=True)
    (ROOT / "data" / "health.json").write_text(json.dumps(h, ensure_ascii=False), encoding="utf-8")
    print(f"完成 {done} 个源，跳过 {skipped}")
    if selected_feed_failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

"""新闻源采集：读 sources.json，支持 rss 与 json_list 两类，落同一套 parquet。

x_search（需 X 授权）和 web_list（每站结构不同）暂不支持，会跳过并说明。
"""
import argparse
import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

import feedparser
import httpx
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
EXTRA += [{"id": n, "name": f"AI · {n}", "kind": "rss",
           "config": {"feedUrl": u}} for n, u in [
    ("openai-news", "https://openai.com/news/rss.xml"),
    ("deepmind-blog", "https://deepmind.google/blog/rss.xml"),
    ("hf-blog", "https://huggingface.co/blog/feed.xml"),
    ("qbitai", "https://www.qbitai.com/feed"),
]]
EXTRA += [{"id": n, "name": f"热榜 · {n}", "kind": "opencli",
           "config": {"argv": argv}} for n, argv in [
    ("toutiao", ["toutiao", "hot", "-f", "json"]),
    ("weibo", ["weibo", "hot", "-f", "json"]),
]]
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


def parse_rss(src: dict, client: httpx.Client) -> list:
    _, feed = fetch_rss(src, client)
    out = []
    for e in feed.entries:
        url = e.get("link") or ""
        if not url:
            continue
        title = (e.get("title") or "").strip()
        body = e.get("summary") or e.get("content", [{}])[0].get("value") or ""
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()
        parsed = e.get("published_parsed") or e.get("updated_parsed")
        stamp = time.strftime("%Y-%m-%d %H:%M", parsed) if parsed else ""
        out.append(row(src["id"], url, title, text, stamp, "rss"))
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
                body = re.sub(r"\{raw:(\w+)\}", lambda m: str(it.get(m.group(1), "")), cfg["summaryTemplate"])
            text = clean_json_text(body)
        url = re.sub(r"\{raw:(\w+)\}", lambda m: str(it.get(m.group(1), "")),
                     cfg.get("urlTemplate", "")) or cfg["url"]
        ts = str(dig(it, cfg["publishedAtPath"]) or "") if cfg.get("publishedAtPath") else ""
        unit = cfg.get("publishedAtUnit")
        if ts.isdigit() and unit in ("epoch_s", "epoch_ms"):
            ts = time.strftime("%Y-%m-%d %H:%M",
                               time.localtime(int(ts) / (1000 if unit == "epoch_ms" else 1)))
        out.append(row(src["id"], url, title, text or title, ts, "json"))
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
        if ts and not ts[:4].isdigit():
            from datetime import datetime
            try:
                ts = datetime.strptime(ts, "%a %b %d %H:%M:%S %z %Y").astimezone().strftime("%Y-%m-%d %H:%M")
            except ValueError:
                pass
        if re.fullmatch(r"\d{2}:\d{2}", ts):
            ts = f"{time.strftime('%Y-%m-%d')} {ts}"
        url = (re.sub(r"\{raw:(\w+)\}", lambda m: str(it.get(m.group(1), "")),
                     src["config"].get("urlTemplate", ""))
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


def news_path(outdir: Path, sid: str, rows: list) -> Path:
    month = rows[0]["created_at"][:7]
    sub = outdir / (month if re.fullmatch(r"\d{4}-\d{2}", month) else "unknown")
    sub.mkdir(parents=True, exist_ok=True)
    return sub / f"part-{time.strftime('%Y%m%d-%H%M%S')}-{sid}.parquet"


def publish_news_rows(path: Path, rows: list) -> Path:
    path = path.with_stem(f"{path.stem}-{uuid4().hex}")
    staged = path.with_suffix(".tmp")
    try:
        pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), staged, compression="snappy")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
    return path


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
        db.commit()
        print(f"已清 {a.reset} 的 seen: {n} 条")
        return
    seen = {c for (c,) in db.execute("SELECT code FROM seen")}
    client = httpx.Client(headers={"User-Agent": UA}, follow_redirects=True)
    outdir = ROOT / "data" / "parquet" / "board=news"

    done = skipped = 0
    selected_feed_failed = False
    h = load_health()
    now = time.time()
    for src in sources:
        if a.source and src["id"] != a.source:
            continue
        metadata_feed = src["id"] in METADATA_FEEDS
        wire_feed = src["id"] in WIRE_FEEDS
        publish_first = metadata_feed or wire_feed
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
            selected_feed_failed = bool(a.source and metadata_feed)
            continue
        if rejected and not rows:
            print(f"fail {src['id']}: kept=0 rejected={rejected}", flush=True)
            mark(h, src["id"], False, now)
            selected_feed_failed = bool(a.source)
            continue
        listed = len(rows)
        rows = [r for r in rows if r["code"] not in seen]
        if wire_feed:
            # Text-only dedup discards distinct URLs and clock-only revisions.
            by_code = {}
            for item in rows:
                by_code.setdefault(item["code"], item)
            rows = list(by_code.values())
        elif not metadata_feed:
            rows = dedup_rows(rows)
        if rows and publish_first:
            p = publish_news_rows(news_path(outdir, src["id"], rows), rows)
        if rows or not metadata_feed:
            seen.update(r["code"] for r in rows)
            db.executemany("INSERT OR IGNORE INTO seen VALUES (?, ?, ?)",
                           [(r["code"], 1, src["id"]) for r in rows])
            db.commit()
        if not metadata_feed:
            mark(h, src["id"], bool(listed) if wire_feed else bool(rows), now)
        if rows and not publish_first:
            p = news_path(outdir, src["id"], rows)
            pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), p, compression="snappy")
        if rejected:
            print(f"partial {src['id']}: kept={len(rows)} valid={listed} rejected={rejected}", flush=True)
            selected_feed_failed = bool(a.source)
        elif rows:
            print(f"ok   {src['id']:26s} {len(rows):4d} 行 -> {p.parent.name} [{st.get('state', 'ok')}]", flush=True)
        elif metadata_feed and listed:
            print(f"unchanged {src['id']} (all entries already seen)", flush=True)
        else:
            print(f"empty {src['id']} [{st.get('state', 'ok')}]", flush=True)
        if metadata_feed:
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
"""HTTP/RSS/HTML/JSON/CDP/OpenCLI fetchers and source-specific parsers."""

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import feedparser
import httpx
import pyarrow.parquet as pq
from lxml import html as LH

from newsroom.news_constants import (
    CapabilityGap,
    FASTBULL,
    FASTBULL_ARTICLE,
    HKEX_REGULATORY,
    INCOMPLETE_ARTICLE,
    METADATA_FEEDS,
    MICROSOFT,
    MICROSOFT_ARTICLE,
    MICROSOFT_FEED,
    MKTNEWS,
    NonJson,
    ROOT,
    SCRIPT_ASSIGNMENT,
    SEC_10K,
    SEC_ACCESSION,
    SEC_INDEX,
    SEC_UPDATED,
    SourceUnavailable,
    TENCENT,
    TENCENT_ARTICLE,
    UA,
    UTC_EPOCH,
    WALL_CLOCK,
)
from newsroom.news_storage import (
    RssFeedCache,
    code_of,
    seen_code,
    seen_frozen_version,
    version_code,
)
from newsroom.temporal import TIME_FIELDS, publication
from nmd_runtime.opencli_run import run as run_opencli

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

"""Parse one first-party dispatch from the China News finance RSS feed."""

import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from html.parser import HTMLParser
import xml.etree.ElementTree as ET

ARTICLE_LIST = "https://www.chinanews.com.cn/rss/finance.xml"
_DETAIL = re.compile(
    r"https://www\.chinanews\.com\.cn/cj/[0-9]{4}/[0-9]{2}-[0-9]{2}/[0-9]+\.shtml"
)
_BYLINE = re.compile(r"^(?:中新网|中新社)[^\n]{0,40}?电\s*[（(][^()（）\n]{1,45}[）)]")


def valid_detail(url):
    return isinstance(url, str) and _DETAIL.fullmatch(url) is not None


def select_listing(list_bytes):
    feed = list_bytes.decode("utf-8-sig")
    if "<!DOCTYPE" in feed:
        raise ValueError("RSS DTD not supported")
    try:
        root = ET.fromstring(feed)
    except ET.ParseError as exc:
        raise ValueError("invalid China News RSS") from exc
    candidates = []
    for item in root.findall("channel/item") if root.tag == "rss" else ():
        url = item.findtext("link")
        title = (item.findtext("title") or "").strip()
        if (
            valid_detail(url)
            and title
            and _BYLINE.match((item.findtext("description") or "").strip())
        ):
            published = parsedate_to_datetime(item.findtext("pubDate") or "")
            if published.tzinfo is None:
                raise ValueError("RSS item has no time zone")
            candidates.append((published, url, title))
    if not candidates:
        raise ValueError("no bylined finance dispatch")
    latest = max(row[0] for row in candidates)
    [(url, title)] = [
        (url, title) for stamp, url, title in candidates if stamp == latest
    ]
    return url, title, latest.isoformat()


def select_article(list_bytes):
    url, title, _ = select_listing(list_bytes)
    return url, title


class DispatchPage(HTMLParser):
    void = set(
        "area base br col embed hr img input link meta param source track wbr".split()
    )

    def __init__(self):
        super().__init__()
        self.stack = []
        self.fields = {}
        self.paragraphs = []
        self.seen_body = False

    def handle_starttag(self, tag, attrs):
        if tag in self.void:
            return
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        parent = self.stack[-1][1] if self.stack else None
        if tag == "div" and "left_zw" in classes:
            if self.seen_body:
                raise ValueError("ambiguous article body")
            self.seen_body = True
            role = "body"
        elif tag == "h1" and "content_left_title" in classes:
            role = "title"
        elif attrs.get("id") in ("source_baidu", "pubtime_baidu"):
            role = attrs["id"]
        elif tag == "p" and parent == "body":
            role = "paragraph"
            self.paragraphs.append([])
        else:
            role = None if tag in ("style", "script") or parent == "body" else parent
        if role in ("title", "source_baidu", "pubtime_baidu") and role != parent:
            if role in self.fields:
                raise ValueError("duplicate article metadata")
            self.fields[role] = []
        self.stack.append((tag, role))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        role = self.stack[-1][1] if self.stack else None
        if role == "paragraph":
            self.paragraphs[-1].append(data)
        elif role in self.fields:
            self.fields[role].append(data)

    def field(self, key):
        return "".join(self.fields.get(key, [])).strip()


def parse_article(detail_bytes, url, expected_title):
    _, close, tail = detail_bytes.rpartition(b"</html>")
    if (
        not valid_detail(url)
        or not close
        or not re.fullmatch(rb"\s*(?:<!--(?:[^-]|-(?!-))*-->\s*)*", tail)
    ):
        raise ValueError("invalid URL or incomplete article document")
    doc = DispatchPage()
    doc.feed(detail_bytes.decode("utf-8-sig"))
    doc.close()
    title = doc.field("title")
    publisher = doc.field("source_baidu").removeprefix("来源：").strip()
    if not title or title != expected_title or publisher != "中国新闻网":
        raise ValueError("article identity mismatch")
    paragraphs = [s for p in doc.paragraphs if (s := "".join(p).strip())]
    if (
        not paragraphs
        or not _BYLINE.match(paragraphs[0])
        or not paragraphs[-1].endswith(("(完)", "（完）"))
    ):
        raise ValueError("missing bylined dispatch or terminal marker")
    if any(
        x in detail_bytes.decode("utf-8-sig")
        for x in ("登录后阅读", "登录后查看", "订阅后阅读", "仅供预览")
    ):
        raise ValueError("article access restricted")
    published = datetime.strptime(doc.field("pubtime_baidu"), "%Y-%m-%d %H:%M:%S")
    return dict(
        source_id="cn-chinanews-finance",
        publisher=publisher,
        title=title,
        text="\n\n".join(paragraphs),
        published_at=published.replace(tzinfo=timezone(timedelta(hours=8))).isoformat(),
        url=url,
    )

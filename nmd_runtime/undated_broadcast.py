"""Undated discovery from the publishers' own programme and edition listings."""

import re
from datetime import date
from html.parser import HTMLParser

from .history_press import _digest, _page

CCTV = "https://tv.cctv.com/lm/xwlb/"
READHUB = "https://readhub.cn/daily"
HOSTS = frozenset({"tv.cctv.com", "readhub.cn"})
MODES = {
    "cctv-early": "仅匹配新闻联播栏目首页所列整期节目标题，不含分段、正文或全历史。",
    "readhub-digest": "仅匹配早报首页所链最近三个往期的精选话题标题；日期为刊期，不含全站话题搜索。",
}


class _Episodes(HTMLParser):
    def __init__(self):
        super().__init__()
        self.href = None
        self.parts = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href") or ""
            self.href = (
                href
                if re.fullmatch(
                    r"https?://tv\.cctv\.com/\d{4}/\d{2}/\d{2}/VIDE[A-Za-z0-9]+\.shtml",
                    href,
                )
                else None
            )
            self.parts = []
        elif self.href and tag == "i":
            self.parts.append("<i>")

    def handle_data(self, text):
        if self.href:
            self.parts.append(text)

    def handle_endtag(self, tag):
        if self.href and tag == "i":
            self.parts.append("</i>")
        if self.href and tag == "a":
            match = re.fullmatch(
                r"\s*<i>完整版</i>\s*(《新闻联播》\s*(\d{8})(?:\s+(?:[01]\d|2[0-3]):[0-5]\d)?)\s*",
                "".join(self.parts),
            )
            if match:
                self.links.append((self.href, *match.groups()))
            self.href = None


def _broadcasts(get):
    page = _Episodes()
    page.feed(_page(get, CCTV))
    page.close()
    rows = {}
    for href, title, stamp in page.links:
        day = date.fromisoformat(f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}")
        if f"/{day:%Y/%m/%d}/" not in href:
            raise ValueError("broadcast URL and title dates disagree")
        url = href.replace("http:", "https:", 1)
        rows[url] = dict(date=day.isoformat(), url=url, title=title)
    if not rows:
        raise ValueError("no verified full broadcast on programme listing")
    return list(rows.values())


def query(source, term, get):
    scope = MODES[source]
    if source == "cctv-early":
        url = CCTV
        records = _broadcasts(get)
        dates = sorted({row["date"] for row in records}, reverse=True)
    else:
        url = READHUB
        page = _page(get, url)
        if "<title>Readhub 每日早报</title>" not in page:
            raise ValueError("not the daily digest listing")
        dates = sorted(
            set(re.findall(r'<a\b[^>]*?\shref="/daily/(\d{4}-\d{2}-\d{2})"', page)),
            reverse=True,
        )[:3]
        if not dates:
            raise ValueError("no dated digest links on listing")
        records = [
            row
            for stamp in dates
            for row in _digest(date.fromisoformat(stamp), get)["records"]
        ]
    needle = (term or "").strip().casefold()
    return dict(
        rows=[row for row in records if needle in row["title"].casefold()],
        scope=scope + " 核验日期：" + "、".join(dates),
        url=url,
    )

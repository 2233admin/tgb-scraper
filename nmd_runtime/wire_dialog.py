"""Read one item from a current news source; leave other dialogue to its owner."""

import re
import unicodedata

from . import latest_news


_REQUEST = re.compile(
    r"^(?:请)?(?:帮我|给我)?(?:看一下|查一下|看看|查查|看|查|来|换成|切换到|找|搜)(?:一条|一篇)?"
)
_KINDS = {
    "最新财经新闻": "article",
    "最新财经报道": "article",
    "财经新闻": "article",
    "最新新闻": "article",
    "最新快讯": "flash",
    "A股快讯": "flash",
    "最新A股快讯": "flash",
    "A股最新快讯": "flash",
}
_OTHER_PERIOD = re.compile(
    r"历史|以前|之前|过去|曾经|当时|往年|往期|同期|昨天|昨日|前天|去年|前年|"
    r"(?:那|上一?|前一?)(?:个|一)?(?:天|周|星期|月|季度?|年)|季度|[一二三四1-4]季|Q[1-4]|"
    r"(?:19|20)\d{2}(?:年|[-/.]|Q)|\d{1,2}月\d{1,2}[日号]|归档|存档|保存|缓存"
)
_NEWS = re.compile(r"新闻|快讯|财经报道")
_NEWS_END = re.compile(r"(?:新闻|快讯|报道)(?:吗|呢)?$")
_FILTER = re.compile(r"关于|有关|相关|关键词|主题|只要|只看|[:：]")
_TOPIC_HELP = (
    "只能从当前来源取一条财经报道或 A 股快讯，不支持按公司、关键词或主题搜索。"
)


def _short(text, limit):
    line = " ".join(text.split())
    line = "".join(char for char in line if char.isprintable())
    return line if len(line) <= limit else line[: limit - 1] + "…"


def _error(message):
    return {"domain": "news", "status": "error", "message": message}


def handle(text: str, *, offline: bool) -> dict | None:
    """Return None for unrelated/history questions. Only a whole sample request can fetch."""
    query = "".join(unicodedata.normalize("NFKC", text).upper().split()).rstrip("。.!?")
    if not _NEWS.search(query) or _OTHER_PERIOD.search(query):
        return None
    noun = _REQUEST.sub("", query, count=1)
    kind = _KINDS.get(noun.removesuffix("呢").replace("最新的", "最新", 1))
    if kind is None:
        request = noun != query or any(
            word in query for word in ("最新", "今天", "有没有", "有什么")
        )
        if request and (_NEWS_END.search(query) or _FILTER.search(query)):
            return _error(_TOPIC_HELP)
        return None
    if offline:
        return _error("离线模式下未联网，无法读取当前新闻；不会用缓存代替。")
    try:
        row = latest_news.collect("headline" if kind == "article" else kind)
    except Exception as exc:
        reason = _short(str(exc), 160) or type(exc).__name__
        if reason == "no eligible mainland-market flash on current page":
            return _error(
                "华尔街见闻当前页前 20 条中未找到符合条件的免费 A 股快讯；这不代表市场没有快讯。可改问「看一条最新财经新闻」。"
            )
        return _error(f"未能读取当前新闻：{reason}")

    item = {
        key: row[key]
        for key in (
            "kind",
            "source_id",
            "publisher",
            "published_at",
            "fetched_at",
            "url",
            "use_status",
        )
    }
    item["title"] = _short(row["title"], 96)
    lines = [
        f"{item['publisher']}（来源当前页）",
        f"发布时间：{item['published_at']}　抓取时间：{item['fetched_at']}",
    ]
    if row["kind"] == "headline":
        lines.append("财经 RSS 目录标题；未读取正文。")
    if item["title"]:
        lines.append(item["title"])
    if kind == "flash":
        item["brief"] = _short(row["text"], 160)
        lines.append(item["brief"])
    url = item["url"]
    lines.append(f"原文：{url}" if len(url) <= 160 else "原文链接见 item.url。")
    return {"domain": "news", "status": "ok", "message": "\n".join(lines), "item": item}

"""Bounded Chinese lookup over saved source-day records, not general web search."""

import re
import unicodedata
from datetime import date
from . import history_press, history_search
from .history_download import SOURCES

PRESS = tuple(history_press.SOURCES)
RELATED = re.compile(r"那一季度?|那个季度|该季度|这一季度?|同一季度|同期")
# Strip complete grammatical phrases only at the edges, never individual characters inside a name.
PREFIX = re.compile(
    r"^(?:[，,：:\s]+|请问|请|查一下|查查|查询|找一下|搜索|看看|搜|查|找|本地历史|本地|本机|已保存|离线|历史记录|历史数据|历史新闻|历史报道|关键词|关于|以前|过去|有没有|有哪些|有无|有提到|提到|报道过|相关的|有关的|有没有关于)+"
)
SUFFIX = re.compile(
    r"(?:以前为什么上龙虎榜|为什么上龙虎榜|为什么上了龙虎榜|以前上过龙虎榜吗|上榜原因|上龙虎榜|龙虎榜|相关新闻|相关报道|历史报道|历史新闻|有哪些报道|有哪些新闻|报道过吗|的报道|的新闻|的历史记录|的历史数据|[？?。！!\s]|吗|呢)+$"
)


def _error(message):
    return dict(domain="history", status="error", message=message)


def handle(root, text, *, finance, aliases, last_query):
    text = unicodedata.normalize("NFKC", text).strip()
    press = bool(re.search(r"新闻|报道|消息|快讯", text))
    related = press and RELATED.search(text)
    repeat = text.rstrip("？?。") in (
        "以前也报道过吗",
        "以前也有报道吗",
        "以前有报道吗",
    )
    local = bool(re.search(r"龙虎榜|本地|历史|以前.*报道|过去.*新闻", text))
    if not (related or repeat or local) or "下载" in text:
        return None
    sources = PRESS if press else None
    query = RELATED.sub("", text) if related else text
    start = end = None
    groups = []
    if related:
        if not finance or not finance.get("period"):
            return _error(
                "请先查一季财报，再问「同期有哪些相关新闻？」；也可以直接问「查本地历史：关键词」。"
            )
        start, end = finance["period"]["start"], finance["period"]["end"]
        symbols = finance["symbols"]
        groups.append(
            list(
                dict.fromkeys(
                    [
                        *symbols,
                        *(name for name, sym in aliases.items() if sym in symbols),
                    ]
                )
            )
        )
    elif repeat:
        if not last_query or not last_query.get("groups"):
            return _error("想找哪个主题的旧报道？例如「查历史新闻：数据中心」。")
        groups = list(last_query["groups"])
        query = ""
    if "龙虎榜" in text:
        sources = ("eastmoney-longhu",)
    stamps = re.findall(r"(?<!\d)\d{4}-\d\d-\d\d(?!\d)", query)
    if stamps:
        if len(stamps) != 1 or related:
            return _error(
                "请指定一个日期，或沿用上一份财报的期间，不要同时指定两种范围。"
            )
        start = end = date.fromisoformat(stamps[0]).isoformat()
        query = query.replace(stamps[0], "")
    query = query.strip("「」“” ") if query else ""
    for phrase in (
        "本机已保存了哪些历史数据",
        "本地有哪些历史数据",
        "本地有哪些历史记录",
    ):
        if query.rstrip("?？") == phrase:
            query = ""
            break
    query = PREFIX.sub("", query).strip("「」“” ")
    query = SUFFIX.sub("", query).strip("「」“” :：")
    if query:
        groups.extend([[term] for term in query.split()])
    args = dict(sources=sources, start=start, end=end, groups=groups)
    result = history_search.search(root, **args)
    title = "本机已保存的新闻目录" if press else "本机已保存的历史记录"
    if start:
        title += f"（{start} 至 {end}）"
    terms = "；".join("/".join(group) for group in groups)
    if terms:
        title += "｜关键词：" + terms
    lines = [title]
    if result["days"]:
        lines.append(
            f"核验 {result['days']} 份来源日档，匹配 {result['matched']} 条，显示 {len(result['rows'])} 条。只代表这些日档。"
        )
    elif result["errors"]:
        lines.append("本次没有可核验的日档，不能判断是否有匹配。")
    else:
        lines.append(
            "本地未收录所查范围的日档。可问「有哪些历史来源」，再选择来源和日期下载。"
        )
    for row in result["rows"]:
        r = row["record"]
        detail = " ".join(
            str(r[k]) for k in ("name", "security_code", "reason", "title") if r.get(k)
        ) or "；".join(f"{k}: {v}" for k, v in r.items() if k not in ("url", "date"))
        lines.append(
            f"{row['date']}｜{SOURCES[row['source']][0]}｜{detail}\n  {row['url']}"
        )
    if press:
        lines.append(
            "只检索已下载的目录字段，不含报道全文；同期报道不证明财报变动原因。"
        )
    if result["errors"]:
        lines.append("未能核验：" + "；".join(result["errors"][:3]))
    return dict(
        domain="history",
        kind="search",
        status="partial" if result["errors"] else "ok",
        message="\n".join(lines),
        query=args,
        **result,
    )

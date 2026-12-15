"""Bounded publisher reads for undated historical questions; never write day receipts."""

from datetime import date, datetime, timezone
import re
import unicodedata
from urllib.parse import urlsplit

from . import (
    day_dialog,
    history_download,
    undated_market,
    undated_official,
    undated_paper,
    undated_broadcast,
)

FAMILIES = (undated_market, undated_official, undated_paper, undated_broadcast)
BY_SOURCE = {source: family for family in FAMILIES for source in family.MODES}
NAMES = {
    name.casefold(): source
    for source, names in day_dialog.ALIASES.items()
    for name in (source, history_download.SOURCES[source][0], *names)
}
PERIOD = re.compile(
    r"(?:19|20)\d\d(?:[-/.年]|Q[1-4])|\d{1,2}月|季度|同期|那一季|那天|去年|上个月|过去\d|最近\d|昨天|上周|今年|上月|上季",
    re.I,
)
_FIELD = r"(?:上榜日期|日期|时间|上榜原因|原因|出处|来源|链接)"
_LATEST = re.compile(
    r"[?,。;!\s]*(?:请)?(?:给我|告诉我|列出|只看|只要)?(?:最近|最新)一次(?:的)?"
    + rf"(?:{_FIELD}(?:[、,和及与\s]+{_FIELD})*)?$"
)
SAMPLE = {
    "eastmoney-longhu": "亚华电子",
    "cn-gov-policy": "养老",
    "history_fomc_2018": "加息",
    "history_etf_orders": "BlackSwan",
    "cn-chinanews-index": "北京冬奥会开幕式",
    "cnstock-paper": "北京冬奥会开幕式",
    "readhub-digest": "AI",
}


def _reply(status, message, **values):
    return dict(
        domain="history", kind="online", status=status, message=message, **values
    )


def catalog():
    return [
        dict(
            id=source,
            name=entry[0],
            enabled=source in BY_SOURCE,
            scope=BY_SOURCE[source].MODES[source]
            if source in BY_SOURCE
            else "未核实可用的无日期入口",
            prompt=(
                f"查源站 {day_dialog.ALIASES[source][0]}"
                + (f"：{SAMPLE[source]}" if source in SAMPLE else "")
            ),
        )
        for source, entry in history_download.SOURCES.items()
    ]


def lookup(source, term, *, latest_day=False):
    family = BY_SOURCE.get(source)
    if not family:
        return _reply("error", "这个来源尚无已验证的无日期查询方式。", source=source)
    requests = 0

    def get(url):
        nonlocal requests
        requests += 1
        if requests > 10:
            raise ValueError("单次查询超过 10 个请求上限")
        return history_download._get(url, family.HOSTS)

    try:
        data = family.query(source, term, get)
        rows = data["rows"]
        if (
            not isinstance(rows, list)
            or not data["scope"]
            or urlsplit(data["url"]).scheme != "https"
        ):
            raise ValueError("缺少可核验的来源或范围")
        for row in rows:
            if (
                date.fromisoformat(row["date"]).isoformat() != row["date"]
                or not urlsplit(row["url"]).hostname
                or urlsplit(row["url"]).scheme != "https"
            ):
                raise ValueError("缺少可核验的日期或记录链接")
    except (ValueError, OSError, KeyError, TypeError, IndexError, OverflowError) as exc:
        return _reply(
            "error",
            f"{history_download.SOURCES[source][0]}：未能完成这次源端查询（{exc}）。不能判断有无匹配。",
            source=source,
            term=term,
        )
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    scope = data["scope"]
    if latest_day and rows:
        day = max(r["date"] for r in rows)
        rows = [r for r in rows if r["date"] == day]
        scope += f" 仅展示本页最近上榜日 {day} 的明细。"
    shown = rows[:20]
    lines = [
        f"{history_download.SOURCES[source][0]}｜源端查询 {stamp}｜本次匹配 {len(rows)} 条，显示 {len(shown)} 条。",
        scope,
    ]
    if not rows:
        lines.append("仅在上述范围内未找到匹配。")
    for r in shown:
        fields = "；".join(
            f"{k}: {v}"
            for k, v in r.items()
            if k not in ("date", "url", "source_id") and v is not None
        )
        lines.append(f"{r['date']}｜{fields}\n  {r['url']}")
    lines.append("查询来源：" + data["url"])
    return _reply(
        "ok",
        "\n".join(lines),
        source=source,
        term=term,
        rows=shown,
        matched=len(rows),
        scope=scope,
        url=data["url"],
        fetched_at=stamp,
        requests=requests,
    )


def handle(text, *, offline):
    text = unicodedata.normalize("NFKC", text).strip().rstrip("。？?").strip()
    if text in (
        "哪些来源不用日期",
        "哪些来源不用填日期",
        "有哪些无日期来源",
        "哪些历史来源能直接查",
        "无日期来源",
    ):
        items = catalog()
        return _reply(
            "ok",
            "\n".join(f"{r['name']}：{r['scope']}\n  {r['prompt']}" for r in items),
            sources=items,
        )
    explicit = text.startswith(("查源站", "查来源"))
    if not explicit and (
        any(w in text for w in ("本地", "本机", "已保存", "已下载", "离线", "下载"))
        or offline
        or PERIOD.search(text)
    ):
        return None
    if explicit and offline:
        return _reply(
            "error", "离线模式不会访问源站。可查本地历史，或在允许联网的会话中重试。"
        )
    body = re.sub(r"^(?:查源站|查来源|查一下|查询|查|看一下|看)\s*", "", text, count=1)
    label, _, term = body.partition(":")
    source = NAMES.get(label.strip().casefold())
    term = term.strip()
    latest_day = False
    if source is None and not explicit:
        qualifier = _LATEST.search(body)
        stock = re.fullmatch(
            r"([A-Za-z0-9\u3400-\u9fff*]{1,16}?)(?:以前|历史上)?(?:为什么|为何)上(?:过|了)?龙虎榜",
            body[: qualifier.start()].rstrip() if qualifier else body,
        )
        if stock:
            source = "eastmoney-longhu"
            term = stock[1]
            latest_day = qualifier is not None
    if source is None:
        return (
            _reply(
                "error",
                "请指定一个来源，例如「查源站 行业研报：芯片」。输入「哪些来源不用日期」查看范围。",
            )
            if explicit
            else None
        )
    if (
        PERIOD.search(term)
        or len(term) > 80
        or any(not ch.isprintable() for ch in term)
    ):
        return _reply(
            "error",
            "此入口按来源的默认范围查询，不接受另指定的期间或过长关键词；要查某天，请使用按日查询。",
        )
    return (
        lookup(source, term, latest_day=latest_day)
        if latest_day
        else lookup(source, term)
    )

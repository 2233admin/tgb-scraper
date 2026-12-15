"""Exact, single-day history requests; no fuzzy date or source selection."""

from datetime import date
from pathlib import Path
import re

from . import history_download as history

ALIASES = {
    "eastmoney-industry": ("行业研报",),
    "eastmoney-strategy": ("策略研报",),
    "eastmoney-longhu": ("龙虎榜",),
    "yahoo-gld": ("GLD", "GLD日线", "黄金ETF日线"),
    "cn-gov-policy": ("政策文件", "中国政府网", "国务院政策"),
    "history_fomc_2018": ("FOMC", "美联储决议"),
    "history_etf_orders": ("ETF批准令", "ETF上市规则批准令"),
    "cn-chinanews-index": ("中新网", "中新网滚动"),
    "cnstock-paper": ("上海证券报", "上证报"),
    "cctv-early": ("新闻联播",),
    "readhub-digest": ("Readhub", "Readhub早报"),
}
DAY = (
    r"(?:[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{4}\s*年\s*[0-9]{1,2}\s*月\s*[0-9]{1,2}\s*日)"
)
ERRORS = (ValueError, OSError, RuntimeError, KeyError, TypeError, IndexError)


def _target(body, items):
    for pattern in (
        rf"(?P<day>{DAY})\s*的?\s*(?P<name>.+)",
        rf"(?P<name>.+?)\s*的?\s*(?P<day>{DAY})",
    ):
        match = re.fullmatch(pattern, body.strip())
        if not match:
            continue
        name = match["name"].strip().casefold()
        for item in items:
            names = (item["id"], item["name"], *ALIASES.get(item["id"], ()))
            if name in (n.casefold() for n in names):
                return item, date(
                    *map(int, re.findall("[0-9]+", match["day"]))
                ).isoformat()
    raise ValueError(
        "请指定一个历史来源和一个过去的日期，例如：下载 2024-01-05 的龙虎榜。"
    )


def _reply(status, message, kind="download", **metadata):
    return dict(domain="history", kind=kind, status=status, message=message, **metadata)


def _show(doc, path, cached):
    count = doc["count"]
    if (
        type(count) is not int
        or count < 1
        or not isinstance(doc["records"], list)
        or not all(
            isinstance(row, dict) and row.get("date") == doc["date"]
            for row in doc["records"]
        )
        or count != len(doc["records"])
        or type(doc["complete"]) is not bool
    ):
        raise ValueError("回执记录数或范围无效")
    scope = "范围内完整" if doc["complete"] else "部分记录"
    action = "已读取本地回执" if cached else "已下载并读回核验"
    message = (
        f"{action}：{doc['date']} {doc['source']}，{count} 条。\n来源：{doc['url']}\n"
        f"范围：{doc['scope']}（{scope}）\n抓取时间：{doc['fetched_at']}\n路径：{path}"
    )
    preview = doc["records"][:3]
    message += f"\n记录预览（前 {len(preview)} 条）：\n" + "\n".join(
        "；".join(f"{key}: {value}" for key, value in row.items()) for row in preview
    )
    return _reply(
        "ok",
        message,
        path=path,
        cached=cached,
        preview=preview,
        **{
            k: doc[k]
            for k in (
                "date",
                "source",
                "count",
                "url",
                "scope",
                "complete",
                "fetched_at",
                "sha256",
            )
        },
    )


def handle(root, text, *, offline, confirm) -> dict | None:
    text = text.strip().rstrip("。！？?!").strip()
    if text in (
        "有哪些历史来源",
        "历史来源有哪些",
        "历史来源列表",
        "列出历史来源",
        "查看历史来源",
    ):
        items = history.catalog()
        listing = "\n".join(f"{i['name']}（{i['id']}）" for i in items)
        listing += "\n不确定日期？输入「哪些来源不用日期」查看每个来源的范围和问法。"
        return _reply("ok", listing, "sources", sources=items)
    command = re.fullmatch(r"(?:请\s*)?(?:下载(.*)|把(.+?)下载(?:下来)?)", text)
    if not command:
        return None
    try:
        item, day = _target(
            command[1] if command[1] is not None else command[2], history.catalog()
        )
        if date.fromisoformat(day) >= date.today():
            raise ValueError("请选择过去的日期。")
    except ValueError as exc:
        return _reply("error", str(exc), reason="invalid_request")
    root = Path(root)
    source = item["id"]
    meta = dict(source=source, date=day)
    try:
        path = history._location(root, source, day)
        relative = path.relative_to(root.resolve()).as_posix()
        try:
            path.stat()
        except FileNotFoundError:
            pass
        else:
            return _show(history.read_day(root, source, day), relative, True)
    except ERRORS as exc:
        return _reply(
            "error",
            f"本地回执无法核验，未重新下载：{exc}",
            reason="damaged_receipt",
            **meta,
        )
    dates = item.get("available_dates")
    if dates is not None and day not in dates:
        return _reply(
            "error", "该来源仅支持：" + "、".join(dates), available_dates=dates, **meta
        )
    if offline:
        return _reply(
            "error", "离线模式下没有该日的本地回执。", reason="offline_missing", **meta
        )
    prompt = f"确认下载 {item['name']}（{source}）在 {day} 的记录并保存至 {relative}？"
    decision = confirm(prompt) if confirm is not None else None
    if decision is None:
        return _reply("needs_confirmation", prompt, path=relative, **meta)
    if decision is not True:
        return _reply("cancelled", "已取消，未下载。", **meta)
    try:
        saved = history.download(root, source, day)
    except ERRORS as exc:
        return _reply("error", f"下载失败：{exc}", reason="download_failed", **meta)
    try:
        doc = history.read_day(root, source, day)
        if any(doc[k] != saved[k] for k in ("sha256", "count")):
            raise ValueError("摘要或记录数与下载回执不一致")
        return _show(doc, relative, False)
    except ERRORS as exc:
        return _reply(
            "error", f"下载后读回核验失败：{exc}", reason="readback_failed", **meta
        )

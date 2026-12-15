"""Deterministic Chinese SEC cash-flow dialogue; no model credentials required."""

import json
import os
import re
import sys
import unicodedata
from datetime import date
from importlib import import_module
from . import saved_dialog, wire_dialog, day_dialog, undated_dialog
from . import china_news, web3

HELP = (
    "同一窗口可问季度财报、最新新闻和已保存的历史数据。财报支持一至两家公司的单季经营现金流、现金资本开支和自由现金流（美元）。"
    "例如：「微软和谷歌最近一季谁的自由现金流更多？」「IBM 2024年第三季度的资本开支是多少？」。"
    "不写日期查最新可用季度；离线只查缓存。同一会话可追问「去年同期呢？」「为什么？是因为数据中心吗？」。"
    "看新闻：「看一条最新财经新闻」「换成 A 股快讯」。查本地：「那一季有提到数据中心的报道吗？」「查本地历史：关键词」。"
    "查内地新闻归档：「本地财经新闻：商务部」「本地币圈新闻：虚拟货币」。"
    "Web3 本地资料：「Gas 是什么？」「本地 Web3：FISCO」。"
    "查源站：「亚华电子以前为什么上龙虎榜？」「查行业研报：芯片」。输入「哪些来源不用日期」看范围与问法。"
    "下载：「有哪些历史来源」「把 2024 年 1 月 5 日的龙虎榜下载下来」。可输入「切换离线」或「切换联网」。"
    "不支持全年、预测或投资建议。输入「退出」结束。"
)
CONTACT = "联网需要设置 SEC_USER_AGENT（姓名或机构及真实联系邮箱），或使用 --offline 读取缓存。"
WELCOME = "财报 · 新闻 · 历史｜直接输入中文问题\n「微软最近一季自由现金流是多少？」「看一条最新财经新闻」「亚华电子以前为什么上龙虎榜？」\n输入「哪些来源不用日期」看可直接查的来源；「帮助」看示例，「退出」结束。"
ALIASES = {
    "微软": "MSFT",
    "谷歌": "GOOGL",
    "脸书": "META",
    "脸谱": "META",
    "亚马逊": "AMZN",
    "苹果": "AAPL",
    "英伟达": "NVDA",
    "特斯拉": "TSLA",
    "MICROSOFT": "MSFT",
    "GOOGLE": "GOOGL",
    "ALPHABET": "GOOGL",
    "FACEBOOK": "META",
    "AMAZON": "AMZN",
    "APPLE": "AAPL",
    "NVIDIA": "NVDA",
}
WHEN = re.compile(
    r"(去年同期|上年同期|去年同一季度|最新(?:的)?(?:一个季度|一季度|季度|一季)?|最近(?:的)?(?:一个季度|一季度|一季)|((?:19|20)\d\d)\s*年?\s*(?:Q\s*([1-4])|第?([一二三四1-4])季(?:度)?))"
)
METRIC = re.compile(
    r"(?P<fcf>自由现金流(?:量)?|(?:在)?买完设备后还剩(?:下)?(?:更多|多少)?现金|(?<![A-Z])FCF(?![A-Z]))|"
    r"(?P<ocf>经营(?:活动)?现金流(?:量)?(?:净额)?|(?<![A-Z])OCF(?![A-Z]))|"
    r"(?P<capex>资本(?:性)?(?:开支|支出)|(?<![A-Z])CAPEX(?![A-Z]))"
)
LABEL = {"fcf": "自由现金流", "ocf": "经营现金流", "capex": "资本开支"}
WHY = re.compile(r"为什么|为何|原因|数据中心(?:的)?(?:投资|投入|建设|支出)?")
FILL = re.compile(
    r"分别是多少|分别|是多少|有多少|多少|怎么样|如何|哪家|哪个|谁|更高|更多|高|比较|对比|相比|"
    r"查一下|看看|查询|请问|一下|是不是|是否|是因为|因为|有关(?:系)?|导致的|造成的|"
    r"公司|请|查|的|了|呢|吗|和|与|及|跟|那|是|[\s,、?。!()：:]|(?<![A-Z])(?:VS|AND)(?![A-Z])"
)
BARE_QUARTER = re.compile(r"第?[一二三四1-4]季(?:度)?|(?<![A-Z])Q\s*[1-4]")


def _parse(text, previous):
    text = unicodedata.normalize("NFKC", text).strip().upper()
    dates = list(WHEN.finditer(text))
    if len(dates) > 1:
        raise ValueError("请只指定一个日历季度。")
    quarter = None
    relative = False
    if dates:
        m = dates[0]
        text = text[: m.start()] + " " + text[m.end() :]
        if m[2]:
            digit = (m[3] or m[4]).translate(str.maketrans("一二三四", "1234"))
            quarter = int(m[2]), int(digit)
        relative = m[1].startswith(("去年", "上年"))
    if BARE_QUARTER.search(text):
        raise ValueError(
            "请补充年份，并重新输入完整问题，例如「微软 2024年第三季度的自由现金流是多少？」。"
        )
    reasons = bool(WHY.search(text))
    metrics = tuple(dict.fromkeys(m.lastgroup for m in METRIC.finditer(text)))
    if reasons and metrics == ("fcf",):
        text = re.sub(r"(?:依然|仍然|仍)?为[正负]|(?:却)?出现了?[正负]值", " ", text)
    text = FILL.sub(" ", WHY.sub(" ", METRIC.sub(" ", text)))
    names = "|".join(k for k in ALIASES if not k.isascii())
    symbols = []
    for token in re.sub(f"({names})", r" \1 ", text).split():
        symbol = ALIASES.get(token, token)
        if not re.fullmatch(r"[A-Z]{1,5}(?:[.-][A-Z])?", symbol) or symbol in {
            "EPS",
            "PE",
            "TTM",
            "YTD",
            "FY",
            "EBIT",
            "EBITDA",
            "ROI",
            "ROE",
            "CAGR",
            "YOY",
            "Q",
        }:
            raise ValueError("不支持或无法确定这个指标、期间或问法。" + HELP)
        if symbol not in symbols:
            symbols.append(symbol)
    pinned = None
    if relative or (reasons and previous and not dates):
        if not previous or not previous["period"]:
            raise ValueError("请先查询一个明确且成功的季度。")
        period = previous["period"]
        end = date.fromisoformat(period["end"])
        quarter = end.year - int(relative), (end.month - 1) // 3 + 1
        if not relative:
            pinned = period
    if not symbols and previous and (dates or reasons or metrics):
        symbols = previous["symbols"]
    if not 1 <= len(symbols) <= 2:
        raise ValueError("请指定一至两家公司。" + HELP)
    if not metrics:
        metrics = (
            previous["metrics"]
            if previous and symbols == previous["symbols"]
            else ("fcf",)
        )
    return symbols, quarter, reasons, pinned, metrics


def _company(symbol):
    for name, ticker in ALIASES.items():
        if ticker == symbol and not name.isascii():
            return f"{symbol}（{name}）"
    return symbol


def _matches_period(result, pinned):
    return not pinned or (
        result["period"] == pinned
        and all(
            (r["start"], r["end"]) == (pinned["start"], pinned["end"])
            for r in result["rows"]
        )
    )


def _contact_choice(core, cached, symbols, pinned):
    readable = bool(cached["rows"]) and _matches_period(cached, pinned)
    if readable:
        found = "、".join(_company(r["symbol"]) for r in cached["rows"])
        print(f"本机可读：{found}。", end=" ", file=sys.stderr)
        if len(symbols) == 2 and not cached["comparable"]:
            missing = "、".join(map(_company, cached["errors"]))
            print(
                (f"{missing} 没有可核实的同期数据" if missing else "两份记录不能比较")
                + "，不做比较。",
                file=sys.stderr,
            )
        print("输入「离线」可在本次会话中只读已保存的财报。", file=sys.stderr)
    else:
        print(
            f"本机没有可用于这次查询的财报：{'、'.join(map(_company, symbols))}。",
            file=sys.stderr,
        )
    print(
        "要从美国证监会（SEC）下载，请输入英文姓名或机构名及真实联系邮箱；回车取消。",
        file=sys.stderr,
        flush=True,
    )
    choice = input().strip()
    if readable and choice.lower() in {"离线", "offline", "--offline"}:
        return None
    if not choice:
        raise ValueError("已取消，未联网。可以继续提问。")
    if not core.valid_user_agent(choice):
        raise ValueError(
            "未联网。请重新提问，下载时需同时填写英文姓名或机构名及真实联系邮箱。"
        )
    return choice


def _display(result, reasons, metrics):
    rows = result["rows"]
    if result["mode"] == "offline":
        print("来源：离线缓存，未联网核实是否已有更新的申报。")
    compare = result["comparable"] and len(rows) == 2 and not result["errors"]
    if len(result["symbols"]) == 2:
        if compare:
            a, b = rows
            for key in metrics:
                verdict = (
                    "相同"
                    if a[key] == b[key]
                    else "较高：" + _company(max(rows, key=lambda r: r[key])["symbol"])
                )
                print(f"{LABEL[key]}{verdict}。报告期间：{a['start']} 至 {a['end']}。")
        else:
            print("期间不一致或数据不全，不做比较。")
    for name, error in result["errors"].items():
        print(f"{name}：{error}")
    for r in rows:
        amounts = "；".join(f"{LABEL[key]} {r[key]:,} 美元" for key in metrics)
        print(f"{_company(r['symbol'])}（{r['start']} 至 {r['end']}）：{amounts}。")
    if not rows:
        return
    print("计算与出处｜自由现金流 FCF = 经营现金流 OCF − 现金资本开支 CapEx（美元）。")
    if compare and "fcf" in metrics:
        a, b = rows
        print(
            f"差额（{a['symbol']} − {b['symbol']}，USD）："
            f"FCF {a['fcf'] - b['fcf']:+} = OCF {a['ocf'] - b['ocf']:+} − CapEx ({a['capex'] - b['capex']:+})。"
        )
    for r in rows:
        print(
            "{symbol}: OCF {ocf:,}，CapEx {capex:,}，FCF {fcf:,}\n申报文件：{filing_url}".format(
                **r
            )
        )
        if result["mode"] == "offline" and r.get("checked_at"):
            print(f"上次核验时间：{r['checked_at']}")
        for e in r["evidence"]:
            print(
                "  {metric} {tag} {start} 至 {end}: {value} USD [{accession}] {url}".format(
                    **e
                )
            )
        if reasons:
            if "fcf" in metrics:
                sign = "为正" if r["fcf"] > 0 else "为负" if r["fcf"] < 0 else "为零"
                print(f"按申报数计算，{r['symbol']} 的自由现金流{sign}。")
            d = r.get("discussion", {})
            quotes = [q for q in d.get("quotes", []) if q.get("text") and q.get("url")]
            if not quotes or d.get("status") not in {"ok", "verified"}:
                print("原因未知：没有可核实的原文。")
            else:
                print("相关披露原文；不能仅凭此证明数据中心支出导致现金流差异。")
                for q in quotes:
                    print("  「{text}」 — {source} {url}".format(**q))


def run(root, question=None, *, offline=False, json_output=False) -> int:
    """One question or a line-oriented REPL. JSON mode emits one object per reply."""
    previous = None
    last_query = None
    locked_offline = offline
    last_domain = None

    def confirm(prompt):
        print(prompt + " 输入「确认」下载，回车取消。", file=sys.stderr, flush=True)
        try:
            return input().strip().lower() in {"y", "yes", "确认", "是", "下载"}
        except EOFError:
            return False

    agent = os.environ.get("SEC_USER_AGENT", "").strip()
    repl = question is None
    code = 0

    def notice(key, message):
        print(
            json.dumps({key: message}, ensure_ascii=False) if json_output else message
        )

    if repl and not json_output:
        print(WELCOME)
    while True:
        try:
            if repl:
                question = input(
                    "问题> " if sys.stdin.isatty() and not json_output else ""
                )
                if not question.strip():
                    continue
            cmd = question.strip().lower()
            if cmd in {"退出", "exit", "quit", "/quit"}:
                return 0
            if cmd in {"帮助", "help", "/help", "?", "？"}:
                notice("help", HELP)
                code = 0
            elif cmd in {"切换离线", "切换联网"}:
                if locked_offline and cmd == "切换联网":
                    raise ValueError("本次以 --offline 启动，不能联网。")
                offline = cmd == "切换离线"
                notice(
                    "mode",
                    "离线：只读本机。" if offline else "可联网查询，下载前仍会确认。",
                )
                code = 0
            else:
                response = day_dialog.handle(
                    root, question, offline=offline, confirm=confirm if repl else None
                )
                if response is None:
                    response = undated_dialog.handle(question, offline=offline)
                if response is None:
                    response = china_news.dialog(root, question)
                if response is None:
                    response = web3.dialog(root, question)
                if response is None:
                    response = saved_dialog.handle(
                        root,
                        question,
                        finance=previous,
                        aliases=ALIASES,
                        last_query=last_query,
                    )
                if response is None:
                    response = wire_dialog.handle(question, offline=offline)
                if response is not None:
                    print(
                        json.dumps(response, ensure_ascii=False)
                        if json_output
                        else response["message"]
                    )
                    last_domain = response["domain"]
                    last_query = response.get("query")
                    code = int(response["status"] not in {"ok", "cancelled"})
                    if repl:
                        continue
                    return code
                if (
                    last_domain in {"news", "history"}
                    and re.search("原因|为什么|导致|造成", question)
                    and not METRIC.search(question.upper())
                ):
                    raise ValueError(
                        "新闻或目录记录不能证明财报变动原因。可问「微软 2024年第三季度的自由现金流为什么为正？」以核对当季公司披露。"
                    )
                symbols, quarter, reasons, pinned, metrics = _parse(question, previous)
                core = import_module(".finance_research", __package__)
                result = None
                if not offline and not core.valid_user_agent(agent):
                    if not repl:
                        raise ValueError(CONTACT)
                    cached = core.answer(
                        root,
                        list(symbols),
                        quarter,
                        offline=True,
                        user_agent=None,
                        reasons=reasons,
                    )
                    agent = _contact_choice(core, cached, symbols, pinned)
                    if agent is None:
                        offline = True
                        result = cached
                if result is None:
                    result = core.answer(
                        root,
                        list(symbols),
                        quarter,
                        offline=offline,
                        user_agent=None if offline else agent,
                        reasons=reasons,
                    )
                if not _matches_period(result, pinned):
                    raise ValueError("未能取得上次相同起止日期的证据，不作归因。")
                if json_output:
                    print(json.dumps(result, ensure_ascii=False))
                else:
                    _display(result, reasons, metrics)
                code = int(bool(result["errors"]) or not result["rows"])
                if not code:
                    last_domain = "finance"
                    last_query = None
                    previous = dict(
                        period=result["period"],
                        symbols=result["symbols"],
                        metrics=metrics,
                    )
                else:
                    previous = None
        except (EOFError, KeyboardInterrupt):
            return code
        except (ValueError, OSError) as exc:
            notice("error", str(exc))
            code = 2
        if not repl:
            return code

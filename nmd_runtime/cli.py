"""Read archives, fetch current financial news, discover jobs or call a market feed."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from subprocess import TimeoutExpired

from .crawler_jobs import load_jobs
from .news_archive import NAMES, inspect, prepare
from . import latest_news, openalice_feeds, sec_archive


def main(argv=None, *, workspace=None, configure=None, pipeline_cli=None):
    parser = argparse.ArgumentParser(prog="news-and-market-data", description=__doc__)
    parser.add_argument(
        "--workspace",
        type=Path,
        default=workspace,
        help="directory containing crawlers.json, data/ and optional upstream scripts (default: current directory)",
    )
    groups = parser.add_subparsers(dest="domain")
    from . import structured
    structured.arguments(groups)
    theme = groups.add_parser('theme', help='采集题材文章正文并提取有逐句依据的个股逻辑')
    input_kind = theme.add_mutually_exclusive_group(required=True)
    input_kind.add_argument('url', nargs='?', help='公开文章链接，或已保存的 paste: ID')
    input_kind.add_argument('--text', metavar='正文', help='直接粘贴正文，只保存在本地')
    input_kind.add_argument('--stdin', action='store_true', help='从标准输入读取多行正文（UTF-8）')
    input_kind.add_argument('--refresh-issuers', action='store_true', help='刷新指定市场的官方证券名录；默认 CN')
    theme.add_argument('--offline', action='store_true', help='从工作区重放，不联网')
    theme.add_argument('--model', metavar='本机模型', help='用指定的本机 Ollama 模型读全文；配合 --offline 仅读已保存的结果')
    theme.add_argument('--market', choices=('CN','US','JP','KR'), help='证券名录刷新或粘贴正文的市场；官方 URL 自动识别')
    from . import article_evidence
    ev = groups.add_parser('evidence', help='查询已保存的题材正文，返回原句而非个股结论')
    ev.add_argument('source', help='已保存的完整文章 URL 或 paste: ID')
    pick = ev.add_mutually_exclusive_group(required=True)
    pick.add_argument('--field', choices=article_evidence.FIELDS)
    pick.add_argument('--question', help='查找能直接回答问题的原句')
    ev.add_argument('--model', help='本机 Ollama 选句模型')
    ev.add_argument('--encoder', help='可选本机向量模型；指定后启用混合召回')
    ev.add_argument('--offline', action='store_true', help='仅读相同问题与配置的回执')
    from . import web3
    web = groups.add_parser('web3', help='同步或离线查询协议文档、项目发布与行业报道').add_subparsers(dest='action', required=True)
    sync = web.add_parser('sync')
    sync.add_argument('--source', choices=sorted(web3.URLS), action='append')
    local_web = web.add_parser('search', help='只查本地 Web3 快照')
    local_web.add_argument('term', nargs='?', default='')
    local_web.add_argument('--region', choices=('china', 'global'))
    local_web.add_argument('--kind', choices=('reference', 'release', 'industry', 'announcement'))
    local_web.add_argument('--limit', type=int, default=25)
    ask = groups.add_parser(
        "research", help="在同一中文对话中查询季度财报、新闻和历史日档"
    )
    ask.add_argument("question", nargs="?", help="可选：直接输入一个中文问题")
    ask.add_argument(
        "--offline",
        action="store_true",
        help="只读本工作区的财报缓存和历史日档，不联网",
    )
    ask.add_argument(
        "--json", dest="json_output", action="store_true", help="单次提问输出结构化结果"
    )
    from . import api_setup

    setup = groups.add_parser(
        "config",
        help="API setup: enter a key privately or inspect provider requirements offline",
    )
    setup.add_argument(
        "selection",
        nargs=argparse.REMAINDER,
        metavar="[TOPIC | set PROVIDER | test PROVIDER]",
        help="interactive when omitted; never pass a key as an argument",
    )
    from . import local_records

    local_records.arguments(groups)
    if pipeline_cli is not None:
        pipeline_cli.arguments(groups)
    from . import history_download

    history_download.arguments(groups)
    from .source_catalog import MARKETS, TYPES, query

    sources = groups.add_parser(
        "sources",
        help="discover release capabilities and workspace receipts without network access",
    )
    sources.add_argument("--market", choices=MARKETS)
    sources.add_argument("--type", dest="data_type", choices=TYPES)
    sources.add_argument(
        "--include-registered",
        action="store_true",
        help="also list inventory-only registrations (not runnable)",
    )
    jobs = groups.add_parser(
        "jobs", help="list configured hot-crawler jobs without running them"
    )
    jobs.add_argument("--market", choices=("china", "global", "unscoped", "unknown"))
    news = groups.add_parser(
        "news", help="fetch current news or read cached articles"
    ).add_subparsers(dest="action", required=True)
    news.add_parser(
        "latest", help="fetch one current item; no history or storage"
    ).add_argument("kind", choices=("article", "flash"))
    news.add_parser('sync-china', help='采集并保存内地财经与币圈新闻标题')
    search = news.add_parser('search-china', help='离线查询已保存的内地新闻标题')
    search.add_argument('topic', choices=('finance', 'crypto'))
    search.add_argument('keyword', nargs='?', default='')
    search.add_argument('--limit', type=int, default=20)
    news.add_parser(
        "index", help="prepare the local key index without fetching news"
    ).add_argument("source", choices=NAMES)
    read = news.add_parser("read", help="read a verified reference-cache article")
    read.add_argument("source", choices=NAMES)
    read.add_argument("key")
    read.add_argument(
        "--day", help="restrict replay to one publication day, YYYY-MM-DD"
    )
    documents = groups.add_parser(
        "documents", help="inspect a current mainland document"
    ).add_subparsers(dest='action', required=True)
    latest = documents.add_parser(
        "latest", help="fetch one current selection; no archive or history"
    )
    latest.add_argument(
        "kind", choices=("announcement", "industry", "strategy", "policy")
    )
    latest.add_argument(
        "--text",
        action="store_true",
        help="include the verified body in the JSON receipt",
    )
    risk = documents.add_parser('sync-risk',help='下载指定证券及日期范围内的官方风险、处罚及停复牌公告并提取证据')
    risk.add_argument('code',help='六位证券代码')
    risk.add_argument('--since',required=True,help='披露日期起始 YYYY-MM-DD')
    risk.add_argument('--until',required=True,help='披露日期终止 YYYY-MM-DD，含当天，最多八天')
    policy = documents.add_parser('sync-policy',help='下载政府网已知要闻正文并提取会议政策表态')
    policy.add_argument('url',help='中国政府网要闻正文 URL')
    scan = documents.add_parser('scan-risk',help='按日期发现并同步巨潮风险公告，不预先指定股票')
    scan.add_argument('--since',required=True)
    scan.add_argument('--until',required=True)
    scan.add_argument('--limit',type=int,default=20,help='最多同步的证券数，1..30')
    documents.add_parser('scan-policy',help='发现并同步中国政府网首页的国务院常务会议原文')
    filings = groups.add_parser(
        "filings", help="inspect archived company filings"
    ).add_subparsers(required=True)
    filings.add_parser(
        "manifest", help="read the stored SEC filing manifest"
    ).add_argument("accession")
    market = groups.add_parser(
        "market", help="screen a stock snapshot or invoke a market adapter"
    ).add_subparsers(dest="action", required=True)
    market.add_parser("feed", help="pass Stdio JSON v1 to OpenAlice").add_argument(
        "feed", choices=sorted(openalice_feeds.BLOBS)
    )
    refresh = market.add_parser(
        "refresh-us",
        help="replace the local snapshot with the current Nasdaq screener download",
    )
    refresh.add_argument(
        "--yahoo-file",
        type=Path,
        help="instead import an authorized, saved Yahoo Most Actives JSON response",
    )
    screen = market.add_parser(
        "screen-us", help="apply numeric comparisons to the saved snapshot, offline"
    )
    screen.add_argument("expression")
    screen.add_argument(
        "--limit", type=int, default=25, help="maximum matches to display (default: 25)"
    )
    from .us_screen import VENUES

    watch = market.add_parser(
        "refresh", help="fetch current quotes for 1–8 symbols in one market"
    )
    watch.add_argument("venue", choices=VENUES)
    watch.add_argument(
        "symbols", nargs="+", help="CNBC symbols or Coinbase USD spot product IDs"
    )
    local = market.add_parser(
        "screen", help="filter the last watchlist for one market, offline"
    )
    local.add_argument("venue", choices=VENUES)
    local.add_argument("expression")
    local.add_argument("--limit", type=int, default=25)
    args, extra = parser.parse_known_args(argv)
    if extra:
        parser.error(
            "unexpected configuration arguments; enter keys at the hidden prompt"
            if args.domain == "config"
            else "unrecognized arguments: " + " ".join(extra)
        )
    root = (args.workspace or Path.cwd()).resolve()
    ops = root / "data/ops"
    try:
        if args.domain is None:
            if sys.stdin.isatty():
                from .finance_dialog import run

                return run(root)
            parser.print_help()
            print(
                "下载历史：news-and-market-data history；查最新：news-and-market-data news latest article"
                "；中文财报问答：news-and-market-data research"
            )
            return 0
        if args.domain == "research":
            from .finance_dialog import run

            return run(
                root, args.question, offline=args.offline, json_output=args.json_output
            )
        if args.domain == 'structured':
            result = (structured.sync(root, args.source) if args.action == 'sync' else
                      structured.get(root, args.source, args.symbol, args.date, args.field))
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.domain == 'evidence':
            result = article_evidence.query(root, args.source, field=args.field, question=args.question,
                                            model=args.model, encoder=args.encoder, offline=args.offline)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.domain == 'theme':
            from .theme import PASTE_LIMIT, paste, run
            if args.refresh_issuers:
                if args.offline or args.model:
                    parser.error('--refresh-issuers cannot be used with --offline or --model')
                from .theme_identity import refresh
                print(json.dumps(refresh(root,market=args.market or 'CN'), ensure_ascii=False))
                return 0
            if args.url is not None:
                result = run(root, args.url, offline=args.offline, model=args.model, market=args.market)
            else:
                if args.stdin and sys.stdin.isatty():
                    print('粘贴正文后另起一行：Windows 按 Ctrl+Z 再回车；其他系统按 Ctrl+D。', file=sys.stderr)
                text = sys.stdin.buffer.read(PASTE_LIMIT + 1).decode('utf-8-sig') if args.stdin else args.text
                result = paste(root, text, offline=args.offline, model=args.model, market=args.market or 'CN')
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.domain == 'web3':
            result = web3.sync(root, args.source) if args.action == 'sync' else web3.search(root, args.term, region=args.region, kind=args.kind, limit=args.limit)
            print(json.dumps(result, ensure_ascii=False))
            return int(not result.get('ok', True))
        if args.domain == "history":
            result = history_download.run(root, args)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.domain == "config":
            print((configure or api_setup.configure)(root, args.selection))
            return 0
        if args.domain == "pipeline":
            output = pipeline_cli.run(root, args)
            print(json.dumps(output, ensure_ascii=False))
            return int(isinstance(output, dict) and bool(output.get("blocked")))
        if args.domain == "data":
            result = local_records.run(root, args)
        elif args.domain == "sources":
            result = query(
                root,
                args.market,
                args.data_type,
                include_registered=args.include_registered,
            )
        elif args.domain == "jobs":
            config = root / "crawlers.json"
            if not config.is_file():
                raise FileNotFoundError(config)
            result = [
                vars(job)
                for job in load_jobs(config)
                if not args.market or job.market == args.market
            ]
        elif args.domain == "news":
            from . import china_news

            if args.action == 'sync-china':
                result = china_news.sync(root)
                print(json.dumps(result, ensure_ascii=False))
                return int(not result['ok'])
            if args.action == 'search-china':
                result = china_news.lookup(root, args.topic, args.keyword, args.limit)
            elif args.action == "latest":
                result = latest_news.collect(args.kind)
            elif args.action == "index":
                result = prepare(args.source, ops=ops)
            else:
                result = inspect(args.source, args.key, ops=ops, day=args.day)
        elif args.domain == "documents":
            from . import official_events
            if args.action=='sync-risk':
                result=official_events.filings(root,args.code,args.since,args.until)
                print(json.dumps(result,ensure_ascii=False))
                return int(bool(result['errors']))
            if args.action in ('scan-risk','scan-policy'):
                result=(official_events.scan_risk(root,args.since,args.until,limit=args.limit) if args.action=='scan-risk' else official_events.scan_policy(root))
                print(json.dumps(result,ensure_ascii=False))
                return int(result['status']=='partial')
            if args.action=='sync-policy':
                result=official_events.policy(root,args.url)
            else:
                from .current_docs import collect
                result=collect(args.kind, include_text=args.text)
        elif args.domain == "filings":
            result = sec_archive.manifest(args.accession, ops / "sec-filings")
        elif args.action == "feed":
            return openalice_feeds.run(
                args.feed, root=root / ".tools/openalice-01919e97"
            )
        elif args.action == "refresh":
            from .venue_quotes import refresh

            result = refresh(root, args.venue, args.symbols)
        else:
            from . import us_screen

            result = (
                us_screen.refresh(root, yahoo_file=args.yahoo_file)
                if args.action == "refresh-us"
                else us_screen.screen(
                    root,
                    args.expression,
                    args.limit,
                    venue=getattr(args, "venue", None),
                )
            )
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, sqlite3.Error, TimeoutExpired) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())

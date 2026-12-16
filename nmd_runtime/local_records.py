"""Command surface for preparing and querying offline, source-attributed records."""
from pathlib import Path
from . import record_corpus, record_market, record_press, record_store

READERS = {dataset: module for module in (record_corpus,record_market,record_press) for dataset in module.DATASETS}

QUERIES = set(READERS) | {'official-events','theme-articles'}


def arguments(groups):
    commands = groups.add_parser('data', help='query actual records in local snapshots').add_subparsers(dest='action', required=True)
    commands.add_parser('list',help='show supported datasets and prepared selections')
    build = commands.add_parser('index',help='prepare or replace one local selection; no downloads')
    get = commands.add_parser('query',help='read already indexed records; no date required')
    build.add_argument('dataset',choices=sorted(READERS))
    get.add_argument('dataset',choices=sorted(QUERIES))
    summary = commands.add_parser("summary", help="count matching hot rows and show stored day coverage")
    summary.add_argument("dataset", choices=["hot"])
    for parser in (build,get,summary):
        parser.add_argument('--selector',help='exact source partition, document identity or release')
    build.add_argument('--source-root',type=Path,help='explicit archive checkout; defaults to the workspace')
    for name, description in [('key','exact record key'),('label','exact series, source or category'),('words','literal phrase in indexed identity and text fields'),('since','inclusive YYYY-MM-DD'),('until','inclusive YYYY-MM-DD')]:
        for parser in (get, summary):
            parser.add_argument('--'+name,help=description)
    get.add_argument('--limit',type=int,default=10,help='1..100')
    get.add_argument('--offset',type=int,default=0,help='next_offset from the previous page')


def run(root,args):
    if args.action=='list':
        return {dataset:record_store.list_scopes(root,dataset) for dataset in sorted(QUERIES)}
    if args.action=='index':
        source = (args.source_root or root).resolve(strict=True)
        if not source.is_dir():
            raise ValueError('expected a local archive root directory')
        reader = READERS[args.dataset]
        records = reader.rows(args.dataset,source,args.selector)
        try:
            return record_store.replace(root,args.dataset,args.selector,source,records)
        finally:
            records.close()
    filters = {name: getattr(args, name) for name in ("selector", "key", "label", "words", "since", "until")}
    if args.action == "summary":
        return record_store.query(root, args.dataset, summary=True, **filters)
    return record_store.query(root, args.dataset, limit=args.limit, offset=args.offset, **filters)

"""Data-only commands. Import Arrow and the model client only for pipeline operations."""
import asyncio
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import time


def arguments(groups):
    actions = groups.add_parser('pipeline', help='入库、清洗、复核和历史查询').add_subparsers(dest='action', required=True)
    today = actions.add_parser('today', help='北京时间今天已发布的记录，不使用抓取时间代替')
    today.add_argument('--source')
    today.add_argument('--limit', type=int, default=100)
    sync = actions.add_parser('sync')
    sync.add_argument('--source', required=True)
    sync.add_argument('--allow-external', action='store_true', help='授权将此来源的正文或标题发往已配置的清洗接口')
    sync.add_argument('--writer', type=Path)
    sync.add_argument('--limit', type=int, default=100)
    sync.add_argument('--watch', type=int, metavar='SECONDS')
    sync.add_argument('--rpm', type=int, default=60)
    sync.add_argument('--concurrency', type=int, default=4)
    sync.add_argument('--batch-size', type=int, default=8)
    saved = actions.add_parser('import-replay')
    saved.add_argument('inputs', type=Path)
    saved.add_argument('replies', type=Path)
    saved.add_argument('--input-sha256')
    saved.add_argument('--observed-at')
    for name in ('rows', 'audit'):
        cmd = actions.add_parser(name)
        cmd.add_argument('--batch')
        cmd.add_argument('--source')
        if name == 'rows':
            cmd.add_argument('--status', choices=['review', 'pending', 'empty', 'labeled'])
            cmd.add_argument('--limit', type=int, default=50)
        else:
            cmd.add_argument('--gold', type=Path)
            cmd.add_argument('--min-coverage', type=float, default=0.)
            cmd.add_argument('--min-accuracy', type=float)
    detail = actions.add_parser('trace')
    detail.add_argument('batch')
    detail.add_argument('ordinal', type=int)
    nearby = actions.add_parser('related')
    nearby.add_argument('observation')
    nearby.add_argument('--limit', type=int, default=20)
    actions.add_parser('review').add_argument('decisions', type=Path)
    facts = actions.add_parser('facts')
    facts.add_argument('--valid-at', required=True)
    facts.add_argument('--as-of', required=True)
    for name in ('compact', 'window', 'attempts'):
        window = actions.add_parser(name)
        window.add_argument('job')
        window.add_argument('start', type=datetime.fromisoformat)
        window.add_argument('end', type=datetime.fromisoformat)
        if name == 'window':
            window.add_argument('--item')
            window.add_argument('--scope')


def run(root, args):
    from . import pipeline, knowledge, related, clean_quality, series_archive
    from hot.series import read_attempts

    action = args.action
    if action == 'sync':
        if args.watch is not None and args.watch < 1:
            raise ValueError('poll interval must be positive')
        while True:
            report = asyncio.run(pipeline.sync(root, args.source, external=args.allow_external,
                limit=args.limit, writer=args.writer, rpm=args.rpm, concurrency=args.concurrency,
                batch_size=args.batch_size))
            if not args.watch or report['blocked']:
                return report
            print(json.dumps(report), flush=True)
            time.sleep(args.watch)
    if action == 'import-replay':
        return asyncio.run(pipeline.ingest_saved(root, args.inputs.read_bytes(), args.replies.read_bytes(),
                         expected_digest=args.input_sha256, observed_at=args.observed_at))
    if action in ('compact', 'window', 'attempts'):
        window = (root / 'data/series', args.job, args.start, args.end)
        if action == 'attempts':
            return read_attempts(*window)
        if action == 'compact':
            result = series_archive.compact(*window)
            return dict(rows=result['rows'], manifest=str(result['manifest']), batches=len(result['inputs']))
        table = series_archive.read_compact(*window, item=args.item, scope=args.scope)
        return [r | {'observed_at': r['observed_at'].isoformat()} for r in table.to_pylist()]
    connection = pipeline.connect(root) if action == 'review' else pipeline.reader(root)
    with closing(connection) as db:
        if action == 'today':
            return pipeline.published_today(db, source=args.source, limit=args.limit)
        if action == 'rows':
            if not 1 <= args.limit <= 10000:
                raise ValueError('limit must be 1..10000')
            return list(pipeline.records(db, batch=args.batch, status=args.status, source=args.source, limit=args.limit))
        if action == 'audit':
            gold = json.loads(args.gold.read_text(encoding='utf-8')) if args.gold else None
            report = clean_quality.audit(pipeline.records(db, batch=args.batch, source=args.source), gold)
            clean_quality.enforce(report, args.min_coverage, args.min_accuracy)
            return report
        if action == 'trace':
            row = db.execute('''SELECT json_replace(r.result,'$.batch_id',ir.batch_id,'$.ordinal',ir.ordinal),
                t.body,b.outcome,b.receipt_hash FROM ingest_receipt ir
                JOIN pipeline_row r ON r.observation=ir.observation
                JOIN pipeline_batch b ON ir.batch_id=b.batch JOIN text_store t ON t.digest=r.digest
                WHERE ir.batch_id=? AND ir.ordinal=?''',
                (args.batch, args.ordinal)).fetchone()
            if row is None:
                raise ValueError('unknown receipt ordinal')
            return json.loads(row[0]) | dict(body=row[1], outcome=row[2], receipt_hash=row[3])
        if action == 'related':
            return related.candidates(db, args.observation, args.limit)
        if action == 'review':
            decisions = json.loads(args.decisions.read_text(encoding='utf-8'))
            if not isinstance(decisions, list) or not all(isinstance(d, dict) for d in decisions):
                raise ValueError('expected a JSON array of review decisions')
            with db:
                db.execute('BEGIN IMMEDIATE')
                for decision in decisions:
                    now = time.time_ns() // 1000
                    clock = {'evidence': 'linked_at', 'decision': 'known_at'}.get(decision.get('type'))
                    if clock:
                        if clock in decision:
                            raise ValueError(f'{clock} is assigned by the review clock')
                        decision[clock] = now
                    if decision['type'] == 'evidence':
                        pipeline.check_locator(db, decision)
                    knowledge.adjudicate(db, decision, now)
            return dict(reviewed=len(decisions))
        return knowledge.query(db, pipeline._micros(args.valid_at), pipeline._micros(args.as_of))

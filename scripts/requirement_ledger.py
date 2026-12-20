"""只读需求台账。按北京时间的本地回执日期复盘，不触发任务。"""
import argparse
import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from nmd_runtime.acquisition_cache import FIELDS
from newsroom.gen_sources import load
from newsroom.source_maintenance import inventory

ROOT = Path(__file__).resolve().parent.parent
CN = timezone(timedelta(hours=8))


def reader(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA query_only=ON')
    db.execute('BEGIN')
    return closing(db)


def _document_evidence(receipt):
    e = receipt.get('evidence') or {}
    url = receipt.get('candidate_url') or ''
    if not (type(e.get('page')) is int and e['page'] > 0 and (e.get('quote') or '').strip()
            and re.fullmatch(r'https://static\.cninfo\.com\.cn/finalpage/\d{4}-\d\d-\d\d/\d+\.(?i:pdf)', url)):
        return False
    return any(s.get('method') == 'GET' and s.get('url') == url and s.get('status') == 200
               and re.fullmatch(r'[0-9a-f]{64}', s.get('sha256') or '')
               and s.get('path') == s['sha256'] + '.pdf' for s in receipt['steps'])


def followup(row, cutoff):
    seed = json.loads(row['seed'])
    claim = row['claimed_at'] if row['claimed_at'] and row['claimed_at'] < cutoff else None
    finish = row['finished_at'] if row['finished_at'] and row['finished_at'] < cutoff else None
    receipt = json.loads(row['receipt']) if finish and row['receipt'] else None
    result = receipt.get('outcome') if receipt else None
    steps = (receipt or {}).get('steps', [])
    if not finish:
        execution = 'claimed' if claim else 'queued'
    elif result == 'not_attempted' or (result == 'deferred' and not steps):
        execution = 'not_attempted'
    elif any(isinstance(s.get('status'), int) for s in steps):
        execution = 'response_recorded'
    else:
        execution = 'attempt_recorded' if steps else 'unknown'
    if result == 'issuer_original_matched' and not _document_evidence(receipt):
        result = 'insufficient_evidence'
    return dict(id=':'.join((row['source'], row['code'], row['version'], row['rule'])),
                type='data_acquisition', source='news:' + row['source'], run_id=row['run_id'],
                rule=row['rule'], title=seed.get('title'), url=seed.get('url'), part=row['part'],
                question=(receipt or {}).get('question') or ('查找所引发行人公告' if row['rule'].startswith('jin10-cninfo/') else '核对公开来源'),
                created_at=row['created_at'], claimed_at=claim, finished_at=finish,
                execution=execution, result=result, receipt=receipt)


def hot_rows(jobs, maintenance, batches, day):
    by_source = defaultdict(list)
    for batch in batches:
        if batch['stage'] == 'opencli_records':
            by_source[batch['source']].append(batch)
    rows = []
    for job in sorted(jobs, key=lambda j: j['id']):
        source = 'hot:' + job['id']
        scopes = set(job.get('keywords') or [''])
        hits = [b for b in by_source[source] if b['scope'] in scopes]
        view = maintenance.get(source)
        if not hits:
            status, kind = 'no_window_evidence', 'observation'
        elif view in (None, 'unknown'):
            status, kind = 'receipt_visibility_gap', 'capability_change_candidate'
        else:
            status, kind = 'receipt_observed', 'observation'
        rows.append(dict(id=f'{source}:{day}:opencli_records', source=source, type=kind, status=status,
                         current_maintenance=view, batches=hits,
                         missing_scopes=sorted(scopes.difference(b['scope'] for b in hits))))
    return rows


def report(day):
    start = datetime.combine(day, time(), CN).astimezone(timezone.utc)
    lo, hi = (t.isoformat(timespec='microseconds') for t in (start, start + timedelta(days=1)))
    with reader(ROOT / 'data/state.db') as db:
        polls = [dict(r) for r in db.execute('''SELECT run_id,recorded_at,classifier,outcome,parsed,checked,hits,queued,part,reason
            FROM jin10_poll_receipts WHERE recorded_at>=? AND recorded_at<? ORDER BY recorded_at,run_id''', (lo, hi))]
        tasks = [followup(r, hi) for r in db.execute('''SELECT source,code,version,rule,run_id,part,seed,
            created_at,claimed_at,finished_at,receipt FROM flash_followups WHERE source='jin10-flash'
            AND created_at<? AND (created_at>=? OR (claimed_at>=? AND claimed_at<?)
            OR (finished_at>=? AND finished_at<?)) ORDER BY created_at,code,version,rule''',
            (hi, lo, lo, hi, lo, hi))]
    polls_by_id = {p['run_id']: p for p in polls}
    for p in polls:
        p['requirements'] = []
    for t in tasks:
        p = polls_by_id.get(t['run_id'])
        t['trigger'] = 'poll_receipt' if p else ('poll_without_window_receipt' if t['run_id'].startswith('poll-') else 'directed_run')
        if p:
            p['requirements'].append(t['id'])
    with reader(ROOT / 'data/acquisition-cache.sqlite3') as db:
        batches = [dict(r) for r in db.execute(f'''SELECT {FIELDS} FROM batches WHERE source GLOB 'hot:*'
            AND stage='opencli_records' AND captured_at>=? AND captured_at<? ORDER BY captured_at,id''', (lo, hi))]
    maintenance = {r['id']: r['outcome'] for r in inventory() if r['namespace'] == 'hot'}
    hot = hot_rows(load('crawlers.json')['jobs'], maintenance, batches, day)
    matched_ids = {b['id'] for h in hot for b in h['batches']}
    return dict(day=str(day), timezone='+08:00', start_inclusive=lo, end_exclusive=hi,
                basis='北京时间当日的轮询、补采状态变化和缓存回执；热榜按当前配置及维护视图核对，不代表历史调度。',
                polls=polls, followups=tasks, hot=hot,
                unmatched_hot_batches=[b for b in batches if b['id'] not in matched_ids])


def display(data):
    def clock(s):
        return datetime.fromisoformat(s).astimezone(CN).strftime('%H:%M:%S')
    print(f"{data['day']} 北京时间 | 金十轮询 {len(data['polls'])} 轮 | {data['basis']}")
    for p in data['polls']:
        print(f"  {clock(p['recorded_at'])} {p['outcome']} 解析={p['parsed']} 检查新增={p['checked']} 命中={p['hits']} 入队={p['queued']}")
    for t in data['followups']:
        r = t['receipt'] or {}
        print(f"  {clock(t['created_at'])} {t['trigger']} {r.get('issuer') or t['title'] or t['url']} | {t['execution']} / {t['result']} | {r.get('reason') or ''}")
    print(f"热榜 {len(data['hot'])} 个登记任务 | {dict(Counter(h['status'] for h in data['hot']))}")
    for h in data['hot']:
        for b in h['batches']:
            print(f"  {clock(b['captured_at'])} {h['source']} {b['scope']} {b['outcome']} 行数={b['count']} 批次={b['id']}")
    if data['unmatched_hot_batches']:
        print(f"另有 {len(data['unmatched_hot_batches'])} 批无法对应当前任务或关键词。")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--day', type=date.fromisoformat, default=datetime.now(CN).date(), help='北京时间日期 YYYY-MM-DD')
    p.add_argument('--output', type=Path, help='可选。将完整台账导出为新 JSON 文件，不覆盖旧文件。')
    args = p.parse_args(argv)
    try:
        data = report(args.day)
        if args.output:
            with args.output.open('x', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.write('\n')
        display(data)
    except (OSError, ValueError, sqlite3.Error) as exc:
        p.exit(1, f'台账读取或导出失败：{exc}\n')


if __name__ == '__main__':
    main()

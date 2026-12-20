"""只读维护清单：news/hot 的 last 为 Unix 秒；index 的 taken_at 为北京时间观测分钟。

index 的 raw 是最新原始分片，processed 是 feed-pit.json 的平台回执。coverage 为
current（文件、时间及摘要相符）、behind（回执落后）、mismatch（证据冲突）或 unavailable。
"""

import argparse
import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime

import newsroom.gen_sources as gen_sources
import newsroom.list_coverage as news_list_coverage

from newsroom.gen_sources import index, load
from news import EXTRA, SKIP

OUTCOMES = ('updated', 'unchanged', 'empty', 'error')
TIMES = ('last', 'last_success_at', 'retry_at')
COUNTS = ('parsed_rows', 'written_rows')
FIELDS = (*TIMES, *COUNTS, 'reason')
FEEDS = {'douyin': '抖音热度指数', 'xiaohongshu': '小红书推荐流'}


def read_health():
    try:
        health = load('data/health.json')
        if not isinstance(health, dict):
            raise ValueError
        for receipt in health.values():
            if not isinstance(receipt, dict):
                raise ValueError
            if 'outcome' in receipt and (receipt['outcome'] not in OUTCOMES or not receipt.keys() >= set(FIELDS)):
                raise ValueError
            for key in TIMES + COUNTS:
                value = receipt.get(key)
                if value is None:
                    continue
                if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                    raise ValueError
                if key in COUNTS and type(value) is not int:
                    raise ValueError
            if receipt.get('reason') is not None and not isinstance(receipt['reason'], str):
                raise ValueError
        return health
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, OverflowError) as exc:
        raise ValueError('health.json 无法读取或回执格式损坏') from exc


def safe_text(value, fallback):
    # Never echo arbitrary exception details, commands or request parameters.
    if isinstance(value, str) and re.fullmatch(r'[\w ·（）()—–-]{1,120}', value) and '--' not in value and not re.search(r'(?i)\b(?:bearer|basic)\s', value):
        return value
    return fallback


def hot_receipts(jobs):
    from contextlib import closing
    from nmd_runtime.acquisition_cache import _reader

    path = gen_sources.ROOT / 'data/acquisition-cache.sqlite3'
    latest = {}
    if not path.exists():
        return latest
    with closing(_reader(path)) as db:
        for row in db.execute('''SELECT source,id,scope,captured_at,outcome,count,error FROM batches
                WHERE source GLOB 'hot:*' AND stage='opencli_records' ORDER BY captured_at DESC,rowid DESC'''):
            source = row['source']
            if source not in latest and source[4:] in jobs and row['scope'] in (jobs[source[4:]].get('keywords') or ['']):
                latest[source] = dict(row)
    return latest


def observation_minute(stamp):
    if not isinstance(stamp, str) or len(stamp) != 16:
        raise ValueError('invalid taken_at')
    datetime.strptime(stamp, '%Y-%m-%d %H:%M')
    return stamp


def raw_snapshot(root, platform):
    import pyarrow as pa
    import pyarrow.parquet as pq

    folder = root / platform
    try:
        partitions = sorted(folder.iterdir())
    except FileNotFoundError:
        return 'missing', None, None
    except OSError:
        return 'unreadable', None, platform

    latest = None
    path = folder
    try:
        for day in partitions:
            path = day
            if not day.is_dir():
                continue
            for path in sorted(day.iterdir()):
                if path.suffix != '.parquet':
                    continue
                data = path.read_bytes()
                table = pq.ParquetFile(pa.BufferReader(data)).read(columns=['taken_at'])
                stamp, = table['taken_at'].unique().to_pylist()
                stamp = observation_minute(stamp)
                file = path.relative_to(root).as_posix()
                if latest is None or (stamp, file) > (latest['taken_at'], latest['file']):
                    latest = dict(file=file, taken_at=stamp, rows=table.num_rows, sha256=hashlib.sha256(data).hexdigest())
    except (OSError, KeyError, ValueError, pa.ArrowException) as exc:
        # Without this shard's observation minute even an intact older shard cannot prove coverage.
        return 'unreadable', None, path.relative_to(root).as_posix()
    return ('available' if latest else 'missing'), latest, None


def feed_report():
    try:
        report = load('data/index/social-asset/feed-pit.json')
        datetime.fromisoformat(report['generated_at'])
        if not isinstance(report['latest'], dict):
            raise ValueError
        return 'available', report['generated_at'], report['latest']
    except FileNotFoundError:
        return 'missing', None, {}
    except (OSError, ValueError, KeyError, TypeError):
        return 'unreadable', None, {}


def processed_snapshot(platform, latest, report_status):
    if report_status != 'available':
        return report_status, None
    if platform not in latest:
        return 'missing', None
    try:
        entry = latest[platform]
        file, stamp, digest = entry['file'], observation_minute(entry['taken_at']), entry['sha256']
        if not (re.fullmatch(rf'{platform}/\d{{4}}-\d\d-\d\d/[\w.-]+\.parquet', file)
                and re.fullmatch(r'[0-9a-fA-F]{64}', digest)):
            raise ValueError
        return 'available', dict(file=file, taken_at=stamp, sha256=digest.lower())
    except (KeyError, TypeError, ValueError):
        return 'unreadable', None


def feed_inventory(source):
    platforms = [p for p in FEEDS if source in (None, p, f'index:{p}')]
    if not platforms:
        return []
    status, generated_at, latest = feed_report()
    rows = []
    for platform in platforms:
        category, raw, bad_file = raw_snapshot(gen_sources.ROOT / 'data/index', platform)
        receipt_status, processed = processed_snapshot(platform, latest, status)
        coverage = 'unavailable'
        if raw and processed:
            if all(raw[k] == processed[k] for k in ('file', 'taken_at', 'sha256')):
                coverage = 'current'
            elif raw['file'] != processed['file'] and (processed['taken_at'], processed['file']) < (raw['taken_at'], raw['file']):
                coverage = 'behind'
            else:
                coverage = 'mismatch'
        rows.append(dict(namespace='index', id=f'index:{platform}', name=FEEDS[platform],
                         category=category, outcome=category, raw=raw, unreadable_file=bad_file,
                         receipt_status=receipt_status, generated_at=generated_at, processed=processed, coverage=coverage))
    return rows


def inventory(source=None):
    if source and source.startswith('index:'):
        return feed_inventory(source)
    news = index(load('sources.json')['sources']) | index(EXTRA)
    hot = index(load('crawlers.json')['jobs'])
    health = read_health()
    cached = hot_receipts(hot) if not source or not source.startswith('news:') else {}
    rows = []
    for namespace, registry in [('news', news), ('hot', hot)]:
        for id_, entry in sorted(registry.items()):
            if not re.fullmatch(r'[\w.-]+', id_):
                raise ValueError('登记 ID 格式错误')
            qualified = f'{namespace}:{id_}'
            if source is not None and source not in (id_, qualified):
                continue
            receipt = health.get(id_) if namespace == 'news' else None
            outcome = 'unknown' if receipt is None else receipt.get('outcome', 'legacy')
            category = 'no_receipt' if namespace == 'news' and receipt is None else outcome
            deferred = (receipt or {}).get('deferred')
            if deferred:
                category = 'deferred'
            if namespace == 'news' and entry['kind'] in SKIP:
                category = 'skip'
            fields = {key: (receipt or {}).get(key) for key in FIELDS}
            raw_state = (receipt or {}).get('state')
            scheduler_state = raw_state if raw_state in ('ok', 'dead', 'probe') else None
            if fields['reason'] is not None:
                fields['reason'] = safe_text(fields['reason'], '[已隐去]')
            interval = entry.get('interval_minutes')
            rows.append(dict(namespace=namespace, id=qualified,
                             name=safe_text(entry.get('board' if namespace == 'hot' else 'name'), id_),
                             interval_minutes=interval if type(interval) is int else None,
                             scheduler_state=scheduler_state,
                             category=category, outcome=outcome, deferred=deferred, **fields,
                             scope='unknown', checkpoint='unknown'))
            if qualified in news_list_coverage.SOURCES:
                rows[-1]['list_coverage'] = news_list_coverage.view(gen_sources.ROOT / 'data', qualified)
            if qualified == 'news:jin10-flash':
                from jin10.item_reconciliation import RECEIPT
                try:
                    rows[-1]['item_reconciliation'] = load('data/' + RECEIPT)
                except FileNotFoundError:
                    rows[-1]['item_reconciliation'] = None
            if namespace == 'hot' and (batch := cached.get(qualified)):
                rows[-1].update(category=batch['outcome'], outcome=batch['outcome'], batch_id=batch['id'],
                                scope=batch['scope'], captured_at=batch['captured_at'], stage='opencli_records',
                                last=datetime.fromisoformat(batch['captured_at']).timestamp(), parsed_rows=batch['count'],
                                reason=safe_text(batch['error'], '[已隐去]') if batch['error'] else None)
    rows.extend(feed_inventory(source))
    return rows


def summary(rows):
    result = {}
    for namespace in ('news', 'hot', 'index'):
        counts = Counter(row['category'] for row in rows if row['namespace'] == namespace)
        result[namespace] = {'total': sum(counts.values()), 'categories': counts}
    for row in rows:
        if 'list_coverage' in row:
            checks = row['list_coverage']
            result['news'].setdefault('list_coverage', {})[row['id']] = {
                'latest': checks['recent'][-1]['status'] if checks['recent'] else 'no_receipt',
                'open_reviews': len(checks['open']), 'completeness': checks['completeness']}
    feeds = [row for row in rows if row['namespace'] == 'index']
    result['index']['coverage'] = Counter(row['coverage'] for row in feeds)
    result['index']['sources'] = {row['id']: {k: row[k] for k in ('category', 'coverage')} for row in feeds}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', metavar='ID', help='裸 ID 返回所有同名登记；news:ID、hot:ID 或 index:ID 精确选择')
    parser.add_argument('--summary', action='store_true', help='按命名空间汇总；另列各指数原始分片状态与处理覆盖')
    args = parser.parse_args(argv)
    try:
        rows = inventory(args.source)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error('health.json 无法读取或回执格式损坏' if str(exc) == 'health.json 无法读取或回执格式损坏' else '登记配置无法读取或格式损坏')
    if not rows and args.source is not None:
        parser.error('未找到对应登记项')
    print(json.dumps(summary(rows) if args.summary else rows, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

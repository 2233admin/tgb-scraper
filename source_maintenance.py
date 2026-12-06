"""按登记项查看维护回执；时间为 Unix 秒，null 表示未记录。"""

import argparse
import json
import math
import re
from collections import Counter

from gen_sources import index, load
from news import EXTRA, SKIP

OUTCOMES = ('updated', 'unchanged', 'empty', 'error')
TIMES = ('last', 'last_success_at', 'retry_at')
COUNTS = ('parsed_rows', 'written_rows')
FIELDS = (*TIMES, *COUNTS, 'reason')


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


def inventory(source=None):
    news = index(load('sources.json')['sources']) | index(EXTRA)
    hot = index(load('crawlers.json')['jobs'])
    health = read_health()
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
            if namespace == 'news' and entry['kind'] in SKIP:
                category = 'skip'
            fields = {key: (receipt or {}).get(key) for key in FIELDS}
            if fields['reason'] is not None:
                fields['reason'] = safe_text(fields['reason'], '[已隐去]')
            interval = entry.get('interval_minutes')
            rows.append(dict(namespace=namespace, id=qualified,
                             name=safe_text(entry.get('board' if namespace == 'hot' else 'name'), id_),
                             interval_minutes=interval if type(interval) is int else None,
                             category=category, outcome=outcome, **fields,
                             scope='unknown', checkpoint='unknown'))
    return rows


def summary(rows):
    result = {}
    for namespace in ('news', 'hot'):
        counts = Counter(row['category'] for row in rows if row['namespace'] == namespace)
        result[namespace] = {'total': sum(counts.values()), 'categories': counts}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', metavar='ID', help='裸 ID 返回所有同名登记；news:ID 或 hot:ID 精确选择')
    parser.add_argument('--summary', action='store_true', help='仅显示各命名空间登记总数与分类计数')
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

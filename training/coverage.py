"""Report admitted mainland publishers in a frozen text release; zero is not evidence of no news."""
import argparse
from collections import Counter
from datetime import date
import json
from pathlib import Path
import re

from newsroom.decision import _json_line, _publish, _sha
from training.release import ROOT, bounds, load_release


def count_months(since, through, splits):
    start, end = map(date.fromisoformat, (since, through))
    if end < start or set(splits) != {'train', 'holdout'}:
        raise ValueError('invalid release range or splits')
    months = {f'{y:04}-{m:02}': {} for y in range(start.year, end.year+1) for m in range(1,13)
              if since[:7] <= f'{y:04}-{m:02}' <= through[:7]}
    ids, any_full, train_full = set(), set(), set()
    totals = {s:Counter() for s in splits}
    for split, records in splits.items():
        for row in records:
            if row['id'] in ids: raise ValueError('duplicate release sample ID')
            ids.add(row['id'])
            if row['group'] == 'licensed-text': continue
            origin, = row['origins']
            if (row['group'] in ('publisher-local','share-alike') and
                    origin['locator'].startswith('ops/history-domestic/job.sqlite3#batch=') and
                    origin['url'].startswith('https://www.openeuler.org/zh/')):
                publisher = 'openEuler'
            elif (row['group'] == 'qiuwen-by-sa' and origin.get('publisher') == '《求闻》编译组' and
                  origin['locator'].startswith('ops/history-qiuwen/job.sqlite3#batch=')):
                publisher = origin['publisher']
            else: raise ValueError('unclassified publisher: review release provenance')
            lo, hi = bounds(row); kind = row['material']
            if not start <= lo <= hi <= end or kind not in ('full_text','excerpt'):
                raise ValueError('unexpected date or material in release')
            month = (row.get('day') or row['edition_month'])[:7]
            counts = months[month].setdefault(split, {}).setdefault(publisher, Counter())
            counts[kind] += 1; totals[split][kind] += 1
            if kind == 'full_text':
                any_full.add(month)
                if split == 'train': train_full.add(month)
    return dict(since=since, through=through, months=months, totals=totals,
                train_full_months=sorted(train_full), any_split_full_months=sorted(any_full),
                no_full_text=[m for m in months if m not in any_full],
                scope='Only admitted openEuler and Qiuwen in this release. Empty = no admitted sample, not no published news. Issue months are not exact publication dates.')


def coverage(release, data=ROOT/'data'):
    if not re.fullmatch('[0-9a-f]{64}',release): raise ValueError('expected release digest')
    folder = data/'ops'/'training-releases'/release
    raw = (folder/'manifest.json').read_bytes()
    if _sha(raw) != release: raise ValueError('release digest mismatch')
    manifest = json.loads(raw)
    result = count_months(manifest['since'],manifest['through'],{s:load_release(release,s,data=data) for s in ('train','holdout')})
    result['release'] = release
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('release'); parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    receipt = coverage(args.release)
    if args.output: _publish(args.output, _json_line(receipt))
    print(json.dumps(receipt, ensure_ascii=False))

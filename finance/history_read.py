"""Read retained 2018 finance references. Filters select matches, not summary denominators."""
import argparse
from calendar import monthrange
from collections import Counter
from contextlib import closing
from datetime import date
import json
from pathlib import Path
import sqlite3

import nmd_runtime.acquisition_cache as acquisition_cache
from finance.topics import VERSION, PATTERNS, classify
from history.job import STAGE, validate

DATA = Path(__file__).resolve().parent.parent / 'data'
LANES = {'cnstock-paper': 'history-markets-2018', 'fomc-2018': 'history-fomc-2018',
         'eastmoney-wire-102': 'history-newswire', 'mainland-press': 'mainland-history',
         'chinanews-stock': 'history-cnstockwire-2018', 'us-etf-orders': 'history-etf-orders-2018'}
SCOPE = "source=? AND day >= '2018-01-01' AND day < '2019-01-01'"


def _rows(data, lane, states):
    relative = f'ops/{LANES[lane]}/job.sqlite3'
    path = data / relative
    if not path.is_file():
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.execute('BEGIN')
        for month, state, count in db.execute(f'''SELECT substr(day,1,7),state,count(*) FROM units
                WHERE {SCOPE} GROUP BY 1,state''', (lane,)):
            states[month][lane][state] = count
            states[month][lane]['not_scheduled'] -= count
        units = db.execute(f'''SELECT day,batch,n FROM units WHERE {SCOPE}
                               AND state='captured' ORDER BY day''', (lane,)).fetchall()
    for day, batch, n in units:
        receipt = acquisition_cache.replay(path, batch)
        locator = f'{relative}#batch={batch}'
        if n <= 0 or tuple(receipt[k] for k in ('source','scope','stage','count','outcome')) != (
                'job:' + lane, day, STAGE, n, 'captured'):
            raise ValueError(f'{locator}: checkpoint mismatch for {lane} on {day}')
        for i, row in enumerate(validate(receipt['rows'], day)):
            if lane != 'mainland-press' or row.get('section') == '财经':
                yield row, f'{locator}&ordinal={i}'


def _evidence(row, lane):
    fields = ['title']
    if lane == 'eastmoney-wire-102':
        fields.append('text')
    if lane == 'fomc-2018':
        fields.append('event_brief')
    evidence = {}
    for field in fields:
        for label, term in classify(row.get(field) or '').items():
            # Identify summary-only matches without returning words from the summary.
            evidence.setdefault(label, {})[field] = True if field == 'text' else term
    if lane == 'us-etf-orders':
        from history.etf_orders import ORDERS
        number, venue, fund = ORDERS[row['date']]
        if (row['key'], row.get('venue'), row.get('fund'), row.get('event_kind')) != ('federalregister:'+number, venue, fund, 'listing_rule_approval'):
            raise ValueError('unverified ETF venue or product')
        evidence['海外ETF'] = {'venue':venue, 'fund':fund}
    return evidence


def _sample(row, lane, locator, evidence):
    fields = ('key','title','date','url','material','publisher','index_time','published_at',
              'published_at_precision','timestamp_provenance','decision_time')
    sample = {k: row[k] for k in fields if k in row}
    for field in ('url_role', 'column'):
        if field in row:
            sample[field] = row[field]
    sample.update(source=lane, locator=locator, native_section=row.get('native_section') or
                  row.get('section') or row.get('column'), topic_evidence=evidence)
    if lane == 'fomc-2018':
        for field in ('event_brief', 'decision', 'target_low_pct', 'target_high_pct'):
            if field in row:
                sample[field] = row[field]
    if lane == 'us-etf-orders':
        sample.update({k:row[k] for k in ('venue','fund','event_kind','event_brief')})
    return sample


def report(data=DATA, *, topic=None, day=None, limit=3):
    if day is not None and (date.fromisoformat(day).year != 2018 or date.fromisoformat(day).isoformat() != day):
        raise ValueError('day must be YYYY-MM-DD in 2018')
    if limit < 0 or (topic is not None and topic not in PATTERNS):
        raise ValueError('invalid limit or topic')
    months = {f'2018-{m:02}': dict.fromkeys(PATTERNS, 0) for m in range(1,13)}
    states = {m: {s: {'not_scheduled': monthrange(2018,int(m[-2:]))[1]} for s in LANES} for m in months}
    result = dict(year=2018, taxonomy=VERSION, topic=topic, day=day, records=0, matched_records=0,
                  overlap=0, unclassified=0, by_source=dict.fromkeys(LANES, 0), by_material=Counter(),
                  by_topic=dict.fromkeys(PATTERNS, 0), month_topics=months, unit_states=states, sample=[])
    keys, days = set(), set()
    for lane in LANES:
        for row, locator in _rows(data, lane, states):
            evidence = _evidence(row, lane)
            namespace = 'chinanews' if lane in ('mainland-press', 'chinanews-stock') else lane
            identity = (namespace, row['key'])
            if identity in keys:
                continue
            keys.add(identity)
            days.add((lane, row['date']))
            result['records'] += 1
            result['by_source'][lane] += 1
            result['by_material'][row['material']] += 1
            result['overlap'] += len(evidence) > 1
            result['unclassified'] += not evidence
            for label in evidence:
                result['by_topic'][label] += 1
                months[row['date'][:7]][label] += 1
            if (day is None or day == row['date']) and (topic is None or topic in evidence):
                result['matched_records'] += 1
                if len(result['sample']) < limit:
                    result['sample'].append(_sample(row, lane, locator, evidence))
    result.update(unique_source_keys=len(keys), source_days=len(days))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--topic', choices=PATTERNS)
    parser.add_argument('--day')
    parser.add_argument('--limit', type=int, default=3)
    parser.add_argument('--output', type=Path, help='create a new UTF-8 JSON file instead of printing')
    args = parser.parse_args(argv)
    try:
        result = report(topic=args.topic, day=args.day, limit=args.limit)
        text = json.dumps(result, ensure_ascii=False, indent=2)
        if args.output:
            with args.output.open('x', encoding='utf-8') as out:
                print(text, file=out)
        else:
            print(text)
    except (ValueError, OSError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()

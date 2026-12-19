"""Offline discovery only: rank dated market index entries for original-source and rights review."""
import argparse
from collections import Counter, defaultdict
from calendar import monthrange
import json
import re

from finance_history_read import DATA, LANES, _rows
from finance_topics import VERSION, classify
from newsroom.decision import _json_line, _publish, _sha
from training_coverage import coverage

BASELINE = '07fdfd449f4b25a49e4c8a27d8739206c9f02cbd51335eb6ba8eaf927c46d0dd'
EDITORIAL = ('cnstock-paper', 'chinanews-stock', 'mainland-press')


def fingerprint(row):
    # Receipt locators can move; title, source key, date and permalink identify this index version.
    return _sha(_json_line([row[k] for k in ('key','url','date','title')]))


def dispositions(directory):
    held = set()
    for path in sorted(directory.glob('market-rights-decisions-*.json')):
        doc = json.loads(path.read_bytes())
        name = doc.get('packet','')
        if not re.fullmatch(r'market-editorial-review-[0-9a-f]{64}\.json',name):
            raise ValueError('invalid review packet name')
        raw = (directory/name).read_bytes()
        if name != f'market-editorial-review-{_sha(raw)}.json':
            raise ValueError('review packet digest mismatch')
        members = {r['version']:r['locator'] for r in json.loads(raw)['next']}
        for row in doc['items']:
            if (row['decision'] not in ('no_training_grant','not_original','metadata_insufficient')
                    or not row.get('basis') or not re.fullmatch('[0-9a-f]{64}', row['version'])
                    or fingerprint(row) != row['version'] or row['version'] not in members
                    or members[row['version']] != row.get('locator')):
                raise ValueError(f'invalid negative review: {path.name}')
            held.add(row['version'])
    return held


def choose(rows, missing, held, limit):
    if not 1 <= limit <= 16:
        raise ValueError('review batch limit must be 1..16')
    unique = {}
    for row in rows:
        if row['date'][:7] in missing and row['topic_evidence']:
            unique.setdefault(fingerprint(row), row)
    counts = Counter(label for row in unique.values() for label in row['topic_evidence'])
    by_month = defaultdict(list)
    for version,row in unique.items():
        if version not in held:
            topic = min(row['topic_evidence'], key=lambda label:(counts[label],label))
            by_month[row['date'][:7]].append(dict(row, version=version, priority_topic=topic))
    for group in by_month.values():
        group.sort(key=lambda r:(counts[r['priority_topic']],r['key'],r['url'],r['version']))
    result = []
    for offset in range(limit):
        for month in sorted(by_month):
            if offset < len(by_month[month]):
                result.append(by_month[month][offset])
                if len(result) == limit:
                    break
        if len(result) == limit:
            break
    return dict(index_candidates=len(unique), reviewed_versions=len(unique.keys() & held),
                missing_months=sorted(missing), editorial_label_counts=dict(counts), next=result)


def packet(release, data=DATA, limit=12):
    missing = {m for m in coverage(release,data)['no_full_text'] if m.startswith('2018-')}
    directory = data/'ops/domestic-cycle'
    held = dispositions(directory)
    # External screens without an exact version are leads only, never permanent exclusions.
    seen_metadata = {(r.get('url'),str(r.get('published_day') or r.get('displayed_publication_time') or '')[:10],r.get('title'))
                     for f in directory.glob('external-publisher-screen-*.json')
                     for r in json.loads(f.read_bytes()).get('items', []) if r.get('url') and r.get('title')}
    rows, lane_states = [], {}
    for lane in EDITORIAL:
        if not (data/'ops'/LANES[lane]/'job.sqlite3').is_file():
            raise FileNotFoundError(f'missing editorial archive: {lane}')
        states = {f'2018-{m:02}':{lane:{'not_scheduled':monthrange(2018,m)[1]}} for m in range(1,13)}
        for row, loc in _rows(data,lane,states):
            if row['material'] != 'index_reference':
                continue
            evidence = classify(row['title'])
            if evidence:
                if (row['url'],row['date'],row['title']) in seen_metadata:
                    held.add(fingerprint(row))
                rows.append(dict(key=row['key'], date=row['date'], url=row['url'], title=row['title'],
                                 archive_host=row.get('publisher') or row['source'], native_section=row['section'],
                                 locator=loc, topic_evidence=evidence))
        lane_states[lane] = {month:entry[lane] for month,entry in states.items()}
    result = dict(format='market-editorial-review/1', release=release, taxonomy=VERSION,
                  archive_status=lane_states,
                  scope='Metadata for rights review only. Index host is not necessarily the original publisher.',
                  **choose(rows,missing,held,limit))
    raw = _json_line(result)
    path = directory / f'market-editorial-review-{_sha(raw)}.json'
    _publish(path,raw)
    return dict(packet=path.name, candidates=result['index_candidates'], reviewed=result['reviewed_versions'],
                queued=len(result['next']))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--release', default=BASELINE)
    p.add_argument('--limit', type=int, default=12)
    args = p.parse_args()
    print(json.dumps(packet(args.release,limit=args.limit), ensure_ascii=False))

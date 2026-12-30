"""News time evidence, its per-origin journal, and offline publication benchmark."""
import argparse
import json
import re
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

UTC = timezone.utc
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
PUB_FIELDS = ('published_at_raw', 'published_at', 'published_at_precision', 'published_timezone',
              'source_created_at', 'timestamp_provenance', 'timestamp_confidence')
CLOCKS = ('first_seen_at', 'first_fetched_at', 'last_fetched_at')
TIME_FIELDS = PUB_FIELDS + CLOCKS
ISO = re.compile(r'(\d{4})([-/])(\d{2})\2(\d{2})(?:[ T](\d{2}:\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?(Z|[+-]\d{2}:\d{2})?)?')
STEP = {p: timedelta(**{k: 1}) for p, k in [('day', 'days'), ('minute','minutes'), ('second','seconds'),
                                             ('millisecond','milliseconds'), ('microsecond','microseconds')]}


def _zone(offset):
    if offset in ('Z', 'UTC'):
        return UTC
    if isinstance(offset, str) and re.fullmatch(r'[+-](?:[01]\d|2[0-3]):[0-5]\d', offset) and offset != '-00:00':
        return datetime.fromisoformat('2000-01-01T00:00'+offset).tzinfo
    return None


def publication(raw, *, field, kind, unit=None, offset=None):
    """Retain the JSON scalar as supplied. A host locale or a fetch date is never a source zone/date."""
    out = dict.fromkeys(PUB_FIELDS)
    out.update(published_at_raw=None if raw is None else json.dumps(raw, ensure_ascii=False),
               published_at_precision='unknown', timestamp_confidence='unresolved',
               timestamp_provenance=':'.join(str(v) for v in (kind, field, unit) if v))
    if field == 'updated' or type(raw) not in (str, int) or raw == '':
        return out
    text = str(raw).strip()
    try:
        if unit in ('epoch_s', 'epoch_ms'):
            if not re.fullmatch(r'-?[0-9]{1,18}', text):
                return out
            precision = 'second' if unit == 'epoch_s' else 'millisecond'
            dt = EPOCH + int(text) * STEP[precision]
            zone = 'UTC'
        elif m := ISO.fullmatch(text):
            year, sep, month, day_num, clock, sec, fraction, explicit = m.groups()
            day = f'{year}-{month}-{day_num}'
            date.fromisoformat(day)
            zone = explicit or offset
            if clock is None:
                out.update(published_at=day, published_at_precision='day', published_timezone=zone,
                           timestamp_confidence='mapped')
                return out
            precision = ('minute' if sec is None else 'second' if not fraction else
                         {3:'millisecond',6:'microsecond'}.get(len(fraction), f'fraction_{len(fraction)}'))
            iso_text = day + text[10:] if sep == '/' else text
            dt = datetime.fromisoformat(iso_text)
            out['published_at_precision'] = precision
            if _zone(zone) is None:
                return out
            dt = dt.replace(tzinfo=_zone(zone))
        else:
            # RFC 2822 and the Twitter/OpenCLI date spelling. Reject unspecified zone/date/seconds.
            clock = re.search(r'\b\d{2}:\d{2}(:\d{2})?\b', text)
            if not clock or not re.search(r'\b\d{4}\b', text):
                return out
            try:
                dt = parsedate_to_datetime(text)
            except ValueError:
                dt = datetime.strptime(text, '%a %b %d %H:%M:%S %z %Y')
            if dt.utcoffset() is None:
                return out
            precision = 'second' if clock[1] else 'minute'
            zone = dt.isoformat()[-6:]
        dt = dt.astimezone(UTC)
        spec = {'second':'seconds', 'minute':'minutes', 'millisecond':'milliseconds'}.get(precision, 'microseconds')
        normalized = dt.isoformat(timespec=spec)
        out.update(published_at=normalized, published_at_precision=precision,
                   published_timezone=zone, timestamp_confidence='mapped')
        if field and field.rsplit('.',1)[-1].lower() in ('ctime','created_at','created','createtimestamp','createdate'):
            out['source_created_at'] = normalized
    except (ValueError, TypeError, OverflowError):
        pass
    return out


def _interval(value, precision, zone=None):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if precision == 'day' and _zone(zone) is not None:
            dt = dt.replace(tzinfo=_zone(zone))
        if dt.utcoffset() is None:
            return None
        dt = dt.astimezone(UTC)
        step = STEP.get(precision)
        if not step and precision in ('fraction_1','fraction_2','fraction_4','fraction_5'):
            step = timedelta(microseconds=10 ** (6-int(precision[-1])))
        return (dt, dt + step) if step else None
    except (ValueError, TypeError, OverflowError):
        return None


def _range(row):
    return _interval(row.get('published_at'), row.get('published_at_precision',row.get('precision')),
                     row.get('published_timezone'))


def _utc(value):
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError('local receipt must have a timezone')
    return dt.astimezone(UTC).isoformat(timespec='microseconds')


def record_observations(db, namespace, rows):
    """Record evidence before editorial/content dedup. Caller owns transaction; no Parquet success implied."""
    tracked = [r for r in rows if r.get('_origin_key') and r.get('_observed_at')]
    if not tracked:
        return
    db.execute('''CREATE TABLE IF NOT EXISTS news_time_state(namespace TEXT, origin TEXT, first_seen_at TEXT,
        first_fetched_at TEXT, last_fetched_at TEXT, last_observed_at TEXT, evidence TEXT, effective TEXT,
        PRIMARY KEY(namespace,origin))''')
    db.execute('''CREATE TABLE IF NOT EXISTS news_time_versions(version INTEGER PRIMARY KEY, namespace TEXT,
        origin TEXT, observed_at TEXT, recorded_at TEXT, evidence TEXT, effective TEXT, reason TEXT)''')
    db.execute('CREATE INDEX IF NOT EXISTS news_time_origin ON news_time_versions(namespace,origin,version)')
    for r in tracked:
        key = (namespace, r['_origin_key'])
        at = _utc(r['_observed_at'])
        body = _utc(r['_body_at']) if r.get('_body_at') else None
        evidence = {k:r.get(k) for k in PUB_FIELDS}
        dump = json.dumps(evidence, ensure_ascii=False, separators=(',',':'))
        first = None if r.get('_legacy_known') else at
        db.execute('INSERT OR IGNORE INTO news_time_state(namespace,origin,first_seen_at) VALUES (?,?,?)', (*key,first))
        first, fetched, last, prior_at, prior_raw, prior_effective = db.execute('''SELECT first_seen_at,first_fetched_at,
            last_fetched_at,last_observed_at,evidence,effective FROM news_time_state WHERE namespace=? AND origin=?''', key).fetchone()
        effective, reason = dump, 'baseline' if prior_raw is None else 'source_changed'
        if prior_effective:
            old = json.loads(prior_effective)
            prev, new = _range(old), _range(evidence)
            if at < prior_at:
                effective, reason = prior_effective, 'late_delivery'
            elif old['published_at'] and (not evidence['published_at'] or
                    (prev and new and new[0] <= prev[0] and prev[1] <= new[1] and prev != new)):
                effective, reason = prior_effective, 'less_precise_evidence'
        if first and at < first:
            first = at
        if body:
            if not r.get('_legacy_known') or fetched or first:
                fetched = min(body, fetched or body)
            last = max(body, last or body)
        if prior_raw != dump or prior_effective != effective:
            db.execute('''INSERT INTO news_time_versions(namespace,origin,observed_at,recorded_at,evidence,effective,reason)
                VALUES (?,?,?,?,?,?,?)''', (*key,at,datetime.now(UTC).isoformat(timespec='microseconds'),dump,effective,reason))
        db.execute('''UPDATE news_time_state SET first_seen_at=?,first_fetched_at=?,last_fetched_at=?,last_observed_at=?,
            evidence=?,effective=? WHERE namespace=? AND origin=?''', (first,fetched,last,max(at,prior_at or at),dump,effective,*key))
        r.update(json.loads(effective), first_seen_at=first, first_fetched_at=fetched, last_fetched_at=last)


def discovery_latency(row):
    """Point estimate only for an evidenced live receipt and a second-or-finer source clock."""
    window = _range(row)
    if row.get('acquisition_mode') != 'live' or not window or window[1] - window[0] > STEP['second']:
        return None
    try:
        return (datetime.fromisoformat(_utc(row['first_seen_at'])) - window[0]).total_seconds()
    except (KeyError, TypeError, ValueError):
        return None


def verify_evidence(sample, root):
    """Re-extract the ID and source clock from each saved detail page or native API item."""
    from hashlib import sha256
    from lxml import html

    count = 0
    for event in sample['events']:
        for r in event['reports']:
            data = (root / r['raw_response_ref']).read_bytes()
            if sha256(data).hexdigest() != r['evidence_sha256']:
                raise ValueError(f"evidence hash mismatch: {r['upstream_id']}")
            text = data.decode('utf-8')
            if r['source'] == '东方财富':
                item = json.loads(text)
                uid, raw = str(item['code']), item['showTime']
            elif r['source'] == '财联社电报':
                item = json.loads(html.fromstring(text).get_element_by_id('__NEXT_DATA__').text)['props']['pageProps']['articleDetail']
                uid, raw = str(item['id']), item['ctime']
            elif r['source'] == '新浪7×24':
                uid = re.search(r"kxId:\s*'(\d+)'", text)[1]
                raw = html.fromstring(text).cssselect('.news-date')[0].text_content().strip()
            elif r['source'] == '金十':
                uid = re.search(r'routePath:"\\u002Fdetail\\u002F(\d+)"', text)[1]
                spans = html.fromstring(text).cssselect('.content-time span')
                raw = spans[0].text_content() + ' ' + spans[-1].text_content()
            else:
                raise ValueError('unexpected benchmark source')
            obs = publication(raw, kind='benchmark', field=r['timestamp_provenance'], unit=r['field_unit'],
                              offset=r['published_timezone'])
            if (uid != r['upstream_id'] or raw != r['published_at_raw'] or _range(obs) != _range(r)):
                raise ValueError(f"time/identity mismatch: {r['upstream_id']}")
            count += 1
    return count


def replay(sample):
    """Rank only non-overlapping reported publication intervals, never local receipts."""
    events, rows = [], []
    for event in sample['events']:
        reports = event['reports']
        rows.extend(reports)
        timed = sorted([(i, r) for r in reports if (i := _range(r))], key=lambda x:x[0])
        first = second = gap = None
        if timed and (len(timed)==1 or timed[0][0][1] <= timed[1][0][0]):
            first = timed[0][1]['source']
            if len(timed)>1 and (len(timed)==2 or timed[1][0][1] <= timed[2][0][0]):
                second = timed[1][1]['source']
                if all(r.get('published_at_precision',r.get('precision')) in ('second','millisecond','microsecond') for _,r in timed[:2]):
                    gap = (timed[1][0][0]-timed[0][0][0]).total_seconds()
        events.append(dict(fact=event['fact'], comparable=len(timed), first=first, second=second, gap_seconds=gap))
    return dict(events=events, reports=len(rows), evidence_refs=sum(bool(r.get('raw_response_ref')) for r in rows),
                latency_samples=sum(discovery_latency(r) is not None for r in rows))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Replay the offline multi-source publication benchmark')
    parser.add_argument('fixture', type=Path, nargs='?', default=Path(__file__).parent.parent/'fixtures/news-temporal/benchmark.json')
    parser.add_argument('--verify-evidence', action='store_true', help='read and verify the local evidence pack')
    args = parser.parse_args()
    sample = json.loads(args.fixture.read_text(encoding='utf-8'))
    result = replay(sample)
    if args.verify_evidence:
        result['verified_evidence'] = verify_evidence(sample, Path(__file__).parent.parent)
    print(json.dumps(result, ensure_ascii=False, indent=2))

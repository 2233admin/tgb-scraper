"""Read a verified reference-cache article from a caller-owned workspace."""
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path

from .key_index import check_body, checked_rows, lookup
from .receipts import _reader, replay

NAMES = ('safe-qa', 'voa-markets')


def history_rows(path, relative, *, unit=None):
    with closing(_reader(path)) as db:
        query = "SELECT source,day,batch,n FROM units WHERE state='captured'"
        if unit is not None:
            query += ' AND source=? AND day=?'
        units = db.execute(query+' ORDER BY rank', unit or ()).fetchall()
    for lane, day, batch, n in units:
        source = 'job:' + lane
        receipt = replay(path, batch)
        for ordinal, raw in enumerate(checked_rows(receipt, lane, day, n)):
            yield source, f'{relative}#batch={batch}&ordinal={ordinal}', raw, receipt, ordinal


def _by_key(name, key, ops):
    if name not in NAMES:
        raise ValueError('unknown market source')
    base = Path(ops) / ('body-cache-2018-'+name)
    result = lookup(base/'job.sqlite3', f'ops/{base.name}/job.sqlite3', name, key)
    if result is None:
        raise KeyError(key)
    return result


def prepare(name, *, ops):
    return _by_key(name, None, ops)


def inspect(name, key=None, *, ops, day=None):
    if key is not None and day is None:
        return _by_key(name, key, ops)
    if name not in NAMES:
        raise ValueError('unknown market source')
    base = Path(ops) / ('body-cache-2018-'+name)
    unit = None
    if day is not None:
        if key is None or date.fromisoformat(day).isoformat() != day:
            raise ValueError('use YYYY-MM-DD with an article key')
        unit = (name, day)
    count, days, chars, ids, hashes = Counter(), [], 0, set(), set()
    for lane, loc, row, receipt, _ in history_rows(base/'job.sqlite3', f'ops/{base.name}/job.sqlite3', unit=unit):
        text = row['text']
        check_body(row, loc)
        if lane != 'job:'+name or row['key'] in ids:
            raise ValueError(f'invalid or duplicate cached body: {loc}')
        if key == row['key']:
            return dict(row,locator=loc,captured_at=receipt['captured_at'])
        days.append(row['date']); ids.add(row['key']); hashes.add(row['text_sha256']); chars += len(text)
        count[row['date'][:7]] += 1
    if key is not None:
        raise KeyError(key)
    return dict(source=name,articles=len(days),distinct_bodies=len(hashes),characters=chars,
                first=min(days,default=None),last=max(days,default=None),months=dict(sorted(count.items())))

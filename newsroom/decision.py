"""Freeze the evidence a news decision can read now; export training inputs offline by digest."""
import argparse
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import hashlib
from itertools import islice
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile

from cnnews.status import NEWS_DB
from history.wikinews_archive import wiki_allowed

STORE = NEWS_DB.parent / 'decisions'
FORMAT = 'news-decision/1'
WIKI_FIELDS = ('publisher', 'title', 'published_on', 'url', 'revision_id', 'attribution', 'text_license', 'license_policy_url')
CST = timezone(timedelta(hours=8))


def _now():
    return datetime.now(timezone.utc)


def _json_line(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode('utf-8')


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _publish(path, data):
    """Publish complete bytes without replacing an existing decision or export."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = tmp.name
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            tmp.close()
            Path(name).unlink()
            raise
    try:
        os.link(name, path)
    except FileExistsError:
        if path.read_bytes() != data:
            raise FileExistsError(f'refusing to overwrite {path}')
    finally:
        Path(name).unlink()


def _known_time(value, cutoff):
    try:
        at = datetime.fromisoformat(value)
        return at.utcoffset() is not None and at <= cutoff
    except (TypeError, ValueError):
        return False


def _known_publication(value, precision, cutoff):
    if precision == 'second':
        return _known_time(value, cutoff)
    if precision == 'minute':
        if not isinstance(value, str) or not re.fullmatch(
                r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::00)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)', value):
            return False
        try:
            at = datetime.fromisoformat(value)
            if at.utcoffset() is None or at.second != 0 or at.microsecond != 0:
                return False
            return at + timedelta(minutes=1) <= cutoff
        except (TypeError, ValueError, OverflowError):
            return False
    if precision == 'day':
        try:
            day = date.fromisoformat(value)
            return day.isoformat() == value and day <= cutoff.astimezone(CST).date()
        except (TypeError, ValueError):
            pass
    return False


def freeze(db_path, store, *, wikinews=None, limit=3):
    """No caller-supplied cutoff: archive payloads must be in hand before the SQLite read is pinned."""
    if limit < 0:
        raise ValueError('negative archive limit')
    archive = []
    if wikinews is not None:
        with Path(wikinews).open(encoding='utf-8') as stream:
            for line in islice(stream, limit):
                row = json.loads(line)
                archive.append({k: row.get(k) for k in WIKI_FIELDS})
    references, licensed, excluded = [], [], Counter()
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        db.execute('SELECT max(id) FROM article_versions').fetchone()  # BEGIN alone does not pin a read view.
        cutoff = _now()
        rows = db.execute('''WITH ranked AS (
            SELECT v.*,f.checked_at,ROW_NUMBER() OVER (PARTITION BY v.source,v.url ORDER BY v.id DESC) AS n
            FROM article_versions v JOIN history_finishes f USING(run_id,source))
            SELECT id,run_id,source,url,available_at,checked_at,published_at,precision,attribution,title,rights_url
            FROM ranked WHERE n=1 ORDER BY source,url''')
        for row in rows:
            if not (all(_known_time(row[k], cutoff) for k in ('available_at','checked_at'))
                    and _known_publication(row['published_at'], row['precision'], cutoff)):
                excluded['unknown_or_future_time'] += 1
                continue
            references.append({**dict(row), 'use_status': 'reference_only'})
    for row in archive:
        if not wiki_allowed(row):
            excluded['no_verified_archive_license'] += 1
        elif not _known_publication(row['published_on'], 'day', cutoff):
            excluded['unknown_or_future_time'] += 1
        else:
            licensed.append(row)
    body = _json_line({'format': FORMAT, 'decision_at': cutoff.isoformat(timespec='microseconds'),
                       'references': references, 'licensed': licensed, 'excluded': dict(excluded)})
    key = _sha(body)
    _publish(Path(store) / f'{key}.json', body)
    return key


def export(store, snapshot_id, output):
    if not re.fullmatch(r'[0-9a-f]{64}', snapshot_id):
        raise ValueError('expected SHA-256 snapshot ID')
    manifest = (Path(store) / f'{snapshot_id}.json').read_bytes()
    if _sha(manifest) != snapshot_id:
        raise ValueError('snapshot digest mismatch')
    snapshot = json.loads(manifest)
    if snapshot['format'] != FORMAT:
        raise ValueError('unsupported snapshot format')
    cutoff = datetime.fromisoformat(snapshot['decision_at'])
    if cutoff.utcoffset() is None:
        raise ValueError('snapshot has no time zone')
    samples = []
    for row in snapshot['licensed']:
        if not wiki_allowed(row) or not _known_publication(row['published_on'], 'day', cutoff):
            raise ValueError('invalid licensed evidence in snapshot')
        samples.append(_json_line({'input': {'title': row['title'], 'published_on': row['published_on'], 'precision': 'day'},
                                   'provenance': {k: row[k] for k in ('url', 'revision_id', 'attribution', 'text_license', 'license_policy_url')},
                                   'snapshot_id': snapshot_id}))
    data = b''.join(samples)
    _publish(Path(output), data)
    return {'snapshot_id': snapshot_id, 'decision_at': snapshot['decision_at'], 'rows': len(samples),
            'reference_only': len(snapshot['references']), 'excluded': snapshot['excluded'], 'sha256': _sha(data)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    f = commands.add_parser('freeze', help='capture local inputs now, not at a past date')
    f.add_argument('--db', type=Path, default=NEWS_DB)
    f.add_argument('--store', type=Path, default=STORE)
    f.add_argument('--wikinews', type=Path, help='trusted dated local Chinese Wikinews revision archive')
    f.add_argument('--limit', type=int, default=3, help='maximum archive lines considered, in file order')
    e = commands.add_parser('export', help='read only a previously frozen manifest')
    e.add_argument('snapshot_id')
    e.add_argument('--store', type=Path, default=STORE)
    e.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == 'freeze':
            print(freeze(args.db, args.store, wikinews=args.wikinews, limit=args.limit))
        else:
            print(json.dumps(export(args.store, args.snapshot_id, args.output)))
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()

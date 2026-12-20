"""Local, ordered acquisition batches. Replay is offline and never changes seen state."""
import argparse
import hashlib
import json
import re
import sqlite3
import uuid
import zlib
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

DEFAULT = Path(__file__).resolve().parent.parent / 'data' / 'acquisition-cache.sqlite3'

_SECRET = re.compile(r'(?:authorization|cookie|token|password|passwd|secret|signature|apikey|sessionid|credential)', re.I)


def _public(value):
    if isinstance(value, dict):
        return {k: ('[redacted]' if _SECRET.search(k.replace('-', '').replace('_', '')) else _public(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [_public(v) for v in value]
    if isinstance(value, str) and '://' in value:
        value = re.sub(r'(https?://)[^/\s?#@]+@', r'\1', value, flags=re.I)
        return re.sub(r'([?&])([^=&#\s]+)=([^&#\s]*)', lambda m: m[1]+m[2]+'=[redacted]'
                      if _SECRET.search(m[2].replace('-', '').replace('_', '')) else m[0], value)
    return value


from nmd_runtime.receipts import FIELDS, _reader, replay


def capture(db_path, source, rows, *, stage, scope='', error=None, batch_id=None, captured_at=None, contract=None):
    """Capture each observation once. A replayed external receipt must match its original batch."""
    if batch_id is not None and (not scope or not captured_at):
        raise ValueError('an external receipt requires its scope and observation time')
    at = captured_at or datetime.now(timezone.utc).isoformat(timespec='microseconds')
    if (rows is None) != (error is not None) or (rows is not None and not isinstance(rows, list)):
        raise ValueError('expected a list on success or null rows on error')
    batch = batch_id or uuid.uuid4().hex
    digest = count = payload = None
    outcome = 'error'
    if rows is not None:
        rows = _public(rows)
        raw = json.dumps(rows, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
        digest = hashlib.sha256(raw).hexdigest()
        count = len(rows)
        outcome = 'captured' if count else 'empty'
        payload = zlib.compress(raw)
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=30)) as db, db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('CREATE TABLE IF NOT EXISTS objects(sha256 TEXT PRIMARY KEY, payload BLOB NOT NULL)')
        db.execute('''CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY, source TEXT NOT NULL,
            scope TEXT NOT NULL, stage TEXT NOT NULL, captured_at TEXT NOT NULL, outcome TEXT NOT NULL,
            count INTEGER, sha256 TEXT REFERENCES objects(sha256), error TEXT)''')
        db.execute('CREATE INDEX IF NOT EXISTS batches_source_time ON batches(source,captured_at)')
        if payload is not None:
            db.execute('INSERT INTO objects VALUES (?,?) ON CONFLICT(sha256) DO NOTHING', (digest, payload))
        fields = (batch, source, scope, stage, at, outcome, count, digest, error)
        inserted = db.execute(f'INSERT INTO batches({FIELDS}) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING',
                              fields).rowcount
        if not inserted and (batch_id is None or fields != db.execute(
                f'SELECT {FIELDS} FROM batches WHERE id=?', (batch,)).fetchone()):
            raise ValueError('conflicting acquisition receipt')
        if contract is not None:
            if not inserted:
                raise ValueError('cannot retag an existing receipt')
            db.execute('CREATE TABLE IF NOT EXISTS batch_contracts(batch TEXT PRIMARY KEY REFERENCES batches(id), contract TEXT NOT NULL)')
            db.execute('INSERT INTO batch_contracts VALUES (?,?)', (batch, contract))
    if rows is not None:
        from newsroom.organization import project
        with closing(sqlite3.connect(path, timeout=30)) as db, db:
            project(db, batch, source, stage, scope, at, rows)
    return batch




def recent(path=DEFAULT, source=None, limit=20):
    if not 1 <= limit <= 1000:
        raise ValueError('limit must be 1..1000')
    where, args = (' WHERE source=?', (source,)) if source is not None else ('', ())
    with closing(_reader(path)) as db:
        return [dict(r) for r in db.execute(f'SELECT {FIELDS} FROM batches{where} ORDER BY captured_at DESC,rowid DESC LIMIT ?', (*args, limit))]




if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', default=DEFAULT, type=Path)
    sub = parser.add_subparsers(dest='command', required=True)
    listing = sub.add_parser('list')
    listing.add_argument('--source')
    listing.add_argument('--limit', type=int, default=20)
    sub.add_parser('replay').add_argument('batch')
    args = parser.parse_args()
    try:
        result = recent(args.db, args.source, args.limit) if args.command=='list' else replay(args.db,args.batch)
    except (sqlite3.Error, KeyError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')
    print(json.dumps(result, ensure_ascii=False))

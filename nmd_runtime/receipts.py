"""Read and verify an immutable acquisition receipt without opening a writer."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import zlib

FIELDS = 'id, source, scope, stage, captured_at, outcome, count, sha256, error'


def _reader(path):
    db = sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro', uri=True, timeout=30)
    db.row_factory = sqlite3.Row
    return db


def replay(path, batch):
    with closing(_reader(path)) as db:
        return replay_on(db, batch)


def replay_on(db, batch):
    receipt = db.execute(f'SELECT {FIELDS} FROM batches WHERE id=?', (batch,)).fetchone()
    if receipt is None:
        raise KeyError(f'unknown batch: {batch}')
    result = dict(receipt)
    if result['outcome']=='error':
        return result | {'rows': None}
    obj = db.execute('SELECT payload FROM objects WHERE sha256=?', (result['sha256'],)).fetchone()
    try:
        raw = zlib.decompress(obj[0]) if obj else b''
        if hashlib.sha256(raw).hexdigest() != result['sha256']:
            raise ValueError('digest mismatch')
        rows = json.loads(raw)
        if not isinstance(rows, list) or len(rows) != result['count']:
            raise ValueError('row count mismatch')
    except (ValueError, zlib.error) as exc:
        raise ValueError(f'corrupt batch {batch}') from exc
    return result | {'rows': rows}

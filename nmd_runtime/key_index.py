"""SQLite locator for a single source's body archive; payloads stay in objects."""
from contextlib import closing
from hashlib import sha256
import sqlite3

from .history_evidence import STAGE, validate
from .receipts import _reader, replay_on


def checked_rows(receipt, lane, day, n):
    if n <= 0 or tuple(receipt[k] for k in ('source','scope','stage','count','outcome')) != ('job:'+lane, day, STAGE, n, 'captured'):
        raise ValueError(f'checkpoint mismatch for {lane} on {day}')
    return validate(receipt['rows'], day)


def check_body(row, loc):
    text = row.get('text')
    if (row.get('material') != 'full_text' or row.get('body_complete') is not True or
        row.get('use_status') != 'reference_cache_only' or not isinstance(text, str) or
        not text.strip() or row.get('text_sha256') != sha256(text.encode()).hexdigest()):
        raise ValueError(f'invalid cached body: {loc}')


# Versioned names: never accept a partial installation as coverage for a miss.
OBJECTS = {'nmd_key_v1', 'nmd_key_rank', 'nmd_dirty_v1', 'nmd_unit_insert', 'nmd_unit_update', 'nmd_unit_delete', 'nmd_unit_replace'}


def _installed(db):
    found = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE name IN (?,?,?,?,?,?,?)", tuple(OBJECTS))}
    if found and found != OBJECTS:
        raise ValueError('incomplete news key index schema')
    return bool(found)


def _install(db):
    db.execute('CREATE TABLE nmd_key_v1(key TEXT PRIMARY KEY, rank INTEGER NOT NULL, ordinal INTEGER NOT NULL) WITHOUT ROWID')
    db.execute('CREATE INDEX nmd_key_rank ON nmd_key_v1(rank)')
    db.execute('CREATE TABLE nmd_dirty_v1(rank INTEGER PRIMARY KEY)')
    db.execute("INSERT INTO nmd_dirty_v1 SELECT rank FROM units WHERE state='captured'")
    # ON CONFLICT DO NOTHING also works under a caller's INSERT OR REPLACE.
    for trigger, event, condition, ranks in (
        ('insert', 'AFTER INSERT', "NEW.state='captured'", ('NEW.rank',)),
        ('delete', 'AFTER DELETE', "OLD.state='captured'", ('OLD.rank',)),
        ('update', 'AFTER UPDATE OF rank,source,day,state,batch,n', "OLD.state='captured' OR NEW.state='captured'", ('OLD.rank','NEW.rank')),
    ):
        statements = ''.join(f'INSERT INTO nmd_dirty_v1 VALUES({rank}) ON CONFLICT DO NOTHING;' for rank in ranks)
        db.execute(f'CREATE TRIGGER nmd_unit_{trigger} {event} ON units WHEN {condition} BEGIN {statements} END')
    # REPLACE can silently delete the old row without firing its DELETE trigger.
    db.execute('''CREATE TRIGGER nmd_unit_replace BEFORE INSERT ON units BEGIN
        INSERT INTO nmd_dirty_v1 SELECT rank FROM units WHERE state='captured' AND
        (rank=NEW.rank OR (source=NEW.source AND day=NEW.day)) ON CONFLICT DO NOTHING; END''')


def _pending(db):
    return db.execute('SELECT 1 FROM nmd_dirty_v1 LIMIT 1').fetchone() is not None


def _refresh(db, name):
    db.execute('DELETE FROM nmd_key_v1 WHERE rank IN (SELECT rank FROM nmd_dirty_v1)')
    processed = 0
    for rank, lane, day, batch, n in db.execute('''SELECT u.rank,u.source,u.day,u.batch,u.n
            FROM nmd_dirty_v1 d CROSS JOIN units u ON u.rank=d.rank WHERE u.state='captured' '''):
        if lane != name:
            raise ValueError('unexpected source in body archive')
        rows = checked_rows(replay_on(db, batch), lane, day, n)
        for ordinal, row in enumerate(rows):
            check_body(row, batch)
            try:
                db.execute('INSERT INTO nmd_key_v1 VALUES (?,?,?)', (row['key'],rank,ordinal))
            except sqlite3.IntegrityError as exc:
                raise ValueError(f'duplicate article key: {row["key"]}') from exc
        processed += 1
    db.execute('DELETE FROM nmd_dirty_v1')
    return processed


def _select(db, name, key, relative, processed):
    if key is None:
        return dict(source=name, indexed_keys=db.execute('SELECT count(*) FROM nmd_key_v1').fetchone()[0], refreshed_batches=processed)
    loc = db.execute('''SELECT k.ordinal,u.source,u.day,u.batch,u.n,u.state FROM nmd_key_v1 k
                        LEFT JOIN units u ON u.rank=k.rank WHERE k.key=?''', (key,)).fetchone()
    if loc is None:
        return None
    ordinal, lane, day, batch, n, state = loc
    if lane != name or state != 'captured':
        raise ValueError('stale news key locator')
    receipt = replay_on(db, batch)
    rows = checked_rows(receipt, lane, day, n)
    if not 0 <= ordinal < len(rows) or rows[ordinal]['key'] != key:
        raise ValueError('article identity differs from index')
    locator = f'{relative}#batch={batch}&ordinal={ordinal}'
    check_body(rows[ordinal], locator)
    return dict(rows[ordinal], locator=locator, captured_at=receipt['captured_at'])


def lookup(path, relative, name, key):
    with closing(_reader(path)) as db:
        db.execute('BEGIN')
        if _installed(db) and not _pending(db):
            return _select(db, name, key, relative, 0)
    # Cold builders serialize. A miss must still commit the completed index.
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=rw', uri=True, timeout=30)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN IMMEDIATE')
            if not _installed(db):
                _install(db)
            count = _refresh(db, name) if _pending(db) else 0
            return _select(db, name, key, relative, count)
    except sqlite3.OperationalError as exc:
        if 'readonly' in str(exc).lower() or 'unable to open' in str(exc).lower():
            raise ValueError('news key index needs a writable workspace once; prepare with news index SOURCE or use --day') from exc
        raise

'''Indexed incremental cross-source duplicate lookup; recall only, never merges.'''

import re
import sqlite3
import time
from hashlib import sha256

_K = 6
_SAMPLE = 64
_PROBE = 12
_POSTING_CAP = 200
_MIN_SHARED = 2
_WINDOW_US = 7 * 24 * 3600 * 1000000
_MAX_CODES = 20
_MAX_ENTITIES = 40
_MAX_LIMIT = 100

_WS = re.compile('\\s+')

def _norm(text):
    return _WS.sub('', text.casefold())


def _fingerprint(norm):
    return sha256(norm.encode('utf-8')).hexdigest()


def _shingles(norm):
    if len(norm) <= _K:
        return [norm] if norm else []
    grams = {norm[i:i + _K] for i in range(len(norm) - _K + 1)}
    ranked = sorted(grams, key=lambda g: sha256(g.encode('utf-8')).digest())
    return ranked[:_SAMPLE]


def _values(facts, kind, limit):
    values = {f['raw'] for f in facts if f.get('kind') == kind and f.get('raw')}
    return sorted(values)[:limit]

def init(db):
    '''Create lookup tables and indexes; the only call here that commits.'''
    if not isinstance(db, sqlite3.Connection):
        raise ValueError('db must be a sqlite3.Connection')
    db.execute('CREATE TABLE IF NOT EXISTS rel_obs(observation_id TEXT PRIMARY KEY,'
               ' fingerprint TEXT NOT NULL, observed_us INTEGER NOT NULL,'
               ' text_len INTEGER NOT NULL)')
    db.execute('CREATE INDEX IF NOT EXISTS rel_obs_fp_time ON rel_obs(fingerprint, observed_us)')
    db.execute('CREATE INDEX IF NOT EXISTS rel_obs_time ON rel_obs(observed_us)')
    for table, kind in (('rel_shingle', 'shingle'), ('rel_code', 'code'), ('rel_entity', 'entity')):
        db.execute(f'CREATE TABLE IF NOT EXISTS {table}({kind} TEXT NOT NULL,'
                   f' observation_id TEXT NOT NULL, observed_us INTEGER NOT NULL, PRIMARY KEY ({kind}, observed_us, observation_id)) WITHOUT ROWID')
        db.execute(f'CREATE INDEX IF NOT EXISTS {table}_by_obs ON {table}(observation_id)')
    db.commit()


def prune(db, *, before_us=None):
    '''Drop lookup postings older than the 7d candidate window; safe because
    candidates() anchors its window on the queried observation's own observed_us.'''
    _require_db(db)
    if before_us is None:
        before_us = time.time_ns() // 1000 - _WINDOW_US
    if not isinstance(before_us, int) or before_us < 0:
        raise ValueError('before_us must be a non-negative int')
    n = 0
    db.execute('DELETE FROM rel_obs WHERE observed_us < ?', (before_us,))
    for table in ('rel_shingle', 'rel_code', 'rel_entity'):
        cur = db.execute(f'DELETE FROM {table} WHERE observed_us < ?', (before_us,))
        n += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    db.commit()
    return n


def _require_db(db):
    if not isinstance(db, sqlite3.Connection):
        raise ValueError('db must be a sqlite3.Connection')


def index(db, observation_id, text, facts, observed_us):
    '''Add or replace one observation's lookup entries; never commits.'''
    _require_db(db)
    if not isinstance(observation_id, str) or not observation_id:
        raise ValueError('observation_id must be a non-empty str')
    if text is None:
        text = ''
    if not isinstance(text, str):
        raise ValueError('text must be a str')
    if facts is None:
        facts = []
    if not isinstance(facts, list):
        raise ValueError('facts must be a list of dicts')
    if not isinstance(observed_us, int) or observed_us < 0:
        raise ValueError('observed_us must be a non-negative int')
    norm = _norm(text)
    db.execute('INSERT INTO rel_obs(observation_id, fingerprint, observed_us, text_len)'
               ' VALUES(?, ?, ?, ?) ON CONFLICT(observation_id) DO UPDATE SET'
               ' fingerprint=excluded.fingerprint, observed_us=excluded.observed_us,'
               ' text_len=excluded.text_len',
               (observation_id, _fingerprint(norm), observed_us, len(norm)))
    db.execute('DELETE FROM rel_shingle WHERE observation_id=?', (observation_id,))
    db.execute('DELETE FROM rel_code WHERE observation_id=?', (observation_id,))
    db.execute('DELETE FROM rel_entity WHERE observation_id=?', (observation_id,))
    db.executemany('INSERT OR IGNORE INTO rel_shingle(shingle, observation_id, observed_us) VALUES(?, ?, ?)',
                   [(s, observation_id, observed_us) for s in _shingles(norm)])
    db.executemany('INSERT OR IGNORE INTO rel_code(code, observation_id, observed_us) VALUES(?, ?, ?)',
                   [(c, observation_id, observed_us) for c in _values(facts, 'code', _MAX_CODES)])
    db.executemany('INSERT OR IGNORE INTO rel_entity(entity, observation_id, observed_us) VALUES(?, ?, ?)',
                   [(e, observation_id, observed_us) for e in _values(facts, 'company', _MAX_ENTITIES)])


def _windowed_postings(db, table, column, values, exclude, lo, hi):
    counts = {}
    for value in values:
        rows = db.execute(f'SELECT t.observation_id FROM {table} t'
                          f' WHERE t.{column}=? AND t.observation_id != ?'
                          ' AND t.observed_us BETWEEN ? AND ? ORDER BY t.observed_us DESC LIMIT ?',
                          (value, exclude, lo, hi, _POSTING_CAP)).fetchall()
        for (other,) in rows:
            counts[other] = counts.get(other, 0) + 1
    return counts


def _shared_values(db, table, column, mine, others):
    '''Map other observation_id -> shared values with mine; read-only.'''
    if not others or not mine:
        return {}
    mine_set = set(mine)
    shared = {o: set() for o in others}
    step = 500
    others = list(others)
    for i in range(0, len(others), step):
        chunk = others[i:i + step]
        marks = ','.join('?' * len(chunk))
        rows = db.execute(f'SELECT observation_id, {column} FROM {table}'
                          f' WHERE observation_id IN ({marks})', chunk).fetchall()
        for other, value in rows:
            if value in mine_set:
                shared[other].add(value)
    return shared


def candidates(db, observation_id, limit=20):
    '''Recall duplicate candidates for one observation; read-only, never self-links.'''
    _require_db(db)
    if not isinstance(observation_id, str) or not observation_id:
        raise ValueError('observation_id must be a non-empty str')
    if not isinstance(limit, int) or not 1 <= limit <= _MAX_LIMIT:
        raise ValueError(f'limit must be an int in 1..{_MAX_LIMIT}')
    target = db.execute('SELECT fingerprint, observed_us FROM rel_obs WHERE observation_id=?',
                        (observation_id,)).fetchone()
    if target is None:
        return []
    fingerprint, observed = target[0], target[1]
    if fingerprint == _fingerprint(''):
        return []
    lo, hi = observed - _WINDOW_US, observed + _WINDOW_US
    exact = {r[0] for r in db.execute('SELECT observation_id FROM rel_obs WHERE fingerprint=?'
                                     ' AND observation_id != ? AND observed_us BETWEEN ? AND ? ORDER BY observed_us DESC LIMIT ?',
                                     (fingerprint, observation_id, lo, hi, limit)).fetchall()}
    shingles = [r[0] for r in db.execute('SELECT shingle FROM rel_shingle WHERE observation_id=?',
                                        (observation_id,)).fetchall()]
    shared = {}
    if shingles:
        # Cap each lookup before ranking: a common phrase can have millions of matches.
        def rarity(token):
            n = db.execute('SELECT count(*) FROM (SELECT 1 FROM rel_shingle WHERE shingle=? '
                              'AND observed_us BETWEEN ? AND ? LIMIT ?)',
                              (token, lo, hi, _POSTING_CAP)).fetchone()[0]
            return n == 1, n, token
        probe = sorted(shingles, key=rarity)[:_PROBE]
        shared = _windowed_postings(db, 'rel_shingle', 'shingle', probe, observation_id, lo, hi)
    near = {o for o, n in shared.items() if n >= _MIN_SHARED}
    grouped = exact | near
    if not grouped:
        return []
    mine_codes = [r[0] for r in db.execute('SELECT code FROM rel_code WHERE observation_id=?',
                                          (observation_id,)).fetchall()]
    mine_entities = [r[0] for r in db.execute('SELECT entity FROM rel_entity WHERE observation_id=?',
                                             (observation_id,)).fetchall()]
    code_hits = _shared_values(db, 'rel_code', 'code', mine_codes, grouped)
    entity_hits = _shared_values(db, 'rel_entity', 'entity', mine_entities, grouped)
    marks = ','.join('?' * len(grouped))
    stamps = {r[0]: r[1] for r in db.execute('SELECT observation_id, observed_us FROM rel_obs'
        f' WHERE observation_id IN ({marks})', list(grouped)).fetchall()}
    out = []
    for other in grouped:
        reasons = []
        if other in exact:
            reasons.append('exact-copy')
        if other in near:
            reasons.append('near-duplicate')
        reasons.extend(f'shared-code:{c}' for c in sorted(code_hits.get(other, ())))
        reasons.extend(f'shared-entity:{e}' for e in sorted(entity_hits.get(other, ())))
        score = 1.0 if other in exact else round(shared.get(other, 0) / _PROBE, 4)
        out.append({'observation_id': other, 'observed_us': stamps.get(other, 0),
                    'score': score, 'reasons': reasons})
    out.sort(key=lambda d: (-d['score'], -d['observed_us'], d['observation_id']))
    return out[:limit]

"""Append-only audit records and offline point-in-time reads for mainland news references."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from cn_news_status import LOOKBACK_DAYS, MAX_CANDIDATES, NEWS_DB, SOURCES


_SCHEMA = (
    '''CREATE TABLE IF NOT EXISTS history_starts (
        run_id TEXT NOT NULL, source TEXT NOT NULL, started_at TEXT NOT NULL, rule_version TEXT NOT NULL,
        scope TEXT NOT NULL, lookback_days INTEGER NOT NULL, candidate_limit INTEGER NOT NULL,
        PRIMARY KEY(run_id,source))''',
    '''CREATE TABLE IF NOT EXISTS history_candidates (
        run_id TEXT NOT NULL, source TEXT NOT NULL, seen_at TEXT NOT NULL, urls_json TEXT NOT NULL,
        PRIMARY KEY(run_id,source))''',
    '''CREATE TABLE IF NOT EXISTS history_finishes (
        run_id TEXT NOT NULL, source TEXT NOT NULL, checked_at TEXT NOT NULL,
        counts_json TEXT NOT NULL, outcomes_json TEXT NOT NULL, PRIMARY KEY(run_id,source))''',
    '''CREATE TABLE IF NOT EXISTS article_versions (
        id INTEGER PRIMARY KEY, run_id TEXT NOT NULL, source TEXT NOT NULL, url TEXT NOT NULL,
        available_at TEXT NOT NULL, published_at TEXT NOT NULL, precision TEXT NOT NULL,
        attribution TEXT NOT NULL, title TEXT NOT NULL, rights_url TEXT NOT NULL,
        UNIQUE(run_id,source,url))''',
    '''CREATE INDEX IF NOT EXISTS article_versions_by_origin ON article_versions(source,url,id DESC)''',
)


def stamp(at):
    if at.utcoffset() is None:
        raise ValueError('timestamp must include a timezone')
    return at.astimezone(timezone.utc).isoformat(timespec='microseconds')


def start_source(path, run_id, source, started_at, rule_version):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        for sql in _SCHEMA:
            db.execute(sql)
        db.execute('''INSERT INTO history_starts VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id,source) DO NOTHING''', (run_id, source, stamp(started_at), rule_version,
            SOURCES[source].scope, LOOKBACK_DAYS, MAX_CANDIDATES))


def record_candidates(db, run_id, source, urls, seen_at):
    urls_json = json.dumps(list(urls), ensure_ascii=False)
    inserted = db.execute('''INSERT INTO history_candidates VALUES (?, ?, ?, ?)
        ON CONFLICT(run_id,source) DO NOTHING''', (run_id, source, stamp(seen_at), urls_json))
    if not inserted.rowcount:
        saved, = db.execute('SELECT urls_json FROM history_candidates WHERE run_id=? AND source=?',
                            (run_id, source)).fetchone()
        if saved != urls_json:
            raise ValueError('cannot replace the candidate list of a recorded run')


def completed_counts(db, run_id, source):
    found = db.execute('SELECT counts_json FROM history_finishes WHERE run_id=? AND source=?',
                       (run_id, source)).fetchone()
    return json.loads(found[0]) if found else None


def finish_source(db, run_id, source, checked_at, counts, outcomes, rows):
    """Append in the caller's index transaction. An unchanged legacy row still needs a baseline."""
    if completed_counts(db, run_id, source) is not None:
        return
    when = stamp(checked_at)
    snapshot = db.execute('SELECT urls_json FROM history_candidates WHERE run_id=? AND source=?',
                          (run_id, source)).fetchone()
    candidates = json.loads(snapshot[0]) if snapshot else []
    if set(candidates) != set(outcomes) or counts['discovered'] != len(candidates):
        raise ValueError('candidate outcomes do not cover the frozen list')
    if {url for url, (state, _) in outcomes.items() if state == 'verified'} != {r[1] for r in rows}:
        raise ValueError('verified outcomes do not match committed articles')
    for origin, url, *fields in rows:
        if origin != source:
            raise ValueError('article does not belong to this source')
        prior = db.execute('''SELECT published_at,precision,attribution,title,rights_url FROM article_versions
            WHERE source=? AND url=? ORDER BY id DESC LIMIT 1''', (source, url)).fetchone()
        if prior is None or tuple(prior) != tuple(fields):
            db.execute('''INSERT INTO article_versions
                (run_id,source,url,available_at,published_at,precision,attribution,title,rights_url)
                VALUES (?,?,?,?,?,?,?,?,?)''', (run_id, source, url, when, *fields))
    db.execute('INSERT INTO history_finishes VALUES (?,?,?,?,?)',
               (run_id, source, when, json.dumps(counts, ensure_ascii=False), json.dumps(outcomes, ensure_ascii=False)))


def _reader(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    db.execute('BEGIN')
    return db


def _source_history(db, cutoff, run_id=None):
    condition = 'AND run_id=?' if run_id is not None else ''
    params = (cutoff,) + ((run_id,) if run_id is not None else ()) + (cutoff, cutoff)
    records = db.execute(f'''WITH ranked AS (
        SELECT s.*, ROW_NUMBER() OVER (PARTITION BY source ORDER BY started_at DESC,rowid DESC) AS n
        FROM history_starts s WHERE started_at<=? {condition})
        SELECT s.run_id,s.source,s.started_at,s.rule_version,s.scope,s.lookback_days,s.candidate_limit,
               c.seen_at,c.urls_json,f.checked_at,f.counts_json,f.outcomes_json
        FROM ranked s
        LEFT JOIN history_candidates c ON c.run_id=s.run_id AND c.source=s.source AND c.seen_at<=?
        LEFT JOIN history_finishes f ON f.run_id=s.run_id AND f.source=s.source AND f.checked_at<=?
        WHERE s.n=1 ORDER BY s.source''', params)
    sources = {}
    for record in records:
        r = dict(record)
        for key, name in [('urls_json','candidates'), ('outcomes_json','outcomes'), ('counts_json','counts')]:
            value = r.pop(key)
            r[name] = json.loads(value) if value is not None else None
        sources[r['source']] = r
    return sources


def as_of(path, at):
    cutoff = stamp(at)
    with closing(_reader(path)) as db:
        versions = db.execute('''WITH seen AS (
            SELECT run_id,source,url,available_at,published_at,precision,attribution,title,rights_url,
                ROW_NUMBER() OVER (PARTITION BY source,url ORDER BY available_at DESC,id DESC) AS n
            FROM article_versions WHERE available_at<=?)
            SELECT run_id,source,url,available_at,published_at,precision,attribution,title,rights_url
            FROM seen WHERE n=1 ORDER BY source,url''', (cutoff,))
        return {'as_of': cutoff, 'articles': [dict(r) for r in versions], 'sources': _source_history(db, cutoff)}


def read_run(path, run_id, *, at=None):
    with closing(_reader(path)) as db:
        return {'run_id': run_id, 'sources': _source_history(db, stamp(at or datetime.now(timezone.utc)), run_id)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=NEWS_DB)
    parser.add_argument('--as-of', type=datetime.fromisoformat, help='ISO timestamp including timezone')
    parser.add_argument('--run', help='read one run and its candidate outcomes')
    args = parser.parse_args()
    if not args.run and not args.as_of:
        parser.error('supply --run or --as-of')
    try:
        result = read_run(args.db, args.run, at=args.as_of) if args.run else as_of(args.db, args.as_of)
    except (sqlite3.Error, ValueError) as exc:
        parser.exit(1, f'cannot read history: {exc}\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(args.run and not result['sources']))


if __name__ == '__main__':
    raise SystemExit(main())

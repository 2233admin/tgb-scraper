"""Read-only national news freshness; the collector commits receipts with article changes."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

NEWS_DB = Path(__file__).resolve().parent.parent / 'data/news-roll/cn-news-reference.sqlite'
LOOKBACK_DAYS = 7
MAX_CANDIDATES = 24


class SourcePolicy(NamedTuple):
    scope: str
    recheck_minutes: int


SOURCES = {
    'xinhua': SourcePolicy('新华网时政列表', 60),
    'rmrb': SourcePolicy('人民日报最近已出版期的头版及经济、综合、记者调查版', 360),
    'qiushi': SourcePolicy('求是网首页和求是要闻', 60),
}


def record_check(db, source, *, checked_at, discovered, verified, writes, errors):
    """The caller owns the transaction. Never advance last_success_at on partial results."""
    stamp = checked_at.astimezone(timezone.utc).isoformat(timespec='seconds')
    reason = list(errors)
    if not reason and (not discovered or verified != discovered):
        reason.append('no candidates' if not discovered else 'incomplete verification')
    db.execute('''CREATE TABLE IF NOT EXISTS source_checks (
        source TEXT PRIMARY KEY, checked_at TEXT NOT NULL, last_success_at TEXT,
        discovered INTEGER NOT NULL, verified INTEGER NOT NULL, writes INTEGER NOT NULL,
        errors TEXT NOT NULL, latest_published_at TEXT
    )''')
    latest = None
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='articles'").fetchone():
        latest, = db.execute('SELECT MAX(published_at) FROM articles WHERE source=?', (source,)).fetchone()
    db.execute('''INSERT INTO source_checks
        (source, checked_at, last_success_at, discovered, verified, writes, errors, latest_published_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(source) DO UPDATE SET
        checked_at=excluded.checked_at,
        last_success_at=COALESCE(excluded.last_success_at, source_checks.last_success_at),
        discovered=excluded.discovered, verified=excluded.verified, writes=excluded.writes,
        errors=excluded.errors, latest_published_at=excluded.latest_published_at''',
        (source, stamp, None if reason else stamp, discovered, verified, writes, json.dumps(reason), latest))


def _receipts(path):
    if not path.exists():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_checks'").fetchone():
            return {}
        return {row['source']: dict(row) for row in db.execute('''SELECT source, checked_at,
            last_success_at, discovered, verified, writes, errors, latest_published_at FROM source_checks''')}


def news_status(path=NEWS_DB, *, now=None):
    now = now or datetime.now(timezone.utc)
    receipts = _receipts(path)
    sources = {}
    for source, policy in SOURCES.items():
        row = receipts.get(source, {})
        last = row.get('last_success_at')
        due = datetime.fromisoformat(last) + timedelta(minutes=policy.recheck_minutes) if last else None
        errors = json.loads(row['errors']) if row else ['no check recorded']
        status = 'unknown'
        if not errors and due:
            status = 'due' if now >= due else 'verified'
        sources[source] = {
            'status': status, 'scope': policy.scope, 'recheck_minutes': policy.recheck_minutes,
            'checked_at': row.get('checked_at'), 'last_success_at': last,
            'next_check_at': due.isoformat() if due else None,
            'latest_published_at': row.get('latest_published_at'),
            'discovered': row.get('discovered'), 'verified': row.get('verified'),
            'writes': row.get('writes'), 'errors': errors,
        }
    return {'as_of': now.isoformat(timespec='seconds'), 'lookback_days': LOOKBACK_DAYS,
            'max_candidates_per_source': MAX_CANDIDATES, 'sources': sources}


if __name__ == '__main__':
    print(json.dumps(news_status(), ensure_ascii=False, indent=2))

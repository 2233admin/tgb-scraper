"""Durable host-level backpressure for direct news HTTP requests (including redirects)."""
import argparse
from contextlib import closing
from email.utils import parsedate_to_datetime
import json
from pathlib import Path
import sqlite3
import time
import uuid

import httpx

DEFAULT = Path(__file__).resolve().parent.parent / 'data' / 'news-host-policy.sqlite3'
MIN_INTERVAL = 1.0
PROBE_LEASE = 300


def retry_deadline(value, now):
    value = value.strip()
    if value.isascii() and value.isdecimal() and len(value) <= 12:
        return now + int(value)
    try:
        dt = parsedate_to_datetime(value)
        return dt.timestamp() if dt.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


class Deferred(httpx.RequestError):
    def __init__(self, host, reason, retry_at):
        super().__init__(f'{host}: {reason}')
        self.host, self.reason, self.retry_at = host, reason, retry_at


class HostPolicy:
    def __init__(self, path=DEFAULT, *, clock=time.time, sleep=time.sleep):
        self.path = Path(path)
        self.clock, self.sleep = clock, sleep
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._db()) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS host_policy (
                host TEXT PRIMARY KEY, next_send REAL NOT NULL DEFAULT 0, retry_at REAL NOT NULL DEFAULT 0,
                review INTEGER NOT NULL DEFAULT 0, strikes INTEGER NOT NULL DEFAULT 0,
                probe TEXT, reason TEXT, deferrals INTEGER NOT NULL DEFAULT 0)''')
            db.execute('''CREATE TABLE IF NOT EXISTS legacy_review (
                source TEXT PRIMARY KEY, evidence_at REAL NOT NULL, reviewed INTEGER NOT NULL DEFAULT 0)''')

    def _db(self):
        return sqlite3.connect(self.path, timeout=10)

    def hooks(self):
        return {'request':[self.before], 'response':[self.after]}

    def before(self, request):
        host = request.url.host.lower().rstrip('.')
        while True:
            deferred = None
            with closing(self._db()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                db.execute('INSERT OR IGNORE INTO host_policy(host) VALUES (?)',(host,))
                now = self.clock()
                slot, until, review, strikes, reason = db.execute(
                    'SELECT next_send,retry_at,review,strikes,reason FROM host_policy WHERE host=?',(host,)).fetchone()
                if review or until > now:
                    deferred = Deferred(host, 'permission review' if review else reason or 'cooldown', None if review else until)
                    db.execute('UPDATE host_policy SET deferrals=deferrals+1 WHERE host=?',(host,))
                elif slot <= now:
                    token = uuid.uuid4().hex if until else None
                    request.extensions['news_policy_probe'] = token
                    db.execute('UPDATE host_policy SET next_send=?,retry_at=?,probe=? WHERE host=?',
                               (now+MIN_INTERVAL*2**min(strikes,4), now+PROBE_LEASE if token else 0, token,host))
                    return
            if deferred:
                raise deferred
            self.sleep(slot-now)

    def after(self, response):
        host = response.request.url.host.lower().rstrip('.')
        status = response.status_code
        token = response.request.extensions.get('news_policy_probe')
        if status not in (401,403,429,503) and not token:
            return
        with closing(self._db()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            now = self.clock()
            strikes, deadline, probe = db.execute('SELECT strikes,retry_at,probe FROM host_policy WHERE host=?',(host,)).fetchone()
            if status in (401,403):
                db.execute('UPDATE host_policy SET review=1,reason=?,probe=NULL WHERE host=?',(f'HTTP {status}',host))
                response.extensions['news_access_hold'] = True
                return
            advertised = retry_deadline(response.headers.get('Retry-After',''), now)
            if status == 429 or (status==503 and advertised is not None and advertised>now):
                fallback = min(86400, 900 * 2**min(strikes,7))
                until = max(advertised or 0, now + (1 if advertised and advertised>now else fallback),
                            0 if token and token==probe else deadline)
                db.execute('UPDATE host_policy SET strikes=strikes+1,retry_at=?,probe=NULL,reason=? WHERE host=?',
                           (until,f'HTTP {status}',host))
                response.extensions['news_retry_at'] = until
            elif token and probe==token and 200<=status<400:
                db.execute('UPDATE host_policy SET retry_at=0,strikes=0,probe=NULL,reason=NULL WHERE host=? AND review=0',(host,))

    def legacy_blocked(self, source, evidence_at):
        # A legacy receipt has no response hostname. Do not invent one from its initial URL.
        with closing(self._db()) as db, db:
            db.execute('''INSERT INTO legacy_review(source,evidence_at) VALUES (?,?) ON CONFLICT(source)
                DO UPDATE SET evidence_at=excluded.evidence_at,reviewed=0 WHERE evidence_at<excluded.evidence_at''',
                       (source,evidence_at))
            return not db.execute('SELECT reviewed FROM legacy_review WHERE source=?',(source,)).fetchone()[0]

    def release_reviewed(self, key):
        with closing(self._db()) as db, db:
            if key.startswith('news:'):
                return db.execute('UPDATE legacy_review SET reviewed=1 WHERE source=? AND reviewed=0',(key,)).rowcount
            return db.execute('UPDATE host_policy SET review=0 WHERE host=? AND review=1',(key.lower().rstrip('.'),)).rowcount


if __name__ == '__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--release-reviewed',metavar='HOST_OR_NEWS_ID',help='only after verifying access permission')
    args=ap.parse_args()
    gate=HostPolicy()
    if args.release_reviewed:
        print('released',gate.release_reviewed(args.release_reviewed))
    else:
        with closing(gate._db()) as db:
            db.row_factory=sqlite3.Row
            print(json.dumps({'hosts':[dict(r) for r in db.execute('SELECT host,review,retry_at,reason,deferrals FROM host_policy WHERE review OR retry_at>0')],
                'legacy_sources':[r[0] for r in db.execute('SELECT source FROM legacy_review WHERE reviewed=0')]},ensure_ascii=False))

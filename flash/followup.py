"""A capped follow-up round for newly committed Jin10 items. No historic backlog scan."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from flash.filing import CLASSIFIER_VERSION, FILING_RULE, filing_issuer


LIMIT = 2
RULE = 'jin10-public-source/1'


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds')


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def record_poll(db, run_id, argv, *, outcome, parsed=None, checked=None, hits=None, queued=None, part=None, reason=None):
    """Persist the selection decision, not a claim that downstream requests succeeded."""
    db.execute('''CREATE TABLE IF NOT EXISTS jin10_poll_receipts (
        run_id TEXT PRIMARY KEY, recorded_at TEXT NOT NULL, classifier TEXT NOT NULL, argv TEXT NOT NULL,
        outcome TEXT NOT NULL, parsed INTEGER, checked INTEGER, hits INTEGER, queued INTEGER,
        part TEXT, reason TEXT)''')
    db.execute('''INSERT INTO jin10_poll_receipts
        (run_id,recorded_at,classifier,argv,outcome,parsed,checked,hits,queued,part,reason)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)''', (run_id, _now(), CLASSIFIER_VERSION, _json(argv), outcome,
        parsed, checked, hits, queued, part, reason))


def freeze_seed(row):
    return {**{k: row.get(k) for k in ('code', 'url', 'title', 'text', 'published_at', 'first_seen_at')},
            'source': row['board']}


def enqueue(db, run_id, part, rows):
    """Caller owns the transaction that inserted these exact rows' seen keys."""
    db.execute('''CREATE TABLE IF NOT EXISTS flash_followups (
        source TEXT NOT NULL, code TEXT NOT NULL, version TEXT NOT NULL, rule TEXT NOT NULL,
        run_id TEXT NOT NULL, part TEXT NOT NULL, seed TEXT NOT NULL, created_at TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('queued','claimed','finished','stopped')),
        claimed_at TEXT, finished_at TEXT, receipt TEXT,
        PRIMARY KEY(source, code, version, rule))''')
    db.execute('CREATE INDEX IF NOT EXISTS flash_followups_run ON flash_followups(run_id, state)')
    # Keep source order inside a priority class. Never fill the budget from old parts.
    def priority(row):
        if filing_issuer(row):
            return 0
        if '央视' in (row.get('text') or ''):
            return 1
        return 2 if not row.get('title') or not row.get('text') else 3

    queued = 0
    for rank, row in sorted(((priority(r), r) for r in rows), key=lambda entry: entry[0]):
        if queued == LIMIT and rank != 0:
            break
        seed = freeze_seed(row)
        payload = _json(seed)
        digest = hashlib.sha256(payload.encode('utf-8')).hexdigest()
        rule = FILING_RULE if rank == 0 else RULE
        if queued == LIMIT:
            db.execute('''INSERT OR IGNORE INTO flash_followups(source,code,version,rule,run_id,part,seed,created_at,state,finished_at,receipt)
                VALUES (?,?,?,?,?,?,?,?,'stopped',?,?)''', (seed['source'],seed['code'],digest,rule,run_id,str(part),payload,
                _now(),_now(),_json(dict(outcome='not_attempted',reason='round task limit',steps=[]))))
            continue
        queued += db.execute('''INSERT INTO flash_followups(source,code,version,rule,run_id,part,seed,created_at,state)
            VALUES (?,?,?,?,?,?,?,?,'queued') ON CONFLICT(source,code,version,rule) DO NOTHING''',
            (seed['source'], seed['code'], digest, rule, run_id, str(part), payload, _now())).rowcount
    return queued


def drain(db, run_id, client, *, artifact_root=None):
    """Inspect only this run. An interrupted claim stays visible and is never silently retried."""
    from flash.source_lookup import inspect_seed
    receipts = []
    tasks = db.execute("SELECT rowid,seed,rule FROM flash_followups WHERE run_id=? AND state='queued' ORDER BY rowid LIMIT ?",
                       (run_id, LIMIT)).fetchall()
    stop = False
    for key, payload, rule in tasks:
        seed = json.loads(payload)
        with db:
            if not db.execute("UPDATE flash_followups SET state='claimed',claimed_at=? WHERE rowid=? AND state='queued'",
                              (_now(), key)).rowcount:
                continue
        if stop:
            result = dict(outcome='not_attempted', reason='previous request stopped the round', steps=[])
        else:
            try:
                if rule == FILING_RULE:
                    from flash.filing import inspect_filing
                    result = inspect_filing(client, seed, root=artifact_root or Path(__file__).parent.parent/'data/ops/filing-objects')
                elif rule == RULE:
                    result = inspect_seed(client, seed)
                else:
                    result = dict(outcome='unknown', reason='unrecognized stored rule', steps=[])
            except Exception as exc:
                result = dict(outcome='error', reason=f'{type(exc).__name__}: {str(exc)[:200]}', steps=[], stop_batch=True)
        with db:
            db.execute('UPDATE flash_followups SET state=?,finished_at=?,receipt=? WHERE rowid=?',
                       ('stopped' if stop else 'finished', _now(), _json(result), key))
        stop = stop or bool(result.get('stop_batch'))
        receipts.append({'code': seed['code'], 'url': seed['url'], 'rule': rule, 'outcome': result['outcome'],
                         'steps': len(result['steps']), 'reason': result.get('reason')})
    return receipts

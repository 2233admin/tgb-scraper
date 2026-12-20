"""Run a finite history request; the unit of evidence is a source on a date, never 'a complete day'."""
import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import time
from nmd_runtime.history_evidence import STAGE, validate

import httpx

from nmd_runtime.acquisition_cache import capture, replay
from newsroom.host_policy import Deferred

ROOT = Path(__file__).resolve().parent.parent
PLAN = ROOT/'config/history/history_2018_2026.json'
DB = ROOT/'data/ops/mainland-history/job.sqlite3'
DAY = timedelta(days=1)
MAX_ATTEMPTS = 3
AUTH_COOLDOWN = 86400
STALE_ACTIVE = timedelta(hours=2)


def ordered_days(since, pivot, through):
    if not since <= pivot <= through:
        raise ValueError('plan requires since <= backward_from <= through')
    for n in range((pivot-since).days+1):
        yield pivot - n*DAY
    for n in range(1,(through-pivot).days+1):
        yield pivot + n*DAY


def setup(db, dates, sources, windows=None):
    spec = [list(map(str,dates)),list(sources),STAGE]
    ranges = {}
    if windows:
        if not isinstance(windows,dict) or windows.keys()-sources.keys(): raise ValueError('unknown window source')
        for source, pair in windows.items():
            lo,hi = map(date.fromisoformat,pair)
            if not dates[0]<=lo<=hi<=dates[2]: raise ValueError('source window outside plan')
            ranges[source]=(lo,hi)
        spec.append(windows)
    plan = json.dumps(spec,sort_keys=True)
    calendars = {s: set(fn.reviewed_dates) for s,fn in sources.items() if hasattr(fn,'reviewed_dates')} if isinstance(sources,dict) else {}
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS plan (id INTEGER PRIMARY KEY CHECK(id=1), spec TEXT NOT NULL)')
        db.execute('INSERT OR IGNORE INTO plan VALUES(1,?)',(plan,))
        if db.execute('SELECT spec FROM plan').fetchone()[0] != plan:
            raise ValueError('plan mismatch: use original plan or a separate job database')
        db.execute('''CREATE TABLE IF NOT EXISTS units(rank INTEGER PRIMARY KEY,source TEXT NOT NULL,day TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'pending', batch TEXT,n INTEGER NOT NULL DEFAULT 0,reason TEXT,
            attempts INTEGER NOT NULL DEFAULT 0,updated TEXT, UNIQUE(source,day))''')
        db.execute('CREATE INDEX IF NOT EXISTS units_state ON units(state,rank)')
        db.execute('CREATE TABLE IF NOT EXISTS holds(source TEXT PRIMARY KEY,until REAL,reason TEXT NOT NULL)')
        db.execute('''CREATE TABLE IF NOT EXISTS unit_events(rank INTEGER NOT NULL,source TEXT NOT NULL,day TEXT NOT NULL,
            reason TEXT NOT NULL,at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        db.execute('CREATE INDEX IF NOT EXISTS unit_events_rank ON unit_events(rank)')
        db.execute('UPDATE holds SET until=? WHERE until IS NULL',(time.time()+AUTH_COOLDOWN,))
        if calendars or not db.execute('SELECT 1 FROM units LIMIT 1').fetchone():
            db.executemany('INSERT OR IGNORE INTO units(source,day) VALUES(?,?)',((s,str(d)) for d in ordered_days(*dates) for s in sources
                if (s not in ranges or ranges[s][0]<=d<=ranges[s][1]) and (s not in calendars or str(d) in calendars[s])))



def receipt(path, db, source, day, fetch, client, previous):
    # Reconcile the crash gap between raw acquisition and the unit checkpoint.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='batches'").fetchone():
        saved = db.execute('''SELECT id FROM batches WHERE source=? AND stage=? AND scope=?
            AND rowid>coalesce((SELECT rowid FROM batches WHERE id=?),0) AND outcome IN ('captured','empty')
            ORDER BY rowid DESC LIMIT 1''',('job:'+source,STAGE,day,previous)).fetchone()
    else:
        saved = None
    if saved:
        batch = saved[0]
    else:
        rows = validate(fetch(client,date.fromisoformat(day)),day)
        batch = capture(path,'job:'+source,rows,stage=STAGE,scope=day)
    record = replay(path,batch)
    if (record['source'],record['stage'],record['scope']) != ('job:'+source,STAGE,day):
        raise ValueError('receipt scope mismatch')
    rows = validate(record['rows'],day)
    return batch,len(rows)


def problem(exc):
    if isinstance(exc,httpx.HTTPStatusError):
        code = exc.response.status_code
        reason = f'HTTP {code} {exc.request.url.host}'
        if code in (401,403,412): return reason,time.time()+AUTH_COOLDOWN
        return reason,exc.response.extensions.get('news_retry_at',time.time()+300)
    if isinstance(exc,Deferred): return f'{exc.host}: {exc.reason}',exc.retry_at
    if isinstance(exc,PermissionError): return str(exc)[:200],time.time()+AUTH_COOLDOWN
    if isinstance(exc,(ValueError,RuntimeError)): return f'{type(exc).__name__}: {exc}'[:280],time.time()+180
    return type(exc).__name__,time.time()+300


def run(path, dates, lanes, client, *, max_units=None, retry_gaps=False, wait_for_sources=False, windows=None):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    if not lanes or max_units is not None and max_units<1: raise ValueError('empty plan or invalid limit')
    with closing(sqlite3.connect(str(path)+'.lock',timeout=0)) as lock, closing(sqlite3.connect(path,timeout=30)) as db:
        lock.execute('BEGIN IMMEDIATE')
        setup(db,dates,lanes,windows)
        with db:
            if retry_gaps:
                db.execute("DELETE FROM holds WHERE source IN (SELECT source FROM units WHERE state IN ('error','empty_unknown'))")  # Scoped to retried sources; transport permission is still enforced by HostPolicy.
                db.execute("UPDATE units SET state='pending',attempts=0 WHERE state IN ('error','empty_unknown')")
            db.execute("UPDATE units SET state='pending' WHERE state='active'")
        steps=0
        while max_units is None or steps<max_units:
            unit = db.execute('''SELECT rank,u.source,day,batch FROM units u LEFT JOIN holds h ON u.source=h.source
                WHERE (state='pending' OR (state='error' AND attempts<? AND h.until IS NOT NULL) OR (state='active' AND attempts<? AND updated<?))
                AND (h.source IS NULL OR h.until<=?) ORDER BY rank LIMIT 1''',(MAX_ATTEMPTS,MAX_ATTEMPTS,(datetime.now(timezone.utc)-STALE_ACTIVE).strftime('%Y-%m-%d %H:%M:%S'),time.time())).fetchone()
            if not unit:
                cooldown=db.execute("SELECT min(until) FROM holds h WHERE EXISTS (SELECT 1 FROM units u WHERE u.source=h.source AND (state='pending' OR (state='error' AND attempts<?)))",(MAX_ATTEMPTS,)).fetchone()[0]
                if wait_for_sources and cooldown is not None and cooldown>time.time():
                    time.sleep(min(60,max(0,cooldown-time.time()))); continue
                break
            rank,source,day,previous = unit
            with db:
                db.execute("UPDATE units SET state='active',attempts=attempts+1,updated=CURRENT_TIMESTAMP WHERE rank=?",(rank,))
            try:
                batch,n = receipt(path,db,source,day,lanes[source],client,previous)
            except (ValueError,httpx.HTTPError,PermissionError,RuntimeError,KeyError,TypeError) as exc:
                reason,until = problem(exc)
                with db:
                    db.execute('INSERT OR REPLACE INTO holds VALUES(?,?,?)',(source,until,reason))
                    db.execute("UPDATE units SET state='error',reason=?,updated=CURRENT_TIMESTAMP WHERE rank=?",(reason,rank))
                    db.execute('INSERT INTO unit_events(rank,source,day,reason) VALUES(?,?,?,?)',(rank,source,day,reason))
                state,n='error',0
            else:
                state='captured' if n else 'empty'
                with db:
                    db.execute('DELETE FROM holds WHERE source=?',(source,))
                    db.execute('UPDATE units SET state=?,batch=?,n=?,reason=NULL,updated=CURRENT_TIMESTAMP WHERE rank=?',(state,batch,n,rank))
            print(json.dumps(dict(source=source,day=day,state=state,rows=n),ensure_ascii=False),flush=True)
            steps+=1


def report(path):
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        dates,sources,_,*windows = json.loads(db.execute('SELECT spec FROM plan').fetchone()[0]); lanes={}
        for source in sources:
            by_state=dict(db.execute('SELECT state,count(*) FROM units WHERE source=? GROUP BY state',(source,)))
            last=db.execute("SELECT day,state,n,batch FROM units WHERE source=? AND state IN ('captured','empty','empty_unknown') ORDER BY rank DESC LIMIT 1",(source,)).fetchone()
            problem_row=db.execute('SELECT day,reason FROM units WHERE source=? AND reason IS NOT NULL ORDER BY updated DESC,rank DESC LIMIT 1',(source,)).fetchone()
            hold=db.execute('SELECT until,reason FROM holds WHERE source=?',(source,)).fetchone()
            lanes[source]=dict(states=by_state,rows=db.execute('SELECT sum(n) FROM units WHERE source=?',(source,)).fetchone()[0],last=dict(last) if last else None,last_problem=dict(problem_row) if problem_row else None,hold=dict(hold) if hold else None)
        return dict(dates=dates,source_windows=windows[0] if windows else {},lanes=lanes)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('action',choices=['run','status']);p.add_argument('--plan',type=Path,default=PLAN);p.add_argument('--db',type=Path,default=DB)
    p.add_argument('--max-units',type=int);p.add_argument('--retry-gaps',action='store_true');args=p.parse_args()
    if args.action=='run':
        from history.sources import registry, client_for_job
        cfg=json.loads(args.plan.read_text(encoding='utf-8')); dates=tuple(date.fromisoformat(cfg[k]) for k in ('since','backward_from','through')); sources=cfg['sources']
        if dates[2]>datetime.now(timezone(timedelta(hours=8))).date() or not sources or len(set(sources))!=len(sources): p.error('invalid scope')
        available=registry(); lanes={s:available[s] for s in sources}
        with client_for_job() as client: run(args.db,dates,lanes,client,max_units=args.max_units,retry_gaps=args.retry_gaps,
                                             wait_for_sources=args.max_units is None,windows=cfg.get('source_windows'))
    result=report(args.db); print(json.dumps(result,ensure_ascii=False,indent=2));return 0


if __name__=='__main__':
    raise SystemExit(main())

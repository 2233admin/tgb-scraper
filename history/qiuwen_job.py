"""Read reviewed community-periodical editions on their web publication dates, then freeze a licensed text package."""
from contextlib import closing
from datetime import date
import json
import sqlite3

from nmd_runtime.acquisition_cache import capture, replay

from history.job import ROOT, run, report
from history.sources import client_for_job
from history.local_search_archives import _history
from newsroom.decision import _json_line, _sha, _publish

REL = 'ops/history-qiuwen/job.sqlite3'
LANE = 'qiuwen-domestic'


def edition_records(data, client, *, months=None):
    from history.qiuwen import EDITION_MONTHS, edition, edition_keys, reviewed_edition_row
    path = data/REL; stage = 'reviewed_issue_month_v1'; source = 'periodical:qiuwen'
    with closing(sqlite3.connect(str(path)+'.lock',timeout=0)) as lock, closing(sqlite3.connect(path)) as db:
        lock.execute('BEGIN IMMEDIATE')
        for month in sorted(EDITION_MONTHS if months is None else months):
            if month not in EDITION_MONTHS: raise ValueError('unreviewed edition month')
            wanted = edition_keys(month)
            seen = set()
            def checked_batch(batch):
                rec = replay(path,batch)
                if (rec['source'],rec['scope'],rec['stage'],rec['outcome']) != (source,month,stage,'captured'):
                    raise ValueError('wrong monthly receipt')
                for ordinal,r in enumerate(rec['rows']):
                    if not reviewed_edition_row(r) or r.get('edition_month')!=month or r['key'] not in wanted:
                        raise ValueError('monthly edition identity mismatch')
                    if r['key'] in seen:
                        raise ValueError('duplicate monthly story in saved receipts')
                    seen.add(r['key'])
                    yield r, f'{REL}#batch={batch}&ordinal={ordinal}', rec['captured_at']
            saved = db.execute('SELECT id FROM batches WHERE source=? AND stage=? AND scope=? AND outcome=? ORDER BY rowid',
                               (source,stage,month,'captured')).fetchall()
            for batch, in saved:
                yield from checked_batch(batch)
            missing = wanted - seen
            if missing:
                rows = edition(client,month,keys=missing)
                if (len(rows)!=len(missing) or not all(reviewed_edition_row(r) and r.get('edition_month')==month for r in rows)
                        or {r['key'] for r in rows}!=missing):
                    raise ValueError('incomplete or unreviewed monthly addition')
                yield from checked_batch(capture(path,source,rows,stage=stage,scope=month))


def package(data, editions=(), *, expected_keys=None):
    from history.qiuwen import reviewed_row, reviewed_edition_row
    lines = []
    seen = set()
    def add(r,loc,at):
        if r['key'] in seen: raise ValueError('duplicate reviewed periodical key: '+r['key'])
        seen.add(r['key'])
        fields = ('key','source','publisher','author','date','published_at','edition_month','url','index_url','revision',
                  'revision_url','text_sha256','material','body_complete','license','license_url','rights_url','rights_scope',
                  'use_status','changes','attribution','evidence_basis')
        origin = {k:r[k] for k in fields if k in r}
        lines.append(_json_line(dict(input={'title':r['title'],'text':r['text']},material=r['material'],
                                     use='local_training_only',origin=origin|dict(locator=loc,captured_at=at))))
    for source, loc, obs in _history(data/REL, REL):
        r = obs['raw']
        if source != 'job:'+LANE or not reviewed_row(r):
            raise ValueError('unreviewed periodical text')
        add(r,loc,obs['captured_at'])
    for r,loc,at in editions:
        if not reviewed_edition_row(r):
            raise ValueError('unreviewed monthly edition')
        add(r,loc,at)
    if expected_keys is not None and seen != expected_keys:
        raise ValueError(f'missing reviewed periodical keys or unexpected receipts: {sorted(seen ^ expected_keys)}')
    if not lines: raise ValueError('no reviewed texts captured')
    raw = b''.join(sorted(lines)); digest = _sha(raw)
    path = (data/REL).parent/'private-training'/f'qiuwen-by-sa-{digest}.jsonl'
    _publish(path,raw)
    return dict(group='qiuwen-by-sa',path=path.relative_to(data).as_posix(),rows=len(lines),sha256=digest)


if __name__=='__main__':
    from history.qiuwen import DATES, fetch
    cfg = json.loads((ROOT/'config/history/history_domestic.json').read_text(encoding='utf-8'))
    dates = tuple(date.fromisoformat(cfg[k]) for k in ('since','backward_from','through'))
    data = ROOT/'data'; db = data/REL; fetch.reviewed_dates = DATES
    with client_for_job() as client: run(db,dates,{LANE:fetch},client)
    state = report(db); print(json.dumps(state,ensure_ascii=False))
    if state['lanes'][LANE]['states'] != {'captured': len(DATES)}:
        raise SystemExit('missing reviewed publication: incomplete package not released')
    with client_for_job() as client:
        print(json.dumps(package(data,edition_records(data,client)), ensure_ascii=False))

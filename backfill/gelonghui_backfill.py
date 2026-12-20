"""Fill the older part of a Gelonghui live list window, without changing its live receipt."""
import argparse
import hashlib
import json
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx

from nmd_runtime.acquisition_cache import replay
from jin10.backfill import ingest, live_ids
from newsroom.host_policy import HostPolicy

SOURCE = 'news:cn-gelonghui-live'
MAX_PAGES = 8


def recover(data, db, src, before, after, *, client, manifest=None):
    previous, current = live_ids(before, SOURCE), live_ids(after, SOURCE)
    if previous & current:
        return None
    lo, hi = [datetime.fromisoformat(b['captured_at']) for b in (before, after)]
    if lo.utcoffset() is None or hi.utcoffset() is None or lo >= hi:
        raise ValueError('invalid window')
    cursor = int(after['rows'][-1]['_origin_key'][3:])
    work = data/'ops/glh-backfill'/after['id']/uuid4().hex
    work.mkdir(parents=True)
    report = dict(source=SOURCE, previous=before['id'], closing=after['id'], start=lo.isoformat(), end=hi.isoformat(),
                  mode='directed' if manifest else 'automatic', pages=[], completeness='unknown')
    items, evidence = {}, {}
    try:
        if manifest and (manifest['start'], manifest['end']) != (before['captured_at'],after['captured_at']):
            raise ValueError('manifest window mismatch')
        upper = datetime.fromisoformat(after['rows'][-1]['published_at']).timestamp()
        for page_no in range(1,MAX_PAGES+1):
            url = httpx.URL(src['config']['url']).copy_merge_params(dict(category='all',liveId=cursor,limit=15,timestamp=time.time_ns()//1000000))
            page = dict(cursor=cursor,url=str(url))
            report['pages'].append(page)
            response = client.get(url,headers=src['config']['headers'],timeout=10,follow_redirects=False)
            page['http_status'] = response.status_code
            response.raise_for_status()
            at = datetime.now(timezone.utc).isoformat()
            raw = response.content
            path = work/f'page-{page_no}.json'
            path.write_bytes(raw)
            ref = path.relative_to(data).as_posix()
            page.update(received_at=at, file=ref, sha256=hashlib.sha256(raw).hexdigest())
            payload = json.loads(raw)
            rows = payload.get('result')
            if payload.get('statusCode')!=200 or not isinstance(rows,list) or not rows:
                raise ValueError('unsuccessful or empty page')
            for r in rows:
                uid, stamp = r['id'], r['createTimestamp']
                if type(uid) is not int or not 0 < uid < cursor or type(stamp) is not int or not 0 < stamp <= upper:
                    raise ValueError('invalid exclusive ID cursor or source clock order')
                cursor, upper = uid, stamp
                k = str(uid)
                if k in previous:
                    report.setdefault('previous_anchor', k)
                elif stamp <= lo.timestamp() and 'previous_anchor' not in report:
                    report.setdefault('outside_window_before_anchor', []).append(k)
                if lo.timestamp() < stamp <= hi.timestamp() and k not in previous and k not in current:
                    if not str(r.get('content') or r.get('title') or '').strip():
                        raise ValueError('history row has no news content: '+k)
                    items[k] = r
                    evidence[k] = (ref,at)
            if upper <= lo.timestamp():
                if 'previous_anchor' not in report:
                    raise ValueError('crossed window start without a previous live ID')
                report['stop'] = 'crossed_start'
                break
        else:
            raise ValueError('history page budget reached')
        if manifest:
            expected = {r['id']:datetime.fromisoformat(r['published_at']).timestamp() for r in manifest['history_only']}
            if set(expected)!=items.keys() or any(items[k]['createTimestamp']!=t for k,t in expected.items()):
                raise ValueError('fetched identities or clocks differ from audited history')
            report.update(identity_known_by=manifest['checked_at'], live_only_at_audit=manifest['live_only'])
        missing = sorted(items)
        report['history_only'] = missing
        report.update(ingest(data,db,src,items,missing,after['id'],evidence,False,identity_known_by=report.get('identity_known_by')), status='reconciled')
    except Exception as exc:
        report.update(status='incomplete', reason=f'{type(exc).__name__}: {exc}')
    report.update(recorded_at=datetime.now(timezone.utc).isoformat(), receipt=(work/'receipt.json').relative_to(data).as_posix())
    tmp=work/'receipt.tmp'
    tmp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    tmp.replace(work/'receipt.json')
    return report


if __name__ == '__main__':
    from news import ROOT, open_state
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reconciliation',type=Path)
    args=parser.parse_args()
    doc=json.loads(args.reconciliation.read_bytes())
    data=ROOT/'data'
    batches=[replay(data/'acquisition-cache.sqlite3',doc[k]) for k in ('previous_batch','closing_batch')]
    src=next(s for s in json.loads((ROOT/'sources.json').read_bytes())['sources'] if 'news:'+s['id']==SOURCE)
    gate=HostPolicy(data/'news-host-policy.sqlite3')
    with closing(open_state(data/'state.db')) as db, httpx.Client(event_hooks=gate.hooks()) as client:
        result=recover(data,db,src,*batches,client=client,manifest=doc)
    print(json.dumps(result,ensure_ascii=False))
    raise SystemExit(0 if result and result['status']=='reconciled' else 1)

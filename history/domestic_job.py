"""Run reviewed domestic acquisitions, then freeze a private local-only training snapshot by month."""
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from hashlib import sha256
import json

from history.job import ROOT, run, report
from history.sources import client_for_job, registry
from history.local_search_archives import _history
from newsroom.decision import _json_line, _publish

REL='ops/history-domestic/job.sqlite3'
PLAN=ROOT/'config/history/history_domestic.json'


def freeze(data, since, through, *, expected_keys=None):
    from history.openeuler import reviewed_row
    months = {}
    for year in range(since.year, through.year+1):
        for month in range(1,13):
            name=f'{year:04}-{month:02}'
            if str(since)[:7]<=name<=str(through)[:7]: months[name]=Counter()
    parts=defaultdict(list); unique=set()
    seen = set()
    for source,loc,obs in _history(data/REL,REL):
        r=obs['raw']; day=r['date']; month=day[:7]
        if not str(since)<=day<=str(through): continue
        if source!='job:openeuler-domestic' or not reviewed_row(r): raise ValueError('unreviewed domestic article')
        if not (r.get('body_complete') is True and r.get('material')=='full_text' and r.get('use_status')=='publisher_ai_training_authorized'):
            raise ValueError('ineligible domestic text')
        if r['key'] in seen: raise ValueError('duplicate reviewed openEuler key: '+r['key'])
        seen.add(r['key'])
        key=sha256(_json_line([r['title'],r['text']])).hexdigest()
        if key in unique:
            if expected_keys is not None:
                raise ValueError('ambiguous repeated domestic body: '+r['key'])
            continue
        unique.add(key)
        group='share-alike' if 'by-sa' in str(r.get('license_url','')).lower() else 'publisher-local'
        origin={k:r[k] for k in ('url','attribution','date','policy_url','policy_sha256','rights_scope','use_status','text_sha256','changes','license','license_url') if k in r}
        parts[group].append(_json_line(dict(input=dict(title=r['title'],text=r['text']),origin=origin|dict(locator=loc,captured_at=obs['captured_at']),use='local_training_only')))
        months[month][group]+=1
    if expected_keys is not None and seen != expected_keys:
        raise ValueError(f'missing reviewed openEuler keys or unexpected receipts: {sorted(seen ^ expected_keys)}')
    out=data/Path(REL).parent/'private-training'; packages={}
    for group,lines in parts.items():
        raw=b''.join(sorted(lines));digest=sha256(raw).hexdigest(); path=out/f'{group}-{digest}.jsonl';_publish(path,raw)
        packages[group]=dict(path=path.name,sha256=digest,rows=len(lines))
    receipt=dict(scope='Only reviewed openEuler texts. An empty month means no admitted sample, not no published news.',months=months,packages=packages)
    raw=_json_line(receipt); path=out/f'months-{sha256(raw).hexdigest()}.json';_publish(path,raw)
    return dict(samples=len(unique),covered_months=sum(bool(c) for c in months.values()),path=str(path),packages=packages)


def main():
    from history.openeuler import catalog
    cfg=json.loads(PLAN.read_text(encoding='utf8')); dates=tuple(date.fromisoformat(cfg[k]) for k in ('since','backward_from','through'))
    data=ROOT/'data'; path=data/REL; available=registry(); lanes={s:available[s] for s in cfg['sources']}
    if dates[-1]>date.today(): raise ValueError('future domestic cutoff')
    with client_for_job() as client:
        candidates=catalog(client);raw=_json_line(candidates);_publish(path.parent/f'review-queue-{sha256(raw).hexdigest()}.json',raw)
        run(path,dates,lanes,client,wait_for_sources=True)
    print(json.dumps({'job':report(path),'export':freeze(data,dates[0],dates[-1])},ensure_ascii=False))


if __name__=='__main__': main()

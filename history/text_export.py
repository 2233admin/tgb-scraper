"""Export reviewed, attributed Chinese news text only, not all backfill observations."""
import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from history.local_search_archives import _history
from newsroom.decision import _json_line, _publish
from history.wikinews_archive import iter_wikinews

ROOT = Path(__file__).resolve().parent.parent/'data'
SUPPLEMENT = 'ops/history-supplement/job.sqlite3'


def export(data, since, through, output):
    if since > through: raise ValueError('reversed date range')
    found, counts = {}, Counter()
    def keep(title, text, kind, day, origin):
        if not since <= date.fromisoformat(day) <= through: return
        key = sha256(_json_line([title,text,kind])).hexdigest()
        if kind != 'full_text': key = sha256(_json_line([key,origin['locator']])).hexdigest()
        sample=found.setdefault(key,dict(input=dict(title=title,text=text),material=kind,content_id=key,origins=[]))
        sample['origins'].append({'edition_day':day,**origin}); counts[kind]+=1
    for source,loc,r in iter_wikinews(data):
        keep(r['title'],r['text'],r['material'],r['published_at'],dict(source=source,locator=loc,url=r['url'],
             revision=r['revision'],license=r['use_status'],rights_url=r['rights_url'],attribution=r['attribution']))
    if (data/SUPPLEMENT).is_file():
        for source,loc,row in _history(data/SUPPLEMENT,SUPPLEMENT):
            if source!='job:globalvoices-china': continue
            r=row['raw']; kind=r.get('material')
            if not (kind in ('excerpt','full_text') and (kind=='full_text') is r.get('body_complete') and
                    r.get('use_status')=='CC-BY-3.0' and r.get('rights_url')=='https://creativecommons.org/licenses/by/3.0/'
                    and r.get('rights_scope')=='Retained editorial text only' and r.get('attribution') and r.get('text') and r.get('changes')):
                raise ValueError('unverified Global Voices text')
            keep(r['title'],r['text'],kind,r['date'],dict(source=source,locator=loc,url=r['url'],license=r['use_status'],
                 rights_url=r['rights_url'],attribution=r['attribution'],changes=r['changes'],modified_at=r.get('modified_at_raw'),
                 captured_at=row['captured_at'],original_url=r['original_url']))
    wire_db = 'ops/history-newswire/job.sqlite3'
    if (data/wire_db).is_file():
        from history.voa_original import URL, DIGEST
        for source,loc,row in _history(data/wire_db,wire_db):
            if source != 'job:voa-original': continue
            r=row['raw']
            if not (r['url']==URL and r['body_complete'] is True and sha256(r['text'].encode()).hexdigest()==DIGEST
                    and r['use_status']=='VOA-produced text only' and r['rights_url']=='https://www.voanews.com/p/5338.html'
                    and r['attribution'] and r['material']=='full_text'):
                raise ValueError('unreviewed VOA content')
            keep(r['title'],r['text'],'full_text',r['date'],dict(source=source,locator=loc,url=URL,revision=DIGEST,
                 license=r['use_status'],rights_url=r['rights_url'],attribution=r['attribution'],
                 modified_at=r['modified_at_raw'],captured_at=row['captured_at']))
    payload=b''.join(_json_line(found[k]) for k in sorted(found)); _publish(output,payload)
    return dict(samples=len(found),observations_by_material=dict(counts),sha256=sha256(payload).hexdigest(),output=str(output))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--data',type=Path,default=ROOT)
    p.add_argument('--since',type=date.fromisoformat,required=True);p.add_argument('--through',type=date.fromisoformat,required=True)
    p.add_argument('--output',type=Path,required=True); a=p.parse_args(); print(json.dumps(export(a.data,a.since,a.through,a.output),ensure_ascii=False))

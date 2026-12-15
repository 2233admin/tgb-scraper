"""Identity contract shared by dated acquisition and offline history replay."""
from urllib.parse import urlsplit

STAGE = 'dated_evidence_v1'


def validate(rows, day):
    if not isinstance(rows,list): raise ValueError('missing result list')
    keys = set()
    for r in rows:
        if not isinstance(r,dict) or not all(isinstance(r.get(k),str) and r[k].strip() for k in ('date','key','title','url','material')):
            raise ValueError('missing evidence identity')
        u = urlsplit(r['url'])
        if u.scheme not in ('http','https') or not u.hostname or u.username or u.password:
            raise ValueError('invalid evidence URL')
        if r['key'] in keys or r['date']!=day: raise ValueError('duplicate key or wrong day')
        keys.add(r['key'])
    return rows

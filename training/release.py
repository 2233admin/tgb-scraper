"""Build a reproducible local text corpus from reviewed, digest-pinned releases (not historical PIT)."""
import argparse
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path
import re
from unicodedata import normalize

from newsroom.decision import _json_line, _publish, _sha

ROOT = Path(__file__).resolve().parent.parent


def read_shard(folder, spec):
    path = (folder / spec['file']).resolve()
    if not path.is_relative_to(folder.resolve()):
        raise ValueError('file outside release directory')
    data = path.read_bytes()
    if _sha(data) != spec['sha256']:
        raise ValueError(f'digest mismatch: {path.name}')
    lines = data.splitlines()
    if len(lines) != spec['rows']:
        raise ValueError(f'row count mismatch: {path.name}')
    return map(json.loads, lines)


def bounds(row):
    if row.get('day'):
        day = date.fromisoformat(row['day'])
        return day, day
    month = row['edition_month']
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}', month):
        raise ValueError('invalid edition month')
    year, number = map(int, month.split('-'))
    return date(year, number, 1), date(year, number, monthrange(year, number)[1])


def split_rows(rows, holdout):
    """Quarantine connected groups spanning the split: same URL, title or normalized body."""
    parent = list(range(len(rows)))
    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    owner = {}
    for i, r in enumerate(rows):
        keys = [('url', o['url']) for o in r['origins']]
        keys.extend((field, _sha(' '.join(normalize('NFKC', r[field]).casefold().split()).encode())) for field in ('title','text'))
        for k in keys:
            parent[root(i)] = root(owner.setdefault(k, i))
    sides = defaultdict(set)
    for i, r in enumerate(rows):
        lo, hi = bounds(r)
        sides[root(i)].update((lo.isoformat() >= holdout, hi.isoformat() >= holdout))
    keep, reject = [], []
    for i, r in enumerate(rows):
        (keep if len(sides[root(i)]) == 1 else reject).append(r)
    return keep, reject


def refreshed_inputs(recipe, data):
    from history.domestic_job import freeze, REL as domestic_db, PLAN
    from history.openeuler import CATALOG
    from history.qiuwen import STORIES, EDITION_MONTHS, edition_keys
    from history.qiuwen_job import package, REL as periodical_db
    from history.local_search_archives import _qiuwen_editions

    plan = json.loads(PLAN.read_bytes())
    lo, hi = (date.fromisoformat(plan[k]) for k in ('since','through'))
    expected = {'openeuler:'+s.blob for d,s in CATALOG.items() if str(lo)<=d<=str(hi)}
    receipt = freeze(data,lo,hi,expected_keys=expected)
    directory = Path(domestic_db).parent/'private-training'
    latest = {g:dict(s,group=g,path=(directory/s['path']).as_posix()) for g,s in receipt['packages'].items()}
    keys = {'qiuwen:'+s.revision for s in STORIES}.union(*(edition_keys(m) for m in EDITION_MONTHS))
    editions = ((obs['raw'],loc,obs['observed_at']) for _,loc,obs in _qiuwen_editions(data/periodical_db,periodical_db))
    latest['qiuwen-by-sa'] = package(data,editions,expected_keys=keys)
    groups = [s['group'] for s in recipe['inputs']]
    if groups.count('licensed-text') != 1 or len(groups)!=len(set(groups)) or set(latest) != set(groups)-{'licensed-text'}:
        raise ValueError('unrecognized training package groups')
    return dict(recipe,inputs=[latest.get(s['group'],s) for s in recipe['inputs']])


def build(since, through, holdout, *, purpose='local-text', data=ROOT/'data', refresh_reviewed=False):
    if not since < holdout <= through:
        raise ValueError('expected since < holdout <= through')
    if purpose != 'local-text':
        raise ValueError('Historical PIT unavailable: these packages attest publication days, not contemporaneous access to each text version')
    recipe_path = ROOT / 'config' / 'training_sources.json'
    if not recipe_path.exists():
        recipe_path = ROOT / 'training_sources.json'
    recipe = json.loads(recipe_path.read_bytes())
    if refresh_reviewed: recipe = refreshed_inputs(recipe,data)
    rows = []
    for spec in recipe['inputs']:
        group = spec['group']
        for r in read_shard(data, dict(spec, file=spec['path'])):
            origins = r['origins'] if group == 'licensed-text' else [r['origin']]
            dates = {(o.get('edition_day') or o.get('date'), o.get('edition_month')) for o in origins}
            if len(dates) != 1 or not all(o.get('license') and o.get('attribution') and o.get('locator') and o.get('url') for o in origins):
                raise ValueError('incomplete or ambiguous evidence')
            day, month = dates.pop()
            when = {'day':day} if day else {'edition_month':month}
            lo, hi = bounds(when)
            if not since <= lo <= hi <= through:
                continue
            if group != 'licensed-text' and r.get('use') != 'local_training_only':
                raise ValueError('unrecognized local-use scope')
            title, text = r['input']['title'], r['input']['text']
            if not text.strip() or not title.strip():
                raise ValueError('missing text')
            rows.append(dict(id=_sha(_json_line([group,origins,title,text])),title=title,text=text,**when,
                             material=r.get('material','full_text'),group=group,origins=origins))
    kept, rejected = split_rows(rows, holdout.isoformat())
    parts = defaultdict(list); months = defaultdict(Counter)
    for row in kept:
        lo, _ = bounds(row)
        part = 'train' if lo < holdout else 'holdout'
        parts[row['group']+'-'+part].append(row)
        months[lo.isoformat()[:7]][row['group']] += 1
    publication = dict(format='local-text-release/1',purpose=purpose,since=str(since),through=str(through),holdout=str(holdout),
                       input_recipe=recipe,month_counts=months,excluded_cross_split=[r['id'] for r in rejected],shards={})
    base = data/'ops'/'training-releases'; blobs = {}
    for name, records in sorted(parts.items()):
        blob = b''.join(_json_line(r) for r in sorted(records,key=lambda x:(bounds(x)[0],x['id'])))
        publication['shards'][name] = dict(file=name+'.jsonl',rows=len(records),sha256=_sha(blob)); blobs[name]=blob
    raw = _json_line(publication); key = _sha(raw); folder = base/key
    for name,blob in blobs.items():
        _publish(folder/(name+'.jsonl'),blob)
    _publish(folder/'manifest.json',raw)
    return key


def load_release(release, split, *, data=ROOT/'data'):
    if not re.fullmatch('[0-9a-f]{64}',release) or split not in ('train','holdout'):
        raise ValueError('expected release digest and train/holdout split')
    folder = data/'ops'/'training-releases'/release; raw=(folder/'manifest.json').read_bytes()
    if _sha(raw)!=release: raise ValueError('release digest mismatch')
    for name,spec in sorted(json.loads(raw)['shards'].items()):
        if name.endswith('-'+split): yield from read_shard(folder,spec)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name,default in [('since','2018-01-01'),('through','2026-12-08'),('holdout','2025-01-01')]:
        parser.add_argument('--'+name,type=date.fromisoformat,default=default)
    parser.add_argument('--purpose',choices=['local-text','historical-pit'],default='local-text')
    parser.add_argument('--refresh-reviewed', action='store_true', help='freeze complete approved domestic receipts offline; do not edit pinned inputs')
    args=parser.parse_args()
    try:
        key=build(**vars(args));print(json.dumps(dict(release=key,**{s:sum(1 for _ in load_release(key,s)) for s in ('train','holdout')})))
    except (OSError, KeyError, ValueError) as exc: parser.exit(1,str(exc)+'\n')

from datetime import date
import json

from tdx_news_history import collect


def test_refresh_today_and_replay_historical_observations(tmp_path):
    calls = []
    def fetch(exe, query, *args):
        if query == 'jhzx_dates':
            return [{'t004': k, 'newdate': 20261206} for k in ('2','3','4')]
        key, day = args[1], args[3]
        calls.append((day,key))
        return [{'rec_id':int(day[-2:]+key), 'title':'相同标题','info_type':201}]
    params = ('unused',date(2026,12,6),2,tmp_path/'cache.db',tmp_path/'runs')
    first, _ = collect(*params, fetch=fetch)
    original = (first/'index.jsonl').read_bytes()
    calls.clear()
    second, manifest = collect(*params, fetch=fetch)
    assert calls == [('20261206', k) for k in ('2','3','4')]
    assert manifest['unique_ids'] == 6
    assert (first/'index.jsonl').read_bytes() == original
    rows = [json.loads(line) for line in (second/'index.jsonl').read_text(encoding='utf-8').splitlines()]
    assert all(r['published_at'] is None for r in rows)
    assert [r for r in rows if r['edition_date']=='2026-12-05'] == [r for r in map(json.loads, original.splitlines()) if r['edition_date']=='2026-12-05']


def test_bad_edition_preserves_prior_batch_and_stops(tmp_path):
    def fetch(exe, query, *args):
        if query == 'jhzx_dates': return [{'t004':k,'newdate':20261206} for k in ('2','3','4')]
        if args[1] == '2': return [{'rec_id':9,'title':'新闻'}]
        return [{'title':'缺少编号'}]
    run, m=collect('unused',date(2026,12,6),1,tmp_path/'cache.db',tmp_path/'runs',fetch=fetch)
    assert m['stopped_on_error'] and m['unique_ids']==1
    assert m['editions'][-1]['scope']=='2026-12-06:3'
    assert json.loads((run/'index.jsonl').read_text(encoding='utf-8'))['upstream_id']=='9'

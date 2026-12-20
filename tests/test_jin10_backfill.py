import json
from datetime import datetime

import pytest
from jin10.backfill import history_window


def page(*times):
    return dict(status=200, data=[dict(id=t.replace(':',''), time='2026-12-07 '+t) for t in times])


def test_window_requires_contiguous_pages_and_strict_progress():
    lo=datetime.fromisoformat('2026-12-07T06:48:33+08:00')
    hi=datetime.fromisoformat('2026-12-07T07:48:33+08:00')
    first=page('07:48:01','07:05:41')
    for second in (first,page('06:59:00','06:47:00')):
        with pytest.raises(ValueError):
            run(lo,hi,[first,second])
    items=run(lo,hi,[first,page('07:05:41','06:55:00','06:47:00')]); assert list(items)==['074801','070541','065500']
    with pytest.raises(ValueError,match='budget'):
        run(lo,hi,[first])


def run(lo,hi,pages):
    it=iter(pages)
    return history_window(lo,hi,lambda cursor: next(it),pages_limit=len(pages))


def test_saved_reconciliation_uses_legacy_shape_offline(tmp_path, monkeypatch):
    import httpx
    import news
    import pyarrow.parquet as pq
    from contextlib import closing
    from nmd_runtime.acquisition_cache import replay
    from jin10.backfill import SOURCE, recover

    source, = [s for s in json.loads((news.ROOT/'sources.json').read_bytes())['sources'] if s['id']=='jin10-flash']
    assert 'url' not in source['config']
    legacy = source | {'config': source['legacyReplayConfig']}
    monkeypatch.setattr(httpx.Client, 'send', lambda *a, **kw: pytest.fail('saved pages must stay offline'))
    before = dict(source=SOURCE, stage='parsed_rows', scope='', outcome='captured', id='a',
                  captured_at='2020-12-07T06:48:33+08:00', rows=[{'_origin_key':'id:1'}])
    after = before | dict(id='b', captured_at='2020-12-07T07:48:33+08:00', rows=[{'_origin_key':'id:2'}])
    saved = tmp_path/'page.json'
    saved.write_text(json.dumps(dict(status=200, data=[{'id':k, 'time':'2020-12-07 '+t, 'data':{'content':k}}
        for k,t in [('2','07:48:00'), ('3','07:05:00'), ('1','06:47:59')]])), encoding='utf-8')
    with closing(news.open_state(tmp_path/'state.db')) as db:
        report = recover(tmp_path, db, legacy, before, after, saved=[saved], expected=['3'],
                         known_at='2020-12-07T08:00:00+08:00')
    assert report['mode']=='saved' and report['status']=='reconciled' and report['written']==['3']
    row, = pq.ParquetFile(tmp_path/report['part']).read().to_pylist()
    assert (row['upstream_id'],row['source'],row['acquisition_mode']) == ('3','jin10-history','backfill')
    assert replay(tmp_path/'acquisition-cache.sqlite3', report['batch'])['stage']=='history_rows'

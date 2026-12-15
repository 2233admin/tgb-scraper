from datetime import date
import json
import pytest

from tdx_news_continue import backfill


def test_two_windows_resume_at_failed_window_and_stop_at_inclusive_floor(tmp_path):
    requests = []
    broken = True
    def fetch(exe, stage, *args):
        if stage == 'jhzx_dates':
            return [{'t004':k,'newdate':20261206} for k in ('2','3','4')]
        key, day = args[1], args[3]
        requests.append((day,key))
        if broken and day == '20261119' and key == '3':
            raise ValueError('upstream failed')
        if day == '20261126': return []
        return [{'rec_id':int(day+key),'title':'同标题'}]
    args = ('unused',date(2026,11,26),date(2026,11,18),tmp_path/'cache.db',tmp_path/'out')
    with pytest.raises(RuntimeError, match='partial'):
        backfill(*args, fetch=fetch)
    statefile, = (tmp_path/'out').glob('progress-*.json')
    state=json.loads(statefile.read_text()); assert state['next_end']=='2026-11-19' and state['windows'][0]['empty']==3
    broken=False; requests.clear()
    state=backfill(*args, fetch=fetch)
    assert all('20261118' <= day <= '20261119' for day,_ in requests)
    assert [w['range'] for w in state['windows']] == [['2026-11-20','2026-11-26'],['2026-11-18','2026-11-19']]
    assert state['status']=='complete' and state['next_end'] is None
    requests.clear(); backfill(*args, fetch=fetch); assert not requests


def test_other_channel_receipt_cannot_advance_checkpoint(tmp_path, monkeypatch):
    import tdx_news_continue as continuation

    collect = continuation.collect
    def substituted(*args, **kwargs):
        run, manifest = collect(*args, **kwargs)
        # Same IDs and titles across channels; only the observed scope distinguishes them.
        a, b, _ = manifest['editions']
        a['batch_id'] = b['batch_id']
        (run / 'receipt.json').write_text(json.dumps(manifest), encoding='utf-8')
        return run, manifest

    def fetch(exe, stage, *args):
        if stage == 'jhzx_dates':
            return [{'t004': k, 'newdate': 20261206} for k in ('2', '3', '4')]
        return [{'rec_id': 7, 'title': '同一稿'}]

    out = tmp_path / 'runs'
    day = date(2026, 12, 6)
    args = ('unused', day, day, tmp_path / 'cache.db', out)
    with monkeypatch.context() as m:
        m.setattr(continuation, 'collect', substituted)
        with pytest.raises(ValueError, match='cached scope mismatch'):
            backfill(*args, fetch=fetch)
    saved, = out.glob('progress-*.json')
    paused = json.loads(saved.read_text())
    assert (paused['status'], paused['next_end'], paused['windows']) == ('paused', str(day), [])
    restored = backfill(*args, fetch=fetch)
    assert restored['status'] == 'complete' and restored['windows'][0]['rows'] == 3

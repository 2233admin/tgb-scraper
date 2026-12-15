import pytest
from jin10_item_reconciliation import compare, SOURCE


def test_history_only_id_does_not_leak_into_contemporaneous_view():
    batch = dict(source=SOURCE, stage='parsed_rows', scope='', outcome='captured', id='a', captured_at='2026-12-06T13:48:00+00:00', rows=[])
    closing = batch | dict(id='b', captured_at='2026-12-06T14:48:00+00:00', rows=[dict(_origin_key='id:1', published_at='2026-12-06T14:00:00+00:00', _observed_at='2026-12-06T14:47:59+00:00')])
    history = dict(status=200,data=[dict(id='2',time='2026-12-06 22:01:00'),dict(id='0',time='2026-12-06 21:47:59')])
    r=compare(batch,closing,history)
    assert [i['id'] for i in r['at_close']['items']] == ['1']
    assert r['at_close']['completeness']=='unknown'
    assert r['retrospective']['history_only']==['2'] and r['retrospective']['live_only']==['1']
    with pytest.raises(ValueError):
        compare(batch,closing,history | dict(data=history['data'][:1]))

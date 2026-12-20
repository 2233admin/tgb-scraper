import pytest

import nmd_runtime.acquisition_cache as cache
import hot.crawler as hot
import openalice.hot_bars as feed

D1 = 1704153600  # 2024-01-02 00:00 UTC
BAR = dict(date='2024-01-02', open=11, high=15, low=9, close=13, volume=42)
JOB = next(j for j in hot.load_jobs() if j.id == 'eastmoney-us-kline')


def capture(directory, monkeypatch, rows, *, job=JOB, symbol='AAPL'):
    monkeypatch.setattr(hot, 'last_trading_day', lambda: '2024-01-04')
    monkeypatch.setattr(hot, 'run_opencli', lambda *args: rows)
    hot._acquire_records(job, directory, symbol)
    return directory / 'acquisition-cache.sqlite3'


def query(db, **params):
    return feed.handle(dict(protocol=1, method='getBars', params={
        'symbol':'AAPL','resolution':'1D','from':D1,'to':D1 + 86400, **params}), db)['data']


def test_window_and_sort(tmp_path, monkeypatch):
    db = capture(tmp_path, monkeypatch, [dict(BAR,date='2024-01-03',close=10), BAR])
    assert query(db) == {'bars':[dict(time=D1*1000, **BAR)], 'noData':False}
    both = query(db, to=D1+2*86400)['bars']
    assert [b['close'] for b in both] == [13,10]
    assert query(db, to=D1+2*86400,countBack=1)['bars'] == both[-1:]
    assert query(db, **{'from':D1-86400,'to':D1}) == {'bars':[], 'noData':True}
    with pytest.raises(ValueError): query(db, symbol='MSFT')
    with pytest.raises(ValueError): query(db, resolution='60')


@pytest.mark.parametrize('bad', [dict(BAR,high=10),dict(BAR,volume=-1),dict(BAR,open=None),dict(BAR,low=True),dict(BAR,date='20240102')])
def test_bad_candle_is_not_repaired(tmp_path, monkeypatch, bad):
    db = capture(tmp_path, monkeypatch, [bad])
    with pytest.raises(ValueError): query(db)


def test_latest_attempt_must_be_qualified(tmp_path,monkeypatch):
    from dataclasses import replace
    db=capture(tmp_path,monkeypatch,[BAR])
    capture(tmp_path,monkeypatch,[BAR],job=replace(JOB,argv=[s if s!='backward' else 'forward' for s in JOB.argv]))
    with pytest.raises(ValueError): query(db)
    capture(tmp_path, monkeypatch, [BAR, BAR])
    with pytest.raises(ValueError): query(db)
    cache.capture(db, 'hot:eastmoney-us-kline', None, stage='opencli_records',scope='AAPL',error='fixture')
    with pytest.raises(ValueError): query(db)

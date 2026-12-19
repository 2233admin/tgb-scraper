import json
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
import operator_config.sample as operator_sample
from nmd_runtime import provider_sample as probe

KEY = 'dummy&key'
DAY = '20251231'


@pytest.fixture
def transport(monkeypatch):
    clock = Mock()
    instant = datetime(2025, 12, 31, 16, 1, tzinfo=timezone.utc)
    clock.now.side_effect = lambda zone: instant.astimezone(zone)
    monkeypatch.setattr(probe, 'datetime', clock)
    factory = Mock()
    monkeypatch.setattr(probe, 'HTTPSConnection', factory)
    response = factory.return_value.getresponse.return_value
    response.status = 200
    return factory, response


def news(**changes):
    return dict(dict(api_name='news_cctv', code=0, count=1, data=dict(fields=['title','date','content'], items=[['private headline',DAY,'private text']])), **changes)


@pytest.mark.parametrize('provider,host', [('fmp','financialmodelingprep.com'), ('tushare-pro','api.tushare.pro'), ('tushare-replay','ai-tool.indevs.in')])
def test_wire_and_summary(transport, provider, host):
    factory, response = transport
    payload = news() if provider != 'fmp' else [{'symbol':'AAPL', 'name':'private text'}]
    if provider == 'tushare-pro':
        del payload['api_name'], payload['count']
    response.read.return_value = json.dumps(payload).encode()
    adapter = operator_sample if provider == 'tushare-replay' else probe
    result = adapter.sample(provider, KEY)
    factory.assert_called_once_with(host, timeout=8)
    conn = factory.return_value
    method, target = conn.request.call_args.args
    kwargs = conn.request.call_args.kwargs
    path = urlsplit(target)
    if provider == 'fmp':
        assert (method, path.path, parse_qs(path.query)) == ('GET','/stable/search-symbol',dict(query=['AAPL'],limit=['1'],apikey=[KEY]))
        assert result == 'FMP AAPL: 1 row'
    elif provider == 'tushare-pro':
        assert (method,target,kwargs['headers']) == ('POST','/',{'Content-Type':'application/json'})
        assert json.loads(kwargs['body']) == dict(api_name='cctv_news', token=KEY, params={'date':DAY}, fields='date,title,content')
    else:
        assert (method,path.path,kwargs['headers']) == ('GET','/tushare/pro/news_cctv',{'X-API-Key':KEY})
        assert parse_qs(path.query) == dict(date=[DAY],fields=['date,title,content'])
    if provider != 'fmp':
        assert result == f'{provider} 2025-12-31: 1 rows'
    conn.close.assert_called_once()
    response.close.assert_called_once()
    response.read.assert_called_once_with(probe._LIMIT + 1)


@pytest.mark.parametrize('provider,payload,error', [
    ('fmp', [], 'no rows'), ('fmp', [{'symbol':'AAPLX'}], 'Malformed'),
    ('fmp', {'Error Message':KEY}, 'rejected'),
    ('tushare-pro', news(code=-3,msg=KEY), 'code -3'),
    ('tushare-pro', news(code=False), 'Malformed'),
    ('tushare-replay', news(count=0,data=dict(fields=['date','title','content'],items=[])), 'no rows'),
    ('tushare-replay', news(count=True), 'Malformed'), ('tushare-replay', news(count=0), 'Malformed'),
    ('tushare-replay', news(api_name='cctv_news'), 'Malformed'),
    ('tushare-pro', news(data=dict(fields=['date','title','content'],items=[['20260101','x','y']])), 'Malformed'),
    ('tushare-pro', news(has_more=True), 'Malformed'),
])
def test_invalid_samples(transport, provider, payload, error):
    factory, response = transport
    response.read.return_value = json.dumps(payload).encode()
    with pytest.raises(ValueError, match=error) as caught:
        adapter = operator_sample if provider == 'tushare-replay' else probe
        adapter.sample(provider, KEY)
    assert KEY not in str(caught.value)
    factory.return_value.request.assert_called_once()


@pytest.mark.parametrize('status,raw,error', [(302,b'', 'HTTP 302'), (200,b'x'*(probe._LIMIT+1),'too large'), (200,b'not json','Malformed')])
def test_transport_failures(transport,status,raw,error):
    factory,response = transport
    response.status, response.read.return_value = status,raw
    with pytest.raises(ValueError,match=error):
        probe.sample('fmp',KEY)
    factory.return_value.request.assert_called_once()
    if status != 200:
        response.read.assert_not_called()


def test_network_error_is_safe(transport):
    factory,_ = transport
    factory.return_value.request.side_effect = OSError(KEY)
    with pytest.raises(ValueError,match='connection failed') as caught:
        probe.sample('fmp',KEY)
    assert KEY not in str(caught.value)
    factory.return_value.close.assert_called_once()


def test_public_sample_rejects_replay_before_connecting(transport):
    factory, _ = transport
    with pytest.raises(ValueError, match='Unsupported'):
        probe.sample('tushare-replay', KEY)
    factory.assert_not_called()

"""Checkout-only read-only replay sample; never resolves or saves a key."""
from urllib.parse import urlencode

from nmd_runtime import provider_sample as probe


def sample(provider: str, key: str) -> str:
    if provider != 'tushare-replay':
        raise ValueError('Unsupported sample provider')
    probe._validate_key(key)
    day = probe._sample_day()
    date = day.strftime('%Y%m%d')
    path = '/tushare/pro/news_cctv?' + urlencode(dict(date=date, fields=','.join(probe._FIELDS)))
    payload = probe._request('ai-tool.indevs.in', 'GET', path, {'X-API-Key': key})
    count = probe._news_count(payload, date, key)
    if payload.get('api_name') != 'news_cctv' or type(payload.get('count')) is not int or payload['count'] != count:
        raise ValueError(probe._BAD)
    if not count:
        raise ValueError(f'{provider} {day}: no rows')
    return f'{provider} {day}: {count} rows'

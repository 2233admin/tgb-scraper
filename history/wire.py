"""Daily Replay news observations; requested source is not publisher attribution."""
from datetime import timedelta
from hashlib import sha256

from newsroom.relay_news import BASE, PATHS, InvalidPage, normalize, page, request_spec

URL = BASE + PATHS['news']
# Replay returned 200 rows without has_more, below Tushare's documented 1500.
CAP = 200
MAX_REQUESTS = 63
SECOND = timedelta(seconds=1)


def sina(client, day):
    """Fetch src=sina for one China-local day with the history job's gated client."""
    from history.sources import _replay_key

    lo, hi, params = request_spec('news', day, 'sina', None, CAP, 0)
    key = _replay_key()
    calls = 0

    def collect(start, stop):
        nonlocal calls
        if calls >= MAX_REQUESTS:
            raise InvalidPage('unresolved wire truncation: request budget')
        calls += 1
        fmt = '%Y-%m-%d %H:%M:%S'
        query = dict(params, start_date=start.strftime(fmt), end_date=(stop - SECOND).strftime(fmt))
        response = client.get(URL, params=query, headers={'X-API-Key': key}, follow_redirects=False)
        response.raise_for_status()
        if key.encode() in response.content:
            raise InvalidPage('response contains credential')
        payload = response.json()
        items, more = page('news', payload)
        if type(payload['count']) is not int:
            raise InvalidPage('invalid count')
        rows = {}
        digest = sha256(response.content).hexdigest()
        for item in items:
            row = normalize('news', item, start, stop, 'sina')
            if not row['text'].strip() or item.get('src', 'sina') != 'sina':
                raise InvalidPage('missing wire text or mismatched source')
            row['upstream_title'] = item['title']
            row['title_provenance'] = 'title' if row['title'].strip() else 'derived_display_label'
            if not row['title'].strip():
                row['title'] = 'Replay sina · ' + row['published_at_raw']
            obs = row['observation_key']
            rows[obs] = dict(row, key=obs, date=str(day), material='wire_flash',
                             url=str(response.request.url), url_role='dated_query', response_sha256=digest)
        if more or len(items) >= CAP:
            seconds = (stop - start) // SECOND
            if seconds <= 1:
                raise InvalidPage('unresolved wire truncation at one second')
            mid = start + SECOND * (seconds // 2)
            children = collect(start, mid) | collect(mid, stop)
            if not rows.keys() <= children.keys():
                raise InvalidPage('split lost observed wire rows')
            return children
        return rows

    return list(collect(lo, hi).values())

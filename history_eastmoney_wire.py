"""Dated observations in Eastmoney's public 7x24 column 102 (not the full news articles)."""
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
import re

CN = timezone(timedelta(hours=8))
API = 'https://np-weblist.eastmoney.com/comm/web/getFastNewsList'
CHANNEL = 'https://kuaixun.eastmoney.com/7_24.html'
SIZE = 50
MAX_PAGES = 80


def fetch(client, day):
    start = datetime.combine(day, time.min, CN)
    cursor = int((start + timedelta(days=1)).timestamp()) * 1_000_000
    rows = {}
    for _ in range(MAX_PAGES):
        response = client.get(API, params=dict(client='web', biz='web_news', code='001', fastColumn='102',
                              pageIndex=1, pageSize=SIZE, sortEnd=str(cursor), req_trace='1'), follow_redirects=False)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload,dict) or payload.get('code') != '1' or not isinstance(payload.get('data'), dict):
            raise ValueError('invalid Eastmoney flash envelope')
        data = payload['data']; items = data['fastNewsList']
        if data.get('index') != 1 or data.get('size') != SIZE or not isinstance(items,list) or len(items)>SIZE:
            raise ValueError('invalid Eastmoney flash page')
        if not items:
            if rows: raise ValueError('archive ended before lower bound')
            return []
        digest = sha256(response.content).hexdigest()
        for item in items:
            key, tag, raw = item['code'], item['realSort'], item['showTime']
            if not all(isinstance(v,str) and v.isascii() and v.isdecimal() for v in (key,tag)):
                raise ValueError('missing native identity or sort value')
            sort = int(tag); stamp = datetime.strptime(raw,'%Y-%m-%d %H:%M:%S').replace(tzinfo=CN)
            if sort >= cursor or sort // 1_000_000 != int(stamp.timestamp()):
                raise ValueError('cursor or display time mismatch')
            cursor = sort
            if stamp < start: continue
            title, text = item['title'], item['summary']
            if key in rows or not all(isinstance(s,str) and s.strip() for s in (title,text)):
                raise ValueError('duplicate flash or missing display text')
            credit = re.search(r'[（(]([^（）()\n]{2,32})[)）]\s*$',text)
            rows[key]=dict(key=key, title=title, date=str(day), text=text, material='wire_flash',
                url=str(response.request.url), url_role='cursor_page', channel_url=CHANNEL, column='102',
                published_at=stamp.isoformat(), published_at_raw=raw, published_at_precision='second',
                timestamp_provenance='Eastmoney showTime +08:00 cross-checked with realSort epoch seconds',
                real_sort=tag, reported_credit_suffix=credit[1] if credit else None, publisher='东方财富全球财经快讯',
                text_provenance='fastNewsList.summary', body_complete=False,use_status='reference_only', response_sha256=digest)
        if str(data.get('sortEnd'))!=str(cursor): raise ValueError('response cursor mismatch')
        if cursor // 1_000_000 < int(start.timestamp()): return list(rows.values())
    raise ValueError('Eastmoney flash page budget exhausted before day boundary')

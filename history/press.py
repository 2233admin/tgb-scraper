"""First-party China News daily index references, not licensed article text."""
from datetime import date
from functools import lru_cache
import re

import httpx
from bs4 import BeautifulSoup

_SECTIONS = {'国内': 'gn', '社会': 'sh', '财经': 'cj', '文化': 'cul', '娱乐': 'yl', '证券': 'stock'}
_ARTS = {'文化', '娱乐'}


@lru_cache(maxsize=4)
def _archive(client, day):
    index = f'https://www.chinanews.com/scroll-news/{day:%Y/%m%d}/news.shtml'
    response = client.get(index, follow_redirects=False)
    response.raise_for_status()
    # Historical templates contain legacy bytes outside the UTF-8 news rows.
    encoding = 'gb18030' if b'charset=gb2312' in response.content[:1024].lower() else 'utf-8-sig'
    text = response.content.decode(encoding, errors='replace')
    if '</html>' not in text.lower():
        raise ValueError(f'Incomplete daily index: {index}')
    page = BeautifulSoup(text, 'html.parser')
    rows = {}
    for item in page.select('li'):
        category = item.select_one(':scope > .dd_lm a')
        link = item.select_one(':scope > .dd_bt a[href]')
        stamp = item.select_one(':scope > .dd_time')
        if not (category and link and stamp):
            continue
        section = category.get_text(strip=True)
        title = link.get_text(strip=True)
        time = stamp.get_text(strip=True)
        if section not in _SECTIONS or not title or '\ufffd' in title or not re.fullmatch(
            rf'0?{day.month}-0?{day.day} (?:[01]?\d|2[0-3]):[0-5]\d', time
        ):
            continue
        match = re.fullmatch(
            rf'(?:https?://www\.chinanews\.com(?:\.cn)?)?(/{{1}}{_SECTIONS[section]}/{day:%Y/%m-%d}/(\d+)\.shtml)',
            link['href'],
        )
        if match:
            key = 'chinanews:' + match[2]
            rows.setdefault(key, dict(key=key, title=title, date=day.isoformat(),
                url='https://www.chinanews.com' + match[1], material='index_reference',
                source='中国新闻网', index_url=index, section=section, index_time=time))
    if not rows:
        raise ValueError(f'No verified dated news rows in {index}')
    return tuple(rows.values())


def news(client: httpx.Client, day: date) -> list[dict]:
    return [row.copy() for row in _archive(client, day) if row['section'] not in _ARTS and row['section'] != '证券']


def entertainment(client: httpx.Client, day: date) -> list[dict]:
    return [row.copy() for row in _archive(client, day) if row['section'] in _ARTS]


def stock(client, day):
    from finance.topics import VERSION, classify

    records = []
    for row in _archive(client, day):
        if row['section'] != '证券':
            continue
        hour, minute = row['index_time'].split()[1].split(':')
        stamp = f'{day}T{int(hour):02}:{minute}+08:00'
        records.append(dict(row, publisher='中国新闻网', use_status='reference_only',
                            body_complete=False, published_at=stamp, published_at_precision='minute',
                            timestamp_provenance='publisher rolling index time',
                            topic_evidence=classify(row['title']), taxonomy=VERSION))
    return records

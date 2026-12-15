"""Candidate identities from the 2019 Qiuwen contents table; never fetch article links."""
from hashlib import sha256
import json
import re
from urllib.parse import quote, unquote

import history_qiuwen as q


def _canonical(href):
    # Only the two page shapes actually used in the contents: standalone or volume/section.
    path = href.removeprefix(q.HOST + '/') if href.startswith(q.HOST + '/') else href.removeprefix('/') if href.startswith('/') else ''
    if not path or any(c in href for c in '?#\\') or re.search(r'%2[fF]|%5[cC]', href):
        return None
    path = unquote(path)
    if any(c in path for c in '\\?#%') or any(part in ('.', '..') for part in path.split('/')):
        return None
    if re.fullmatch(r'wiki/Wikipedia:《求闻》/2019年(?:第[1-9][0-9]*卷)?/[^/]+', path):
        return q.HOST + '/' + quote(path, safe='/:')
    return None


def _entries(contents):
    for item in contents.select('li'):
        own = item.find_all('a', recursive=False)
        if item.find('li'):
            # January section links head lists of unlinked stories. A standalone March
            # report, however, has its own nested link to a separate report.
            if len(own) != 1 or not (_canonical(own[0].get('href', '')) or '').startswith(q.ARCHIVE + '/'):
                continue
            title = own[0].get_text(strip=True)
        else:
            title = item.get_text(strip=True)
            if not own and not item.find('a'):
                parent = item.find_parent('li')
                own = parent.find_all('a', recursive=False) if parent else []
        if title and len(own) == 1:
            page = _canonical(own[0].get('href', ''))
            if page:
                yield page, title


def discover(client) -> dict:
    """Return IDs only; a catalog match denotes existing review, not new approval."""
    hub = q._page(client, q.ARCHIVE)
    if not any(q.GRANT in root.get_text(strip=True) for root in hub.select('.mw-parser-output')):
        raise PermissionError('Qiuwen publisher web-text grant missing')
    editions = {}
    for row in hub.select('.mw-parser-output table.wikitable tr'):
        cells = row.find_all('td', recursive=False)
        if len(cells) != 5 or not re.fullmatch(r'第[1-9][0-9]*期', cells[0].get_text(strip=True)):
            continue
        label = cells[1].get_text(strip=True)
        match = re.fullmatch(r'2019年([1-9]|1[0-2])月', label)
        if not match and label != '2019年7-8月':
            continue
        month = f'2019-{int(match[1]):02}' if match else None
        approved = {(s.url, s.index_title or s.title): s.key(month) for s in q.EDITIONS.get(month, ())}
        records = {}
        for page, title in _entries(cells[2]):
            identity = json.dumps([label, page, title], ensure_ascii=False, separators=(',', ':'))
            digest = sha256(identity.encode('utf-8')).hexdigest()
            records[digest] = {'id': digest, 'approved_key': approved.get((page, title))}
        if records:
            if label in editions:
                raise ValueError('Duplicate Qiuwen edition label')
            editions[label] = {'edition_month': month, 'candidates': [records[k] for k in sorted(records)]}
    if not editions:
        raise ValueError('No recognized Qiuwen edition contents')
    return {'index': q.ARCHIVE, 'editions': editions}

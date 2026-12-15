"""Bounded mainland headline capture. Only headline metadata enters the archive."""
from contextlib import closing
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
import re
import sqlite3
from urllib.parse import quote
import xml.etree.ElementTree as ET

from . import article_news, history_download, undated_paper

TERMS = ('虚拟货币', '稳定币')
SEARCH_URLS = tuple(undated_paper.SEARCH[undated_paper.NEWS] + quote(t) + '&searchField=title' for t in TERMS)
SOURCES = {'财经RSS': ('finance', article_news.ARTICLE_LIST), **{t: ('crypto', u) for t, u in zip(TERMS, SEARCH_URLS)}}
STORE = Path('data/news/china-headlines.sqlite3')
# Source geography and a mainland dateline alone do not identify the story's subject.
MAINLAND = re.compile(r'中国(?!香港|澳门|台湾)|内地|我国|人民银行|国家外汇管理局|中央经济工作会议|最高人民法院|最高法|国务院|A股|沪深|上交所|深交所|北京(?!时间)|上海|天津|重庆|深圳|广州|杭州|广东|江苏|浙江|四川|山东|福建|湖北|湖南|河南|海南')
CRYPTO = re.compile('虚拟货币|虚拟资产|加密货币|加密资产|稳定币|空气币|比特币|以太坊')


def get(url):
    return history_download._get(url, {'www.chinanews.com.cn', 'sou.chinanews.com.cn'})


def parse_rss(data):
    text = data.decode('utf-8-sig')
    if '<!DOCTYPE' in text:
        raise ValueError('不支持 DTD')
    feed = ET.fromstring(text)
    if feed.tag != 'rss' or feed.findtext('channel/title') != '中新网财经新闻':
        raise ValueError('不是中新网财经 RSS')
    rows = []
    for item in feed.findall('channel/item'):
        url, title = item.findtext('link'), (item.findtext('title') or '').strip()
        if not title or not url:
            raise ValueError('财经目录缺少标题或链接')
        if article_news.valid_detail(url) and MAINLAND.search(title):
            stamp = parsedate_to_datetime(item.findtext('pubDate') or '')
            if not stamp.tzinfo:
                raise ValueError('财经 RSS 时间缺少时区')
            rows.append((url, title, stamp.isoformat()))
    return rows


def candidates(topic, url):
    data = get(url)
    if topic == 'finance':
        return parse_rss(data)
    term = TERMS[SEARCH_URLS.index(url)]
    rows = undated_paper.query(undated_paper.NEWS, term, lambda _: data)['rows']
    return [(r['url'], r['title'], r['date']) for r in rows if CRYPTO.search(r['title']) and MAINLAND.search(r['title'])]


def _path(root):
    path = root.resolve() / STORE
    if path.resolve() != path:
        raise ValueError('新闻归档路径不能经过链接')
    return path


def _save(path, topic, rows, observed):
    path.parent.mkdir(parents=True, exist_ok=True)
    new = revised = 0
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS headlines(topic TEXT, url TEXT, version INTEGER, title TEXT, source_time TEXT, observed_at TEXT, PRIMARY KEY(topic,url,version))')
        for url, title, stamp in rows:
            prev = db.execute('SELECT version,title,source_time FROM headlines WHERE topic=? AND url=? ORDER BY version DESC LIMIT 1', (topic, url)).fetchone()
            if prev and prev[1:] == (title, stamp):
                continue
            version = prev[0] + 1 if prev else 1
            db.execute('INSERT INTO headlines VALUES(?,?,?,?,?,?)', (topic, url, version, title, stamp, observed))
            new += version == 1
            revised += version > 1
    return dict(matched=len(rows), new=new, revised=revised, unchanged=len(rows)-new-revised)


def sync(root):
    path = _path(root)
    results = []
    for name, (topic, url) in SOURCES.items():
        result = dict(source=name, topic=topic, listing_url=url, observed_at=datetime.now(timezone.utc).isoformat(timespec='seconds'))
        try:
            rows = candidates(topic, url)
        except (OSError, ValueError, TypeError, KeyError, ET.ParseError) as exc:
            result.update(status='error', error=str(exc))
        else:
            result.update(status='ok', **_save(path, topic, rows, result['observed_at']))
        results.append(result)
    return dict(ok=all(r['status']=='ok' for r in results), path=STORE.as_posix(), sources=results)


def lookup(root, topic, term='', limit=20):
    if topic not in ('crypto', 'finance') or not 1 <= limit <= 100:
        raise ValueError('topic must be finance/crypto and limit 1–100')
    path = _path(root)
    rows = []
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            rows = [dict(r) for r in db.execute('''SELECT h.* FROM headlines h WHERE topic=? AND instr(title,?)>0 AND NOT EXISTS
                (SELECT 1 FROM headlines n WHERE n.topic=h.topic AND n.url=h.url AND n.version>h.version)
                ORDER BY source_time DESC,url LIMIT ?''', (topic, term, limit))]
    return dict(publisher='中国新闻网', date_basis='搜索目录创建日' if topic=='crypto' else 'RSS发布时间', topic=topic, items=rows)


def dialog(root, question):
    match = re.fullmatch(r'(?:查|看)?本地(?:中国)?(财经|币圈)新闻(?:[：:]\s*(.+?))?[？?。]?', question.strip())
    if not match:
        return None
    result = lookup(root, 'finance' if match[1]=='财经' else 'crypto', match[2] or '')
    lines = [f"{r['source_time']} {r['title']} {r['url']}" for r in result['items']]
    return dict(domain='news', status='ok', message='本地中新网标题（'+result['date_basis']+'）：\n'+('\n'.join(lines) or '未找到匹配，未联网。'), **result)

"""Public dated directories; member URLs are references, never fetched."""
import re
from html import unescape

HOSTS = frozenset({'www.chinanews.com', 'paper.cnstock.com', 'tv.cctv.com', 'readhub.cn'})


def _page(get, url, ending='</html>', legacy=False):
    raw = get(url)
    if not isinstance(raw, bytes):
        raise ValueError('expected directory bytes')
    codec = 'gb18030' if legacy and b'charset=gb2312' in raw[:1024].lower() else 'utf-8-sig'
    text = raw.decode(codec, errors='replace' if legacy else 'strict')
    if ending not in text.lower():
        raise ValueError('incomplete directory')
    return re.sub(r'<!--.*?-->|<script\b[^>]*>.*?</script>', '', text, flags=re.I | re.S)


def _result(day, url, scope, members):
    rows = {}
    for href, title in members:
        title = ' '.join(unescape(re.sub('<[^>]*>', '', title)).split())
        if not title or '\ufffd' in title or (href in rows and rows[href]['title'] != title):
            raise ValueError('invalid directory member title')
        rows[href] = dict(date=day.isoformat(), url=href, title=title)
    if not rows:
        raise ValueError('no verified members for requested date')
    return dict(url=url, scope=scope, complete=False, records=list(rows.values()))


def _news(day, get):
    url = f'https://www.chinanews.com/scroll-news/{day:%Y/%m%d}/news.shtml'
    page = _page(get, url, legacy=True)
    members = []
    for li in re.findall(r'<li\b[^>]*>(.*?)</li>', page, re.S | re.I):
        link = re.search(r'class="dd_bt"[^>]*>\s*<a\b[^>]*?href="(?:https?://www\.chinanews\.com(?:\.cn)?)?(/[a-z]+/' + f'{day:%Y/%m-%d}' + r'/\d+\.shtml)"[^>]*>(.*?)</a>', li, re.S)
        stamp = re.search(r'class="dd_time"[^>]*>\s*' + rf'0?{day.month}-0?{day.day} (?:[01]?\d|2[0-3]):[0-5]\d\s*<', li)
        if link and stamp:
            members.append(('https://www.chinanews.com' + link[1], link[2]))
    return _result(day, url, '中新网当日滚动目录中链接日期和索引时间相符的标题。', members)


def _paper(day, get):
    base = f'https://paper.cnstock.com/html/{day:%Y-%m/%d}/'
    url = base + 'node_3.htm'
    page = _page(get, url)
    if not (f'<title>{day:%Y年%m月%d日}|上海证券报</title>' in page and
            re.search(r'<base\s+href="' + re.escape(base) + '"', page) and
            re.search(r'<meta\s+name="description"\s+content="' + f'第{day}期"', page)):
        raise ValueError('issue identity mismatch')
    links = re.findall(r'<h3\b[^>]*>\s*<a\b[^>]*?href="(content_\d+\.htm)"[^>]*>(.*?)</a>', page, re.S)
    return _result(day, url, '上海证券报当期目录标题；日期为刊期，不含正文或盘中时间。', ((base + p, t) for p, t in links))


def _cctv(day, get):
    url = f'https://tv.cctv.com/lm/xwlb/day/{day:%Y%m%d}.shtml'
    page = _page(get, url, '</ul>')
    members = []
    for href, body in re.findall(r'<a\s+href="([^"]+)"[^>]*>(.*?)</a>', page, re.S):
        title = re.search(r'<div class="title">(.*?)</div>', body, re.S)
        if (title and re.fullmatch(rf'《新闻联播》\s*{day:%Y%m%d}(?:\s+(?:[01]\d|2[0-3]):[0-5]\d)?', title[1].strip()) and
                re.fullmatch(rf'https?://tv\.cctv\.com/{day:%Y/%m/%d}/VIDE[A-Za-z0-9]+\.shtml', href)):
            members.append((href.replace('http:', 'https:', 1), title[1]))
    return _result(day, url, '新闻联播当日整期节目目录，不含分段、视频或播出正文。', members)


def _digest(day, get):
    url = f'https://readhub.cn/daily/{day}'
    page = _page(get, url)
    if f'<title>Readhub 每日早报 {day}</title>' not in page:
        raise ValueError('digest identity mismatch')
    links = re.findall(r'<h2\b[^>]*>\s*<a\b[^>]*?href="(?:https://readhub\.cn)?(/topic/[A-Za-z0-9]+)"[^>]*>(.*?)</a>', page, re.S)
    return _result(day, url, 'Readhub 当期早报精选话题标题；不是全天 RSS 归档。', (('https://readhub.cn' + p, t) for p, t in links))


SOURCES = {
    'cn-chinanews-index': ('中新网滚动标题', '2018-01-19', _news),
    'cnstock-paper': ('上海证券报当期目录', '2018-01-19', _paper),
    'cctv-early': ('新闻联播整期目录', '2016-12-31', _cctv),
    'readhub-digest': ('Readhub 每日早报', '2026-11-01', _digest),
}

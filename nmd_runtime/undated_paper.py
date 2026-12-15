"""First-page metadata from the publishers' own keyword searches; no article reads."""
from datetime import date, datetime
from html import unescape
import json
import re
from urllib.parse import quote

NEWS = 'cn-chinanews-index'
PAPER = 'cnstock-paper'
SEARCH = {
    NEWS: 'https://sou.chinanews.com.cn/search.do?q=',
    PAPER: 'https://psearch.cnstock.com/News_Search.aspx?q=',
}
HOSTS = frozenset({'sou.chinanews.com.cn', 'psearch.cnstock.com', 'www.chinanews.com.cn',
                   'www.chinanews.com', 'paper.cnstock.com'})
MODES = {
    NEWS: '中新搜索按关键词返回的首页（最多10条），不限于标题命中；日期为结果页所示创建日期。仅列中新网文章链接，不代表原创或完整档案。',
    PAPER: '上海证券报电子版稿件搜索首页（最多10条），不限于标题命中；日期为电子版刊期。仅列稿件标题和链接，不含版面、正文或全库结果。',
}


def _one(pattern, text):
    matches = re.findall(pattern, text, re.S)
    if len(matches) != 1:
        raise ValueError('搜索页字段缺失或重复')
    return matches[0]


def _text(markup):
    return ' '.join(unescape(re.sub('<[^>]+>', '', markup)).split())


def _title(markup):
    title = _text(markup)
    if not title or '\ufffd' in title:
        raise ValueError('搜索结果缺少可核验的标题')
    return title


def _news(page, term):
    scripts = [s for s in re.findall(r'<script\b[^>]*>(.*?)</script>', page, re.S)
               if re.search(r'(?m)^\s*var docArr\s*=', s)]
    if '<title>中新搜索</title>' not in page or len(scripts) != 1:
        raise ValueError('不是中新搜索结果页')

    def field(name):
        return json.loads(_one(r'(?m)^[ \t]*var ' + name + r'\s*=\s*([^\r\n]+);[ \t]*$', scripts[0]))

    docs, total = field('docArr'), field('totalNum')
    if (field('q') != term or field('pageNum') != 1 or field('pageSize') != 10
            or not isinstance(docs, list) or type(total) is not int or len(docs) != min(total, 10)):
        raise ValueError('中新搜索关键词、页码或结果数不符')
    rows = []
    for doc in docs:
        # The page renders createtime; pubtime can be a later date for the same article.
        day = datetime.strptime(doc['createtime'], '%Y-%m-%d %H:%M:%S').date()
        url = doc['url']
        if not re.fullmatch(r'https?://www\.chinanews\.com(?:\.cn)?/[a-z0-9-]+/'
                            + f'{day:%Y/%m-%d}/' + r'[0-9]+\.shtml', url):
            raise ValueError('中新搜索结果链接或日期无法核验')
        title = doc['title']
        if isinstance(title, list) and len(title) == 1:
            title = title[0]
        if not isinstance(title, str):
            raise ValueError('中新搜索标题格式无法核验')
        rows.append(dict(date=day.isoformat(), url=url.replace('http:', 'https:', 1), title=_title(title)))
    return rows


def _paper_item(block):
    href, title = _one(r"<a id='rptSearchResults_ctl[0-9]+_hitItem_lnkTitle'[^>]* href='([^']+)'[^>]*>(.*?)</a>", block)
    path = _one(r"<span id='rptSearchResults_ctl[0-9]+_hitItem_lblSourceUrl'[^>]*>([^<]+)</span>", block)
    stamp = _one(r"<span id='rptSearchResults_ctl[0-9]+_hitItem_lblPublishDate'[^>]*>([^<]+)</span>", block)
    day = date.fromisoformat(stamp)
    item = re.fullmatch(f'html/{day:%Y-%m/%d}/' + r'content_([0-9]+)\.htm', path)
    if not item or unescape(href) != f'Go.aspx?date={day}T00:00:00Z&id={item[1]}':
        raise ValueError('电子报搜索结果与稿件链接不符')
    return dict(date=day.isoformat(), url='https://paper.cnstock.com/' + path, title=_title(title))


def _paper(page, term):
    page = re.sub(r'<script\b[^>]*>.*?</script>', '', page, flags=re.I | re.S)
    if unescape(_one(r'<title>(.*?)</title>', page)).strip() != '上证电子报搜索_' + term:
        raise ValueError('不是该关键词的电子报搜索结果页')
    cell, pager = _one(r'<td width="100%" align="left" valign="top">(.*?)</td>\s*</tr>\s*'
                       r'<tr><td\s*>\s*<span id="PageCurl1"[^>]*>(.*?)</span>', page)
    if not cell.strip() and _text(pager) == '首页 上一页 第 页 下一页 末页':
        return []
    # The repeater uses the same HTML ids for every hit; bind fields within one hit only.
    prefix, *blocks = re.split(r"<div style='width: 75%;'>", cell.strip())
    if prefix or not 1 <= len(blocks) <= 10 or '<b>[1]</b>' not in pager:
        raise ValueError('电子报搜索结果或页码无法核验')
    return [_paper_item(block) for block in blocks]


def query(source, term, get):
    scope = MODES[source]
    if not isinstance(term, str) or not term.strip():
        raise ValueError('请提供搜索关键词')
    term = term.strip()
    url = SEARCH[source] + quote(term, safe='')
    raw = get(url)
    if not isinstance(raw, bytes):
        raise ValueError('搜索页不是字节响应')
    page = raw.decode('utf-8-sig')
    if not page.rstrip().lower().endswith('</html>'):
        raise ValueError('搜索页不完整')
    page = re.sub(r'<!--.*?-->', '', page, flags=re.S)
    rows = _news(page, term) if source == NEWS else _paper(page, term)
    return dict(rows=rows, scope=scope, url=url)

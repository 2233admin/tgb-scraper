"""Collect actual body from supported publishers' public newsroom pages."""
from datetime import datetime, timezone
from urllib.parse import urlsplit, quote, unquote, urlunsplit
import re
from .global_issuers import get

ROUTES = {
    'www.apple.com': ('US', r'/newsroom/\d{4}/\d{2}/[a-z0-9-]+/?'),
    'global.toyota': ('JP', r'/jp/newsroom/toyota/\d+\.html'),
    'news.samsung.com': ('KR', r'/kr/[\w-]{5,200}/?'),
}


def market_for_url(url):
    p=urlsplit(url)
    path=unquote(p.path)
    if p.scheme!='https' or p.netloc not in ROUTES or p.query or p.fragment:
        raise ValueError('expected a supported public official newsroom article URL')
    market, pattern=ROUTES[p.netloc]
    if not re.fullmatch(pattern,path):
        raise ValueError('expected a supported public official newsroom article path')
    return market


def canonical_url(url):
    market_for_url(url)
    p=urlsplit(url)
    return urlunsplit((p.scheme,p.netloc,quote(unquote(p.path),safe='/-._~'),'', ''))


def parse_article(url, html, fetched_at):
    from bs4 import BeautifulSoup
    market=market_for_url(url)
    soup=BeautifulSoup(html,'html.parser')
    publisher,legal = None,None
    if market=='US':
        title=soup.select_one('h1.hero-headline')
        date=soup.select_one('.category-eyebrow__date')
        blocks=soup.select('div.pagebody-copy')
        publisher='Apple'
        date_format='%B %d, %Y'
    elif market=='JP':
        title=soup.select_one('.article_info h1.title')
        date=soup.select_one('.article_info .date')
        blocks=soup.select('.contents_main .section.html:not(.article_info) p')
        site=soup.select_one('meta[property="og:site_name"]')
        if site:
            legal=site.get('content','').split('株式会社',1)[0]
        # The Japanese newsroom uses TOYOTA as its company name in the body;
        # resolve that display name only via the legal name in site metadata.
        publisher='TOYOTA'
        date_format='%Y年%m月%d日'
    else:
        title=soup.select_one('h1.single-title')
        date=soup.select_one('.single-date')
        blocks=soup.select('.single_contents > p, .single_contents > h2, .single_contents > h3, .single_contents > h4, .single_contents > ul')
        publisher='삼성전자'
        date_format='%Y/%m/%d'
    if title is None or date is None or not blocks:
        raise ValueError('official article title/date/body missing')
    lines=[]
    for block in blocks:
        if market=='JP' and 'vertical_end' in block.get('class',[]):
            break
        for unwanted in block.select('script,style,sup'):
            unwanted.decompose()
        # Preserve inline text boundaries; prose whitespace within HTML is not semantic.
        for node in block.find_all('br'):
            node.replace_with('\n')
        units=block.find_all('li',recursive=True) or [block]
        for unit in units:
            text=re.sub(r'\s+',' ',unit.get_text()).strip()
            if text:
                lines.append(text)
    if not lines:
        raise ValueError('official article body is empty')
    date_text=date.get_text(strip=True)
    if market=='KR':
        date_text=date_text.rsplit(',',1)[-1].strip()
    when=datetime.strptime(date_text,date_format).date().isoformat()
    return dict(url=url,title=title.get_text(strip=True),author=None,publisher_name=publisher,
                publisher_legal=legal or publisher,published_at_raw=when,market=market,
                source_kind='official_newsroom',text='\n'.join(lines),tags=[],fetched_at=fetched_at)


def fetch_article(url):
    raw=get(canonical_url(url))
    return parse_article(url, raw.decode('utf-8-sig'), datetime.now(timezone.utc).isoformat(timespec='seconds'))

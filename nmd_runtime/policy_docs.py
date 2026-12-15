"""First entry of the latest-policy page's public JSON feed; HTML body only."""
import json
import re
from datetime import date
from html.parser import HTMLParser

INDEX = 'https://www.gov.cn/zhengce/zuixin/ZUIXINZHENGCE.json'
DETAIL = re.compile(r'https://www\.gov\.cn/zhengce/(?:content/)?[0-9]{6}/content_([0-9]+)\.htm')
BLOCK = set('p div br h1 h2 h3 h4 h5 h6 li tr td'.split())
VOID = set('area base br col embed hr img input link meta param source track wbr'.split())


class _Detail(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.meta = {}
        self.title = []
        self.parts = []
        self.closed_body = False
        self.media = False
        self.attachments = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        mode = self.stack[-1][1] if self.stack else ''
        root = tag == 'div' and a.get('id') == 'UCAP-CONTENT'
        if tag == 'meta':
            self.meta[a.get('name', '').lower()] = a.get('content', '')
        if root:
            mode = 'body'
        elif tag == 'h1' and a.get('id') == 'ti':
            mode = 'title'
        elif tag in ('footer', 'nav', 'aside', 'script', 'style', 'menu') or 'hidden' in a:
            mode = 'skip'
        if mode == 'body':
            if tag in BLOCK:
                self.parts.append('\n')
            if tag in ('img', 'object', 'iframe', 'embed', 'svg'):
                self.media = True
            if tag == 'a' and re.search(r'\.(pdf|docx?|xlsx?|zip|wps)(?:[?#]|$)', a.get('href', ''), re.I):
                self.attachments = True
                mode = 'skip'
        if tag not in VOID:
            self.stack.append((tag, mode, root))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            name, mode, root = self.stack[i]
            if name == tag:
                if mode == 'body' and tag in BLOCK:
                    self.parts.append('\n')
                self.closed_body |= root
                del self.stack[i:]
                break

    def handle_data(self, data):
        mode = self.stack[-1][1] if self.stack else ''
        if mode == 'title':
            self.title.append(data)
        elif mode == 'body':
            self.parts.append(re.sub(r'\s+', ' ', data))


def collect(fetch):
    rows = json.loads(fetch(INDEX, limit=1024 * 1024))
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        raise ValueError('missing latest policy index entry')
    row = rows[0]
    url = row.get('URL')
    match = DETAIL.fullmatch(url) if isinstance(url, str) else None
    if not match:
        raise ValueError('unapproved policy detail URL')
    title = ' '.join(row['TITLE'].split())
    published = date.fromisoformat(row['DOCRELPUBTIME']).isoformat()
    if not title:
        raise ValueError('missing policy title')
    result = dict(source_id=match[1], publisher='中国政府网', title=title, url=url, published_at=published)
    page = _Detail()
    page.feed(fetch(url, limit=2 * 1024 * 1024).decode('utf-8-sig'))
    page.close()
    if (page.meta.get('manuscriptid') != match[1] or page.meta.get('firstpublishedtime', '')[:10] != published
            or ' '.join(''.join(page.title).split()) != title):
        return dict(result, status='directory_only', reason='detail identity does not match index')
    lines = [line.strip() for line in ''.join(page.parts).splitlines() if line.strip()]
    prose = [line for line in lines if line != title and '附件' not in line and re.search('[。；]', line)]
    if page.media or not page.closed_body or not prose:
        return dict(result, status='directory_only', reason='no verified complete HTML prose; images and attachments not read')
    return dict(result, status='full_text', text='\n'.join(lines), text_scope='official_html_body',
                attachments_read=False, attachment_links_present=page.attachments)

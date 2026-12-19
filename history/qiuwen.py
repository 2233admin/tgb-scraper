"""Reviewed 2019 Qiuwen web excerpts. oldid links are receipts, never fetch targets."""
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import NamedTuple
from urllib.parse import quote

from bs4 import BeautifulSoup

HOST = 'https://zh.wikipedia.org'
ARCHIVE = HOST + '/wiki/Wikipedia:' + quote('《求闻》/2019年')
OLD = HOST + '/w/index.php?oldid='
SOURCE = '《求闻》'
CC = 'https://creativecommons.org/licenses/by-sa/3.0/'
GRANT = '《求闻》由中国大陆维基人用户组发起、《求闻》编译组主办，文字内容以CC BY-SA 3.0协议授权。'


class Story(NamedTuple):
    page: str
    title: str
    author: str
    revision: str
    first_web: str
    paragraphs: tuple[int, ...]
    digest: str
    changes: str

    @property
    def url(self):
        return ARCHIVE + '/' + quote(self.page)


STORIES = (
    Story('黑洞照片为何让视觉中国成为众矢之的——从视觉中国事件谈著作权', '从世界上第一张黑洞“照片”说起',
          '《求闻》上海', '53981456', '2019-04-12T07:38:32Z', (3,),
          '709b397a4c132a30eacdd602bf4fff678edd8af083e0687e060f460030df594a',
          'Opening dispatch only; omitted subsequent analysis, third-party quotations, images and captions. Links rendered as text.'),
    Story('今日之玉环，今日之大陆地方志编辑活动', '今日之玉环，今日之大陆地方志编辑活动',
          '一哭二闹三上悠亚', '56235016', '2019-09-25T15:46:12Z', (9, 10, 11),
          '0670360d4e13f3a19ab08d1045a174677ebb4880aaef6a11d704b05d8e1fc582',
          'Three paragraphs on collaboration and editorial practice only; omitted identifying passages, images and captions.'),
)
DATES = frozenset(s.first_web[:10] for s in STORIES)


class EditionStory(NamedTuple):
    url: str
    title: str
    revision: str
    digest: str
    author: str = '本刊讯'
    index_title: str = ''
    dispatch_credit: str = ''

    def key(self, month):
        return f'qiuwen:edition:{month}:{self.title}'


EARTHQUAKE_FEATURE = '烈风驾地震，狞雷驱猛雨——中文维基中的地震主题编辑及贡献'

EDITIONS = {
    '2019-01': (
        EditionStory(ARCHIVE + quote('第1卷/本地社群新闻'), '文革时期历史条目正在推进完成', '54584290',
                     '1d507a96ecb4e3e7e4222b0e7889df9147151cd9474362af0304d5ff5a0bae5e'),
    ),
    '2019-02': (
        EditionStory(ARCHIVE + quote('第2卷/专题关注'), '中国大陆维基社群得到持续发展', '60012316',
                     '44f8892b0c108c991642771f1f24c26502eba9e3517c4d20510f7149d418706b'),
        EditionStory(ARCHIVE + quote('第2卷/专题关注'), '推进上海为代表的地方志工作', '60012316',
                     '59155fe33865ad0a294bc2da25a0f954b489c2bd12c507676f80ec41475df9e6'),
    ),
    '2019-04': (
        EditionStory(ARCHIVE + '/' + quote(EARTHQUAKE_FEATURE), EARTHQUAKE_FEATURE, '54037291',
                     '804c060389c3e3dc5eae6b441a93b90c36e8fcdcbd180791a8a57f532fe7fa8b', 'Walter Grassroot'),
    ),
}

def approved_dispatches(rows):
    """Trusted review decisions are data; they cannot select arbitrary URLs or commands."""
    if not isinstance(rows,list): raise ValueError('expected reviewed dispatch list')
    for row in rows:
        if not isinstance(row,dict) or set(row)!={'month','title','index_title','revision','sha256','credit'}:
            raise ValueError('invalid reviewed dispatch fields')
        if not all(isinstance(v,str) and 0<len(v)<=240 and v.isprintable() for v in row.values()):
            raise ValueError('invalid dispatch value')
        month,title = row['month'],row['title']
        if (not re.fullmatch(r'2019-(0[1-9]|1[0-2])',month) or any(c in title for c in '/\\?#%:') or title in ('.','..')
                or not re.fullmatch(r'[1-9][0-9]*',row['revision']) or not re.fullmatch(r'[a-f0-9]{64}',row['sha256'])
                or not re.fullmatch(r'【《求闻》北京[0-9]{1,2}月[0-9]{1,2}日讯】',row['credit'])):
            raise ValueError('invalid reviewed Qiuwen dispatch')
        yield month,EditionStory(ARCHIVE+'/'+quote(title),title,row['revision'],row['sha256'],SOURCE,row['index_title'],row['credit'])


for _month,_story in approved_dispatches(json.loads((Path(__file__).resolve().parent.parent / 'config/history/history_qiuwen_approved.json').read_bytes())):
    if any(s.title==_story.title for s in EDITIONS.get(_month,())):
        raise ValueError('duplicate reviewed Qiuwen dispatch')
    EDITIONS[_month]=(*EDITIONS.get(_month,()),_story)

EDITION_MONTHS = frozenset(EDITIONS)
ALLOWED_URLS = frozenset([ARCHIVE, *(s.url for s in STORIES), *(s.url for batch in EDITIONS.values() for s in batch)])


def edition_keys(month: str) -> set[str]:
    return {s.key(month) for s in EDITIONS.get(month, ())}


def _metadata(s):
    receipt = OLD + s.revision
    return dict(date=s.first_web[:10], key='qiuwen:' + s.revision, source=SOURCE, publisher='《求闻》编译组',
                published_at=s.first_web, url=s.url, title=s.title, author=s.author, license='CC-BY-SA-3.0',
                license_url=CC, revision=s.revision, revision_url=receipt, rights_url=OLD + '56700034',
                text_sha256=s.digest, material='excerpt', body_complete=False, changes=s.changes,
                attribution=f'{s.title} — {s.author}，{SOURCE}. {receipt}. CC BY-SA 3.0: {CC}. {s.changes}',
                use_status='open_license', evidence_basis='First web revision (parentid=0), UTC timestamp and byline reviewed; canonical HTML excerpt matches first-revision prose. Publisher web-text imprint in 2019 archive.')


def reviewed_row(row):
    if not isinstance(row, dict) or not isinstance(row.get('text'), str) or row.get('body_complete') is not False:
        return False
    return any(row.get('key') == 'qiuwen:' + s.revision and sha256(row['text'].encode()).hexdigest() == s.digest
               and all(row.get(k) == v for k, v in _metadata(s).items()) for s in STORIES)


def _page(client, url):
    with client.stream('GET', url, follow_redirects=False) as response:
        response.raise_for_status()
        if response.status_code != 200 or response.headers.get('content-type', '').split(';')[0] != 'text/html':
            raise ValueError('Expected Qiuwen HTML')
        data = bytearray()
        for chunk in response.iter_bytes():
            if len(chunk) + len(data) > 2_000_000:
                raise ValueError('Oversize Qiuwen page')
            data.extend(chunk)
    return BeautifulSoup(data.decode('utf-8'), 'html.parser')


def fetch(client, day: date) -> list[dict]:
    stamp = day.isoformat()
    if stamp not in DATES:
        return []
    if not any(GRANT in root.get_text(strip=True) for root in _page(client, ARCHIVE).select('.mw-parser-output')):
        raise PermissionError('Qiuwen publisher web-text grant missing')
    rows = []
    for story in STORIES:
        if story.first_web[:10] != stamp:
            continue
        paragraphs = _page(client, story.url).select('.mw-parser-output p')
        text = '\n\n'.join(paragraphs[i].get_text().strip() for i in story.paragraphs if i < len(paragraphs))
        row = dict(_metadata(story), text=text)
        if not reviewed_row(row):
            raise ValueError('Qiuwen historical excerpt mismatch')
        rows.append(row)
    return rows


def _edition_metadata(month, s):
    fragment = '#' + quote(s.title)
    receipt = OLD + s.revision + fragment
    changes = 'Complete narrative paragraphs with links rendered as text; figure and caption excluded.'
    return dict(key=s.key(month), edition_month=month, title=s.title,
                source=SOURCE, publisher='《求闻》编译组', author=s.author, url=s.url + fragment,
                index_url=ARCHIVE, revision=s.revision, revision_url=receipt, text_sha256=s.digest,
                material='full_text', body_complete=True, license='CC-BY-SA-3.0', license_url=CC,
                rights_url=OLD + '56700034', rights_scope='Publisher web text only, not images or captions',
                use_status='open_license', changes=changes,
                attribution=f'{s.title} — {s.author}，{SOURCE}，{month}期. {receipt}. CC BY-SA 3.0: {CC}. {changes}',
                evidence_basis='Publisher index proves edition month only. Canonical HTML as retrieved, matched permanent revision locator and audited narrative SHA; no claim this wording was visible in the edition month.')


def reviewed_edition_row(row):
    if (not isinstance(row, dict) or not isinstance(row.get('edition_month'), str)
            or not isinstance(row.get('text'), str) or row.get('body_complete') is not True
            or 'date' in row or 'published_at' in row):
        return False
    month = row['edition_month']
    return any(s.key(month) == row.get('key') and sha256(row['text'].encode()).hexdigest() == s.digest
               and all(row.get(k) == v for k, v in _edition_metadata(month, s).items())
               for s in EDITIONS.get(month, ()))


def edition(client, month: str, *, keys=None) -> list[dict]:
    requested = edition_keys(month) if keys is None else set(keys)
    stories = [s for s in EDITIONS.get(month, ()) if s.key(month) in requested]
    if not stories:
        return []
    hub = _page(client, ARCHIVE)
    if not any(GRANT in root.get_text(strip=True) for root in hub.select('.mw-parser-output')):
        raise PermissionError('Qiuwen publisher web-text grant missing')
    label = f'2019年{int(month[-2:])}月'
    pages = {}
    rows = []
    for s in stories:
        if not any(label in tr.stripped_strings and (s.index_title or s.title) in tr.stripped_strings
                   and any(HOST + a['href'] == s.url for a in tr.select('a[href]')) for tr in hub.select('tr')):
            raise ValueError('Qiuwen edition listing changed')
        if s.url not in pages:
            pages[s.url] = _page(client, s.url)
        rows.append(_edition_row(pages[s.url], month, s))
    return rows


def _edition_row(page, month, s):
    permalink, = page.select('#t-permalink a[href]')
    if not permalink['href'].endswith('&oldid=' + s.revision):
        raise ValueError('Qiuwen canonical revision changed')
    heading, = [p for p in page.select('.article > .title-info > .main-title')
                if p.get_text(strip=True) == p.get('id') == s.title]
    body, = heading.parent.parent.select(':scope > .main-content')
    for decoration in body.select(':scope > figure, :scope > .divider:empty'):
        decoration.decompose()
    parts = body.find_all('p', recursive=False)
    if not parts:
        raise ValueError('Missing Qiuwen article paragraphs')
    if s.dispatch_credit or s.author == '本刊讯':
        if not parts[0].b or parts[0].b.get_text(strip=True) != (s.dispatch_credit or s.author):
            raise ValueError('Missing collective byline')
    elif parts[0].get_text(strip=True) != '作者：' + s.author:
        raise ValueError('Missing signed byline')
    text = '\n\n'.join(p.get_text().strip() for p in parts)
    for p in parts:
        p.decompose()
    row = dict(_edition_metadata(month, s), text=text)
    if body.get_text(strip=True) or not reviewed_edition_row(row):
        raise ValueError('Unreviewed Qiuwen edition prose')
    return row

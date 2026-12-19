from datetime import date
import unittest

import httpx
import history.qiuwen as q


# Opening paragraph, 《求闻》上海, rev 53981456, CC BY-SA 3.0; inline links flattened.
OPENING = '【《求闻》上海4月12日讯】 2019年4月10日，事件视界望远镜团队（Event Horizon Telescope Collaboration，下简称EHT团队）向世界宣布，该团队利用位于东半球的多个射电望远镜，成功拍摄了位于M87中心的特大质量黑洞，公布了黑洞的“照片”，并在开放获取杂志《天体物理学杂志快报》（The Astrophysical Journal Letters）发表了与之相关的六篇论文，以CC BY 3.0许可协议授权。'


class TestQiuwen(unittest.TestCase):
    def fetch(self, grant=q.GRANT, opening=OPENING):
        def serve(req):
            self.assertEqual(req.method, 'GET')
            self.assertIn(str(req.url), q.ALLOWED_URLS)
            inner = grant if str(req.url) == q.ARCHIVE else '<p>x</p>' * 3 + f'<p>{opening}</p><p>excluded</p>'
            return httpx.Response(200, text=f'<div class="mw-parser-output">{inner}</div>', headers={'Content-Type': 'text/html'})
        with httpx.Client(transport=httpx.MockTransport(serve)) as client:
            return q.fetch(client, date(2019, 4, 12))

    def test_excerpt_and_provenance(self):
        row, = self.fetch()
        self.assertEqual(row['text'], OPENING)
        self.assertEqual(row['source'], '《求闻》')
        self.assertTrue(q.reviewed_row(row))
        for field in ('text', 'author', 'license', 'revision_url', 'body_complete', 'material', 'published_at'):
            self.assertFalse(q.reviewed_row(dict(row, **{field: 'changed'})), field)

    def test_drift_and_generic_footer(self):
        with self.assertRaises(ValueError):
            self.fetch(opening=OPENING + '!')
        with self.assertRaises(PermissionError):
            self.fetch(grant='CC BY-SA 3.0')

    def test_unreviewed_date_never_fetches(self):
        self.assertEqual(q.fetch(None, date(2019, 1, 1)), [])

    def test_edition_without_review_never_fetches(self):
        self.assertEqual(q.edition(None, '2019-12'), [])
        self.assertEqual(q.edition(None, '2019-02', keys=set()), [])
        self.assertEqual(q.edition(None, '2019-02', keys=q.edition_keys('2019-01')), [])

    def test_edition_article_boundaries(self):
        from unittest.mock import patch
        from hashlib import sha256

        month = '2019-02'
        text = '本刊讯　首段。\n\n末段。'
        s, other = q.EDITIONS[month]
        s = s._replace(digest=sha256(text.encode()).hexdigest())
        hub = (f'<div class="mw-parser-output">{q.GRANT}</div><table><tr><td>2019年2月</td>'
               f'<td><a href="{s.url.removeprefix(q.HOST)}">{s.title}</a></td></tr></table>')
        page = (f'<div id="t-permalink"><a href="/w/index.php?title=x&amp;oldid={s.revision}"></a></div>'
                f'<div class="article"><div class="title-info"><p class="main-title" id="{s.title}">{s.title}</p></div>'
                '<div class="main-content"><figure>照片说明</figure><p><b>本刊讯</b>　首段。</p><p>末段。</p></div></div>'
                '<div class="article"><p>邻文</p></div>')
        pages = {q.ARCHIVE: hub, s.url: page}
        calls = []
        def serve(req):
            calls.append(str(req.url))
            return httpx.Response(200, text=pages[str(req.url)], headers={'Content-Type': 'text/html'})
        with patch.dict(q.EDITIONS, {month: (s, other)}), httpx.Client(transport=httpx.MockTransport(serve)) as client:
            key = f'qiuwen:edition:{month}:{s.title}'
            other_key = f'qiuwen:edition:{month}:{other.title}'
            self.assertEqual(q.edition_keys(month), {key, other_key})
            row, = q.edition(client, month, keys={key})
            self.assertEqual(row['key'], key)
            self.assertEqual(calls, [q.ARCHIVE, s.url])
            calls.clear()
            other_text = text.replace('末段。', '邻文末段。')
            other = other._replace(digest=sha256(other_text.encode()).hexdigest())
            q.EDITIONS[month] = (s, other)
            pages[q.ARCHIVE] = hub.replace('</tr>', f'<td>{other.title}</td></tr>')
            pages[s.url] += page[page.index('<div class="article">'):].replace(s.title, other.title).replace('末段。', '邻文末段。')
            both = q.edition(client, month)
            self.assertEqual([r['text'] for r in both], [text, other_text])
            self.assertEqual([r['key'] for r in both], [key, other_key])
            self.assertEqual(calls, [q.ARCHIVE, s.url])
            self.assertEqual(row['text'], text)
            self.assertTrue(q.reviewed_edition_row(row))
            for field in ('date', 'published_at'):
                self.assertNotIn(field, row)
                self.assertFalse(q.reviewed_edition_row(dict(row, **{field: '2019-02-01'})))
            for changed in (page.replace('末段。', ''), page.replace('末段。</p>', '末段。</p><aside>续文</aside>'),
                            page.replace(s.revision, '1')):
                pages[s.url] = changed
                with self.assertRaises(ValueError):
                    q.edition(client, month, keys={key})

    def test_signed_feature_requires_its_own_credit(self):
        from bs4 import BeautifulSoup
        from hashlib import sha256
        from unittest.mock import patch

        month = '2019-04'
        story, = q.EDITIONS[month]
        for credit in ('作者：Walter Grassroot', '作者：Another author'):
            text = credit + '\n\n正文。'
            s = story._replace(digest=sha256(text.encode()).hexdigest())
            page = BeautifulSoup(f'<div id="t-permalink"><a href="/w/index.php?title=x&amp;oldid={s.revision}"></a></div>'
                                 f'<div class="article"><div class="title-info"><p class="main-title" id="{s.title}">{s.title}</p></div>'
                                 f'<div class="main-content"><p>{credit}</p><figure>旁注</figure><p>正文。</p></div></div>', 'html.parser')
            with patch.dict(q.EDITIONS, {month: (s,)}):
                if credit != '作者：Walter Grassroot':
                    with self.assertRaisesRegex(ValueError, 'signed byline'):
                        q._edition_row(page, month, s)
                else:
                    row = q._edition_row(page, month, s)
                    self.assertEqual(row['author'], 'Walter Grassroot')
                    self.assertEqual(row['text'], text)
                    self.assertIn('Walter Grassroot', row['attribution'])

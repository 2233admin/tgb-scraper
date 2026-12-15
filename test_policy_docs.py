import json
import unittest

from nmd_runtime.policy_docs import INDEX, collect


URL = 'https://www.gov.cn/zhengce/202612/content_123.htm'
META = '<meta name="manuscriptId" content="123"><meta name="firstpublishedtime" content="2026-12-02-12:00:00"><h1 id="ti">示例意见</h1>'


class PolicyDocsTest(unittest.TestCase):
    def read_body(self, body, *, meta=META, url=URL):
        requests = []

        def fetch(target, *, form=None, limit):
            requests.append(target)
            if requests == [INDEX]:
                return json.dumps([dict(TITLE='示例意见', URL=url, DOCRELPUBTIME='2026-12-02'), {}]).encode()
            self.assertEqual(requests, [INDEX, URL])
            return (meta + body).encode()

        return collect(fetch)

    def test_html_scope(self):
        body = ('<div id="UCAP-CONTENT"><h2>第一章</h2><p>落实<strong>责任</strong>。</p>'
                '<nav>菜单</nav><p>自发布之日起施行。</p><a href="a.pdf">下载</a></div><p>相关解读</p>')
        row = self.read_body(body)
        self.assertEqual((row['source_id'], row['status'], row['text']),
                         ('123', 'full_text', '第一章\n落实责任。\n自发布之日起施行。'))
        self.assertTrue(row['attachment_links_present'])
        self.assertFalse(row['attachments_read'])

    def test_directory(self):
        for body in ('<p>仅为政策解读。</p>', '<div id="UCAP-CONTENT"><img src="1.jpg"></div>',
                     '<div id="UCAP-CONTENT"><p>正文详见附件。</p><a href="a.pdf">文件。</a></div>',
                     '<div id="UCAP-CONTENT"><p>被截断的文本。</p>'):
            row = self.read_body(body)
            self.assertEqual(row['status'], 'directory_only')
            self.assertTrue(row['reason'])
            self.assertNotIn('text', row)

    def test_mismatched_identity(self):
        for value in ('123', '2026-12-02', '示例意见'):
            row = self.read_body('<div id="UCAP-CONTENT">不可采用。</div>', meta=META.replace(value, 'other'))
            self.assertEqual(row['status'], 'directory_only')

    def test_unapproved_detail_never_fetched(self):
        for url in (URL.replace('https:', 'http:'), URL.replace('gov.cn/', 'gov.cn@evil.invalid/'),
                    URL + '?redirect=1', URL.replace('zhengce/', 'home/')):
            with self.assertRaisesRegex(ValueError, 'URL'):
                self.read_body('', url=url)

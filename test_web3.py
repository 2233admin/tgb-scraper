from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from nmd_runtime import web3


class Web3Checks(TestCase):
    def test_offline_excerpt_survives_failed_refresh(self):
        doc = '---\ntitle: "Gas 与费用"\nlang: zh\n---\n## 什么是 Gas？ {#what-is-gas}\n\n这里是计算工作量单位的定义。\n'
        with TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.object(web3, 'fetch', return_value=doc.encode()):
                self.assertTrue(web3.sync(root, ['gas'])['ok'])
                web3.sync(root, ['gas'])
            with patch.object(web3, 'fetch', return_value=b'<html>not a document</html>'):
                self.assertFalse(web3.sync(root, ['gas'])['ok'])
            with patch.object(web3, 'fetch', side_effect=AssertionError('offline network call')):
                rows = web3.search(root, '计算工作量')['items']
                self.assertEqual([(r['kind'], r['source_time']) for r in rows], [('reference', None)])
                self.assertIn('计算工作量单位', web3.dialog(root, 'Gas 是什么？')['message'])
                self.assertEqual(web3.search(root, 'Gas', region='china')['items'], [])

    def test_foreign_wire_url_not_attributed_to_publisher(self):
        xml = b'<rss><channel><title>PANews RSS</title><item><title>Update</title><link>https://example.org/story</link><pubDate>Tue, 01 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>'
        with TemporaryDirectory() as folder, patch.object(web3, 'fetch', return_value=xml):
            self.assertFalse(web3.sync(Path(folder), ['panews'])['ok'])
            self.assertEqual(web3.search(Path(folder), '')['items'], [])

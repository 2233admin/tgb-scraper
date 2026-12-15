import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from nmd_runtime import china_news as news


def search_page(title):
    def item(n, title):
        return dict(title=[title], createtime='2026-10-01 12:13:14', url=f'http://www.chinanews.com.cn/cj/2026/10-01/{n}.shtml')
    docs = [item(1, title), item(2, '美国批准新的比特币ETF'), item(3, '北京举办旅游展'), item(4, '香港金管局回应离岸人民币稳定币')]
    fields = dict(q='虚拟货币', pageNum=1, pageSize=10, totalNum=len(docs), docArr=docs)
    return ('<html><title>中新搜索</title><script>\n' + ''.join(f'var {k} = {json.dumps(v)};\n' for k,v in fields.items()) + '</script></html>').encode()


class ChinaNewsTests(unittest.TestCase):
    def test_replay_revision_scope_and_local_query(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for title, expected in [('中国人民银行谈稳定币', (1, 0)), ('中国人民银行谈稳定币', (0, 0)), ('中国人民银行提示稳定币风险', (0, 1))]:
                with patch.object(news, 'SOURCES', {'crypto-search': ('crypto', news.SEARCH_URLS[0])}), patch.object(news, 'get', return_value=search_page(title)):
                    result = news.sync(root)['sources'][0]
                self.assertEqual((result['new'], result['revised']), expected)
            rows = news.lookup(root, 'crypto', '稳定币')['items']
            self.assertEqual([(row['title'], row['version']) for row in rows], [('中国人民银行提示稳定币风险', 2)])
            self.assertEqual(news.lookup(root, 'crypto', '美国')['items'], [])
            self.assertEqual(news.lookup(root, 'finance', '')['items'], [])
            with patch.object(news, 'get', return_value=b'<html>upstream error</html>'):
                self.assertFalse(news.sync(root)['ok'])
            self.assertEqual(news.lookup(root, 'crypto', '')['items'], rows)

    def test_finance_cross_border_not_foreign_only(self):
        def item(n, title):
            return f'<item><title>{title}</title><link>https://www.chinanews.com.cn/cj/2026/10-01/{n}.shtml</link><pubDate>Thu, 01 Oct 2026 10:00:00 +0800</pubDate></item>'
        data = ('<rss><channel><title>中新网财经新闻</title>' + item(4, '欧盟出台新规 中国商务部回应') + item(5, '美国失业率上升') + '</channel></rss>').encode()
        rows = news.parse_rss(data)
        self.assertEqual([r[1] for r in rows], ['欧盟出台新规 中国商务部回应'])

    def test_empty_local_does_not_create_store(self):
        with TemporaryDirectory() as tmp:
            self.assertEqual(news.lookup(Path(tmp), 'finance', '')['items'], [])
            self.assertEqual(list(Path(tmp).iterdir()), [])

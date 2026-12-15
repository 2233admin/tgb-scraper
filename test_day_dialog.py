import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from nmd_runtime import day_dialog, history_download as history


class DayDialog(unittest.TestCase):
    request = '把 2024 年 1 月 5 日的龙虎榜下载下来'

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.remote = self.enterContext(patch.object(history, '_get', side_effect=AssertionError('network')))

    def handle(self, text, confirm=None, offline=False):
        result = day_dialog.handle(self.root, text, offline=offline, confirm=confirm)
        json.dumps(result, allow_nan=False)
        return result

    def test_catalog_and_preview(self):
        result = self.handle('有哪些历史来源', offline=True)
        self.assertEqual((result['domain'], result['kind'], result['status']), ('history', 'sources', 'ok'))
        self.assertEqual(len(result['sources']), 11)
        for item in result['sources']:
            for name in (item['id'], item['name']):
                preview = self.handle(f"下载 {name} {item['example_date']}")
                self.assertEqual(preview['status'], 'needs_confirmation')
                self.assertIn(item['id'], preview['message'])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_no_inferred_authorization(self):
        for text in ('分析2024-01-05的龙虎榜', '不要下载2024-01-05的龙虎榜'):
            self.assertIsNone(self.handle(text, self.fail))
        for body in ('龙虎榜', '2024-01-05', '2024-01-05至2024-01-06龙虎榜',
                     '2024-01-05龙虎榜和策略研报', '2024-02-30龙虎榜', '2999-01-05龙虎榜',
                     '2024-1-5龙虎榜', '2024-01-05 FOMC'):
            self.assertEqual(self.handle('下载' + body, self.fail)['status'], 'error')
        self.assertEqual(self.handle(self.request, self.fail, offline=True)['status'], 'error')
        self.assertEqual(self.handle(self.request, lambda _: False)['status'], 'cancelled')
        self.assertEqual(self.handle(self.request, lambda _: None)['status'], 'needs_confirmation')
        self.assertEqual(list(self.root.iterdir()), [])

    def test_saved_readback_and_damaged_receipt(self):
        source = 'eastmoney-longhu'
        fixture = dict(url='https://datacenter-web.eastmoney.com/fixture', records=[{'date':'2024-01-05'}], scope='当页', complete=False)
        consent = Mock(return_value=True)
        fixture['records'] = [dict(date='2024-01-05', title=f'样本{i}') for i in range(4)]
        with patch.dict(history.SOURCES, {source: ('东方财富龙虎榜', '2024-01-05', lambda *_: fixture)}):
            saved = self.handle(self.request, consent)
        consent.assert_called_once()
        self.assertIn(source, consent.call_args.args[0])
        self.assertIn('2024-01-05', consent.call_args.args[0])
        self.assertEqual(saved['status'], 'ok')
        self.assertEqual(saved['preview'], fixture['records'][:3])
        self.assertNotIn('records', saved)
        self.assertNotIn('样本3', saved['message'])
        for value in (saved['path'], fixture['url'], '4 条', '当页', '部分', saved['fetched_at'], '预览', '样本2'):
            self.assertIn(value, saved['message'])
        cached = self.handle(self.request, self.fail, offline=True)
        self.assertEqual(cached['sha256'], saved['sha256'])
        path = self.root / saved['path']
        path.write_text('{}')
        self.assertEqual(self.handle(self.request, self.fail)['status'], 'error')
        self.assertEqual(path.read_text(), '{}')

    def test_mismatched_readback_is_not_success(self):
        for field in ('count', 'sha256'):
            doc = dict(count=1, sha256='a', records=[{}])
            with patch.object(history, 'download', return_value=doc | {field: 2}), patch.object(history, 'read_day', return_value=doc):
                result = self.handle(self.request, lambda _: True)
                self.assertEqual(result['reason'], 'readback_failed')

import json
import unittest
from nmd_runtime.flash_news import parse_flash


class FlashTests(unittest.TestCase):
    def test_only_eligible_mainland_report_from_current_batch(self):
        record = dict(id=17, uri='https://wallstreetcn.com/livenews/17', title='内盘期货收盘',
                      content_text='某合约收盘走高。', is_priced=False, content_more='',
                      channels=['a-stock-channel'], display_time=1733220000)
        rows = [dict(record, title='海外市场', content_text='纽约黄金收涨。'),
                dict(record, is_priced=True), dict(record, content_more='continued'), record]
        result = parse_flash(json.dumps(dict(code=20000, data=dict(items=rows))).encode())
        self.assertEqual(result['text'], record['content_text'])
        self.assertEqual(result['url'], record['uri'])
        with self.assertRaises(ValueError):
            parse_flash(json.dumps(dict(code=20000, data=dict(items=rows[:-1]))).encode())

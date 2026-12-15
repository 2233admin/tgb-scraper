import json
import unittest
from datetime import date, timedelta
from urllib.parse import parse_qs, urlsplit

from nmd_runtime.history_market import SOURCES, HOSTS


class MarketHistory(unittest.TestCase):
    day = date(2024, 1, 2)

    def fetch(self, key, payload, day=None):
        urls = []

        def get(url):
            urls.append(url)
            return json.dumps(payload).encode()

        result = SOURCES[key][2](day or self.day, get)
        self.assertEqual(urls, [result['url']])
        self.assertIn(urlsplit(urls[0]).hostname, HOSTS)
        return result

    def test_reports(self):
        for key, endpoint, qtype in [('eastmoney-industry', 'list', '1'), ('eastmoney-strategy', 'jg', '2')]:
            row = dict(publishDate='2024-01-02 23:59:59', infoCode='R1', title='报告')
            payload = dict(hits=1, TotalPage=1, pageNo=1, data=[row])
            result = self.fetch(key, payload)
            url = urlsplit(result['url'])
            self.assertEqual(url.path, '/report/' + endpoint)
            self.assertEqual(parse_qs(url.query), dict(beginTime=['2024-01-02'], endTime=['2024-01-02'], pageNo=['1'], pageSize=['50'], qType=[qtype]))
            self.assertEqual(result['records'], [dict(date='2024-01-02', source_id='R1', title='报告')])
            self.assertTrue(result['complete'])
            with self.assertRaises(ValueError):
                self.fetch(key, payload, self.day + timedelta(days=1))
            del row['infoCode']
            with self.assertRaises(ValueError):
                self.fetch(key, payload)

    def test_trade_date(self):
        row = dict(SECURITY_CODE='000564', TRADE_DATE='2024-01-02 00:00:00', TRADE_ID=11,
                   SECURITY_NAME_ABBR='供销大集', EXPLANATION='原因一', BILLBOARD_NET_AMT=-240)
        rows = [row, dict(row, TRADE_ID=12, EXPLANATION='原因二')]
        payload = dict(success=True, result=dict(count=2, pages=1, data=rows))
        result = self.fetch('eastmoney-longhu', payload)
        self.assertEqual(result['records'][0], dict(date='2024-01-02', security_code='000564', source_id='11',
                                                   name='供销大集', reason='原因一', billboard_net_amt=-240))
        self.assertEqual(result['records'][1]['source_id'], '12')
        self.assertTrue(result['complete'])
        with self.assertRaises(ValueError):
            self.fetch('eastmoney-longhu', payload, self.day - timedelta(days=1))
        row['SECURITY_CODE'] = 564
        with self.assertRaises(ValueError):
            self.fetch('eastmoney-longhu', payload)

    def test_pages(self):
        rows = [dict(id=n + 1, publishDate='2024-01-02', title=str(n)) for n in range(51)]
        first = dict(hits=51, TotalPage=2, pageNo=1, data=rows[:50])
        last = dict(first, pageNo=2, data=rows[50:])

        def download(first, last):
            def get(url):
                number, = parse_qs(urlsplit(url).query)['pageNo']
                return json.dumps({'1': first, '2': last}[number]).encode()
            return SOURCES['eastmoney-strategy'][2](self.day, get)

        result = download(first, last)
        self.assertEqual([r['source_id'] for r in result['records']], [str(n + 1) for n in range(51)])
        self.assertEqual(len(result['page_urls']), 2)
        for bad in [dict(last, hits=52), dict(last, data=rows[:1]), dict(last, data=[]),
                    dict(last, data=[dict(rows[-1], publishDate='2024-01-03')]), dict(last, pageNo=1)]:
            with self.assertRaises(ValueError):
                download(first, bad)
        with self.assertRaisesRegex(ValueError, 'limit'):
            download(dict(first, hits=2001, TotalPage=41), last)

    def test_gld(self):
        quote = dict(open=[2], high=[3], low=[1], close=[2.5], volume=[100])
        meta = dict(symbol='GLD', exchangeTimezoneName='America/New_York', dataGranularity='1d')
        bar = dict(meta=meta, timestamp=[1704205800], indicators=dict(quote=[quote]))
        payload = dict(chart=dict(error=None, result=[bar]))
        result = self.fetch('yahoo-gld', payload)
        self.assertEqual(result['records'], [dict(date='2024-01-02', symbol='GLD', open=2, high=3, low=1, close=2.5, volume=100)])
        for field, value in [(bar, {'timestamp': [1704153600]}), (meta, {'symbol': 'SLV'}), (quote, {'close': [None]}), (quote, {'volume': [42, 43]})]:
            original = field.copy()
            field.update(value)
            with self.assertRaises(ValueError):
                self.fetch('yahoo-gld', payload)
            field.update(original)

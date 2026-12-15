import json
import unittest
from datetime import date, timedelta
from urllib.error import HTTPError

from nmd_runtime.struct_cffex import fetch_cffex


HOST = 'http://www.cffex.com.cn'
DAY = date(2026, 12, 9)
DAILY = HOST + '/sj/hqsj/rtj/202612/09/index.xml'
MASTER = HOST + '/sj/jycs/202612/09/index.xml'
CALENDAR = HOST + '/sj/jyrl/202612/index_6782.xml'

# Selected fields from the 2026-12-09 official daily bulletin. Blank is not zero.
BULLETIN = b'''<dailydatas><dailydata>
<productid>IF</productid><instrumentid>IF2612</instrumentid><tradingday>20261209</tradingday>
<openprice>3978.8</openprice><highestprice>3988.4</highestprice><lowestprice>3960</lowestprice>
<closeprice>3974.8</closeprice><settlementprice>3980.4</settlementprice><volume>50768</volume>
<openinterest>122550</openinterest><expiredate/></dailydata><dailydata>
<productid>IO</productid><instrumentid>IO2612-C-4000</instrumentid><tradingday>20261209</tradingday>
<openprice>42.6</openprice><highestprice>42.6</highestprice><lowestprice>28.8</lowestprice>
<closeprice>33</closeprice><settlementprice>33</settlementprice><volume>9874</volume>
<openinterest>8832</openinterest><expiredate/></dailydata><dailydata>
<productid>IO</productid><instrumentid>IO2612-C-5600</instrumentid><tradingday>20261209</tradingday>
<openprice/><highestprice/><lowestprice/><closeprice>0.2</closeprice><settlementprice>0.2</settlementprice>
<volume>0</volume><openinterest>1909</openinterest><expiredate/></dailydata><dailydata>
<productid>HO</productid><instrumentid>HO2612-C-2450</instrumentid><tradingday>20261209</tradingday>
</dailydata></dailydatas>'''


def parameters(symbols, end='20261218'):
    return ('<tradeproperty>' + ''.join(
        f'<INDEX><TRADING_DAY>20261209</TRADING_DAY><PRODUCT_ID>{s[:2]}</PRODUCT_ID>'
        f'<INSTRUMENT_ID>{s}</INSTRUMENT_ID><INSTRUMENT_MONTH>{s[2:6]}</INSTRUMENT_MONTH>'
        f'<END_TRADING_DAY>{end}</END_TRADING_DAY></INDEX>' for s in symbols
    ) + '</tradeproperty>').encode()


SYMBOLS = ('IF2612', 'IO2612-C-4000', 'IO2612-C-5600')


class Fetch:
    def __init__(self, **unused):
        self.responses = {DAILY: BULLETIN, MASTER: parameters(SYMBOLS)}
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        raw = self.responses.get(url, HTTPError(url, 404, 'Not Found', {}, None))
        if isinstance(raw, Exception):
            raise raw
        return raw


class CffexTests(unittest.TestCase):
    def test_captured_bulletin_roundtrip(self):
        fetch = Fetch()
        rows = json.loads(json.dumps(fetch_cffex(fetch, DAY + timedelta(days=1)), allow_nan=False))
        self.assertEqual(fetch.calls, [DAILY.replace('/09/', '/10/'), DAILY, MASTER])
        self.assertEqual({r['date'] for r in rows}, {'2026-12-09'})
        self.assertEqual({r['symbol'] for r in rows}, set(SYMBOLS))
        values = {(r['symbol'], r['field']): r for r in rows}
        self.assertEqual(len(rows), len(values))
        for symbol, prices in zip(SYMBOLS, [
            (3978.8, 3988.4, 3960, 3974.8, 3980.4, 50768, 122550),
            (42.6, 42.6, 28.8, 33, 33, 9874, 8832),
            (None, None, None, 0.2, 0.2, 0, 1909),
        ]):
            for field, value in zip(('open', 'high', 'low', 'close', 'settlement', 'volume', 'open_interest'), prices):
                if value is None:
                    self.assertNotIn((symbol, field), values)
                else:
                    unit = 'contracts' if field in ('volume', 'open_interest') else 'points'
                    r = values[symbol, field]
                    self.assertEqual((r['value'], r['unit'], r['source_url']), (value, unit, DAILY))
            r = values[symbol, 'expiry']
            self.assertEqual((r['value'], r['unit'], r['source_url']), ('2026-12-18', 'date', MASTER))
        self.assertEqual(len(rows), 21)

    def test_unknown_newer_report_never_falls_back(self):
        newer = DAILY.replace('/09/', '/10/')
        for problem in (HTTPError(newer, 403, 'Forbidden', {}, None), TimeoutError('timeout'),
                        b'<html>Not found</html>', b'<dailydatas/>', b'<broken', BULLETIN):
            with self.subTest(problem=repr(problem)[:40]):
                fetch = Fetch()
                fetch.responses[newer] = problem
                with self.assertRaisesRegex(ValueError, newer):
                    fetch_cffex(fetch, DAY + timedelta(days=1))
                self.assertEqual(fetch.calls, [newer])

    def test_missing_reports_have_a_finite_window(self):
        fetch = Fetch()
        fetch.responses.clear()
        with self.assertRaisesRegex(ValueError, 'no published.*2026-12-09'):
            fetch_cffex(fetch, DAY)
        self.assertEqual(len(fetch.calls), len(set(fetch.calls)))
        self.assertLessEqual(len(fetch.calls), 31)

    def test_damaged_report_is_not_a_partial_success(self):
        for before, after in [(b'3978.8', b'NaN'), (b'50768', b'1.5'), (b'122550', b'-1'),
                              (b'IO2612-C-4000', b'IO2612-C-5600'), (b'IF2612', b'IO2612-P-4000'),
                              (b'<volume>9874</volume>', b''), (b'20261209', b'20261208')]:
            with self.subTest(after=after):
                fetch = Fetch()
                fetch.responses[DAILY] = BULLETIN.replace(before, after, 1)
                with self.assertRaisesRegex(ValueError, DAILY):
                    fetch_cffex(fetch, DAY)
                self.assertEqual(fetch.calls, [DAILY])

    def test_holiday_shift_and_conflicting_evidence(self):
        # The June 17 trading-parameters file lists June 22, not Friday June 19.
        fetch = Fetch()
        daily = DAILY.replace('202612/09', '202606/17')
        master = MASTER.replace('202612/09', '202606/17')
        def june(raw):
            return raw.replace(b'20261209', b'20260617').replace(b'2612', b'2606')
        fetch.responses[daily] = june(BULLETIN)
        fetch.responses[master] = june(parameters(SYMBOLS, '20260622'))
        day = date(2026, 6, 17)
        rows = fetch_cffex(fetch, day)
        self.assertEqual({r['value'] for r in rows if r['field'] == 'expiry'}, {'2026-06-22'})
        fetch.responses[daily] = fetch.responses[daily].replace(b'<expiredate/>', b'<expiredate>20260619</expiredate>', 1)
        with self.assertRaisesRegex(ValueError, 'conflict'):
            fetch_cffex(fetch, day)

    def test_calendar_only_confirms_the_named_series(self):
        fetch = Fetch()
        del fetch.responses[MASTER]
        fetch.responses[CALENDAR] = '''<docs>
        <doc><pubdate>2026-12-18</pubdate><title><![CDATA[ IO2612月份合约最后交易日]]></title></doc>
        <doc><pubdate>2026-11-20</pubdate><title> IF2611最后交易日</title></doc>
        <doc><pubdate>2026-12-10</pubdate><title> IF2612上市</title></doc></docs>'''.encode()
        rows = fetch_cffex(fetch, DAY)
        dates = [(r['symbol'], r['value'], r['source_url']) for r in rows if r['unit'] == 'date']
        self.assertCountEqual(dates, [(s, '2026-12-18', CALENDAR) for s in SYMBOLS if s.startswith('IO')])
        self.assertEqual(fetch.calls.count(CALENDAR), 1)

    def test_no_date_when_primary_sources_do_not_confirm_one(self):
        fetch = Fetch()
        fetch.responses[MASTER] = parameters(['IO2612-P-4000'])
        rows = fetch_cffex(fetch, DAY)
        self.assertTrue(rows)
        self.assertFalse(any(r['unit'] == 'date' for r in rows))

    def test_wrong_master_not_trusted(self):
        for before, after in [(b'20261209', b'20261208'), (b'20261218', b'20261232'),
                              (b'20261218', b'20261120'), (b'<PRODUCT_ID>IF', b'<PRODUCT_ID>IO')]:
            with self.subTest(after=after):
                fetch = Fetch()
                fetch.responses[MASTER] = fetch.responses[MASTER].replace(before, after, 1)
                with self.assertRaisesRegex(ValueError, MASTER):
                    fetch_cffex(fetch, DAY)

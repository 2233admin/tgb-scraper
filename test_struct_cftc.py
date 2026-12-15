import json
import unittest
from datetime import date
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from nmd_runtime.struct_cftc import fetch_cftc


# Selected fields from the official US-CFTC-ES.json sample, preserving Socrata's string counts.
REPORT = {
    'cftc_contract_market_code': '13874A', 'futonly_or_combined': 'FutOnly',
    'report_date_as_yyyy_mm_dd': '2026-12-01T00:00:00.000',
    'asset_mgr_positions_long': '1151873', 'asset_mgr_positions_short': '220517',
    'lev_money_positions_long': '181845', 'lev_money_positions_short': '430205',
    'dealer_positions_long_all': '162399', 'dealer_positions_short_all': '978498',
    'other_rept_positions_long': '66190', 'other_rept_positions_short': '58181',
    'nonrept_positions_long_all': '267401', 'nonrept_positions_short_all': '142307',
}


class CftcTests(unittest.TestCase):
    def test_official_report(self):
        fetch = Mock(return_value=json.dumps([REPORT]).encode())
        rows = fetch_cftc(fetch, date(2026, 12, 2))
        url, = fetch.call_args.args
        parts = urlsplit(url)
        self.assertEqual((parts.scheme, parts.netloc, parts.path),
                         ('https', 'publicreporting.cftc.gov', '/resource/gpe5-46if.json'))
        self.assertEqual(parse_qs(parts.query), {
            '$limit': ['1'], '$order': ['report_date_as_yyyy_mm_dd DESC'],
            'cftc_contract_market_code': ['13874A'],
            '$where': ["report_date_as_yyyy_mm_dd <= '2026-12-02T00:00:00.000'"],
        })
        expected = {'asset_manager': (1151873, 220517), 'leveraged_money': (181845, 430205),
                    'dealer': (162399, 978498), 'other_reportable': (66190, 58181),
                    'nonreportable': (267401, 142307)}
        self.assertEqual(len(rows), 15)
        self.assertEqual({r['field']: r['value'] for r in rows}, {
            f'{group}_{side}': value for group, (long, short) in expected.items()
            for side, value in [('long', long), ('short', short), ('net', long - short)]})
        for r in rows:
            self.assertEqual((r['symbol'], r['date'], r['unit'], r['source_url']),
                             ('13874A', '2026-12-01', 'contracts', url))
            self.assertIs(type(r['value']), int)
        self.assertEqual(rows[2]['source_field'], 'asset_mgr_positions_long - asset_mgr_positions_short')

    def test_untrusted_report(self):
        for changes in [{'cftc_contract_market_code': '13874B'}, {'futonly_or_combined': 'Combined'},
                        {'report_date_as_yyyy_mm_dd': '2026-12-03'}, {'asset_mgr_positions_long': None},
                        {'lev_money_positions_short': 1.2}, {'dealer_positions_long_all': True}]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                fetch_cftc(Mock(return_value=json.dumps([dict(REPORT, **changes)]).encode()), '2026-12-02')

    def test_empty_or_unexpected_response(self):
        self.assertEqual(fetch_cftc(Mock(return_value=b'[]'), '2020-01-01'), [])
        for body in (b'{}', b'[{}, {}]', b'[null]', b'not json'):
            with self.subTest(body=body), self.assertRaises(ValueError):
                fetch_cftc(Mock(return_value=body), '2020-01-01')

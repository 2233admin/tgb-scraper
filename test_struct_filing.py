from datetime import date
import json
import unittest
from unittest.mock import Mock, patch

from nmd_runtime import struct_filing as filing


class FilingTest(unittest.TestCase):
    def test_periods_and_original(self):
        cases = [
            ('第三季度', '项目 本报告期 本报告期比上年同期增减(%) 年初至报告期末 年初至报告期末比上年同期增减(%)', '100.11 3.08 1,200.22 1.96', '09-30', [('quarter', '07-01', '100.11'), ('ytd', '01-01', '1200.22')]),
            ('半年度', '主要会计数据 本报告期 (1-6月) 上年同期', '210.00 101.00 5.2', '06-30', [('ytd', '01-01', '210.00')]),
            ('第一季度', '项目 本报告期 上年同期', '100.11 41.22 3.4', '03-31', [('quarter', '01-01', '100.11'), ('ytd', '01-01', '100.11')]),
            ('年度', '主要会计数据 2025年 2024年', '501.00 300.00 9.1 250.00', '12-31', [('ytd', '01-01', '501.00')]),
        ]
        for kind, header, cells, end, expected in cases:
            with self.subTest(kind=kind):
                title = f'贵州茅台2025年{kind}报告'
                path = 'finalpage/2026-10-31/1225649896.PDF'
                item = dict(secName='贵州茅台', secCode='600519', announcementTime=1793376000000,
                            adjunctUrl=path, announcementTitle=title)
                index = [dict(item, announcementTitle=title+'摘要', adjunctUrl='invalid'), item]
                fetch = Mock(side_effect=[json.dumps(dict(announcements=index)).encode(), b'pdf'])
                text = f'600519 贵州茅台酒股份有限公司 2025年{kind}报告\n单位:元 币种:人民币\n{header}\n营业收入 {cells}'
                with patch.object(filing, '_front_pages', return_value=[text]):
                    rows = filing.fetch_filing(fetch, date(2026, 11, 1))
                self.assertEqual([(r['field'], r['period_start'], r['value']) for r in rows],
                                 [('revenue_'+k, '2025-'+start, v) for k, start, v in expected])
                for row in rows:
                    self.assertEqual((row['symbol'], row['date'], row['published_date'], row['source_url'], row['unit']),
                                     ('600519', '2025-'+end, '2026-10-31', filing.STATIC+path, 'CNY'))
                self.assertEqual(fetch.call_args.args, (filing.STATIC+path,))

import json
import unittest

from nmd_runtime.sec_quarters import collect


class CashflowTest(unittest.TestCase):
    def setUp(self):
        self.cik = '0000000123'
        self.ends = ['2023-09-30', '2023-12-31', '2024-03-31', '2024-06-30']
        self.forms = ['10-Q'] * 3 + ['10-K']
        self.acc = [f'0000000123-24-00000{i}' for i in range(4)]
        self.recent = dict(reportDate=self.ends, form=self.forms, accessionNumber=self.acc,
                           primaryDocument=[f'q{i}.htm' for i in range(4)])
        self.rows = [dict(start='2023-07-01', end=end, accn=self.acc[i], fy=2024,
                          fp=['Q1', 'Q2', 'Q3', 'FY'][i], form=self.forms[i], val=v)
                     for i, (end, v) in enumerate(zip(self.ends, [13, 30, 49, 80]))]
        self.capex = [dict(r, val=v) for r, v in zip(self.rows, [1, 3, 6, 10])]

    def get(self, url):
        if '/submissions/' in url:
            obj = dict(cik=self.cik, filings=dict(recent=self.recent))
        else:
            tag = url.split('/')[-1][:-5]
            rows = {'PaymentsToAcquirePropertyPlantAndEquipment': self.capex,
                    'NetCashProvidedByUsedInOperatingActivities': self.rows}[tag]
            obj = dict(cik=123, taxonomy='us-gaap', tag=tag, units=dict(USD=rows))
        return json.dumps(obj).encode()

    def test_direct_and_derived_evidence(self):
        self.rows.append(dict(self.rows[1], start='2023-10-01', val=17))
        result = collect(self.cik, self.get)
        self.assertEqual(len(result), 4)
        second = result['2023-10-01', self.ends[1]]
        self.assertEqual((second['ocf'], second['capex']), (17, 2))
        self.assertEqual([r['value'] for r in second['evidence']], [17, 3, 1])
        fourth = result['2024-04-01', self.ends[3]]
        self.assertEqual((fourth['ocf'], fourth['capex']), (31, 4))
        self.assertEqual(fourth['filing_url'], 'https://www.sec.gov/Archives/edgar/data/123/000000012324000003/q3.htm')
        for r, i in zip(fourth['evidence'], [3, 2, 3, 2], strict=True):
            self.assertEqual((r['accession'], r['end']), (self.acc[i], self.ends[i]))
            self.assertTrue(r['url'].endswith(f'/q{i}.htm'))

    def test_restatement_invalidates_both_differences(self):
        self.rows.append(dict(self.rows[1], val=31, accn=self.acc[3], form='10-K', fp='FY'))
        self.assertEqual(len(collect(self.cik, self.get)), 2)

    def test_mismatched_year_start_and_comparative(self):
        self.capex[3]['start'] = '2023-07-02'
        self.rows[1].update(accn=self.acc[2], frame='CY2023Q4')
        self.assertEqual(list(collect(self.cik, self.get)), [('2023-07-01', self.ends[0])])

    def test_invalid_document(self):
        self.recent['primaryDocument'][2] = '../other.htm'
        self.assertEqual(len(collect(self.cik, self.get)), 2)

    def test_cik_is_ascii(self):
        with self.assertRaises(ValueError):
            collect('１２３４５６７８９０', self.fail)

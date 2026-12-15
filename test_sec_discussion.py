import json
import unittest

from nmd_runtime.sec_discussion import explain

ROOT = 'https://www.sec.gov/Archives/edgar/data/42/'
FILING = ROOT + '000000004225000001/report.htm'
ACC = '0000000042-25-000002'
FOLDER = ROOT + ACC.replace('-', '') + '/'
META = 'https://data.sec.gov/submissions/CIK0000000042.json'
QUOTE = 'Capital expenditures for the three months ended September 30, 2025 increased due to equipment purchases.'
# Verbatim HTML fragment from dgunning/edgartools, tests/fixtures/html/issue1824/cdlx_form8-kx2025q2xex991.htm.
REAL_METRIC = '''<font style="color:#000000;font-family:'Times New Roman',serif;font-size:10pt;font-weight:400;line-height:120%;padding-left:14.5pt">Free Cash Flow, a non-GAAP metric, was $(3.4) million, compared to $(0.4) million in the second quarter of 2024.</font>'''


class DiscussionTests(unittest.TestCase):
    def setUp(self):
        self.meta = dict(form=['10-Q', '8-K'], accessionNumber=['0000000042-25-000001', ACC],
                         reportDate=['2025-09-30', '2025-10-15'], primaryDocument=['report.htm', '8k.htm'],
                         filingDate=['2025-10-16', '2025-10-15'], items=['', '2.02,9.01'])
        self.filing = ''
        self.exhibit = REAL_METRIC
        self.name = 'release.htm'
        self.typ = 'EX-99.1'
        self.called = []

    def get(self, url):
        self.called.append(url)
        if url == META:
            return json.dumps({'filings': {'recent': self.meta}}).encode()
        if url == FILING:
            return self.filing.encode()
        if url == FOLDER + ACC + '.txt':
            return (f'<DOCUMENT>\n<TYPE>{self.typ}\n<FILENAME>{self.name}\n<TEXT><h1>Issuer reports financial results</h1>{self.exhibit}</TEXT></DOCUMENT>').encode()
        self.fail('Unexpected URL: ' + url)

    def lookup(self, url=FILING):
        return explain('42', '2025-07-01', '2025-09-30', url, self.get)

    def test_filing_preferred(self):
        self.filing = '<div>' + QUOTE.replace('three months', '<span>three months</span>') + '</div>'
        self.assertEqual(self.lookup(), {'status': 'ok', 'quotes': [{'text': QUOTE, 'url': FILING, 'source': '10-Q'}]})
        self.assertEqual(self.called, [META, FILING])

    def test_release_fallback(self):
        self.filing = QUOTE.replace('three', 'nine')
        self.exhibit += '<p>' + QUOTE + '</p>'
        self.assertEqual(self.lookup()['quotes'], [{'text': QUOTE, 'url': FOLDER + self.name, 'source': '8-K Exhibit 99.1 earnings release'}])

    def test_no_attested_driver(self):
        for wrong in ('nine months', 'three and nine months', 'year', 'trailing twelve months'):
            with self.subTest(wrong=wrong):
                self.filing = QUOTE.replace('three months', wrong) + ' ' + QUOTE.replace('increased', 'will increase')
                self.assertEqual(self.lookup(), {'status': 'limited', 'quotes': []})

    def test_release_boundaries(self):
        for self.typ, self.name, items, prefix in [('EX-99.2', 'release.htm', '2.02', ''), ('EX-99.1', '../release.htm', '2.02', ''), ('EX-99.1', 'release.htm', '7.01', ''), ('EX-99.1', 'release.htm', '2.02', 'Call transcript')]:
            self.meta['items'][1] = items
            self.exhibit = prefix + '<p>' + QUOTE + '</p>'
            self.assertEqual(self.lookup()['quotes'], [])

    def test_untrusted_url_and_access_failure(self):
        self.assertEqual(self.lookup(FILING.replace('www.sec.gov', 'www.sec.gov.example'))['status'], 'unknown')
        self.assertFalse(self.called)
        def denied(url):
            raise PermissionError()
        self.assertEqual(explain('42', '2025-07-01', '2025-09-30', FILING, denied), {'status': 'unknown', 'quotes': []})

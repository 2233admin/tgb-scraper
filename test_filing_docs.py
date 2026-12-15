import json
import unittest

from nmd_runtime import filing_docs as filings


class FilingTest(unittest.TestCase):
    def sample(self, pages, *, path='finalpage/2000-01-02/77.PDF', raw=b'%PDF-fixture'):
        row = dict(announcementId='77', secCode='600001', secName='Fixture Works',
                   announcementTitle='Sample notice', announcementTime=946742400000,
                   adjunctUrl=path)
        calls = []

        def fetch(url, *, form=None, limit):
            calls.append(url)
            if form is not None:
                self.assertEqual((url, form['pageNum'], form['seDate']), (filings.QUERY, 1, ''))
                self.assertEqual(limit, filings.INDEX_LIMIT)
                return json.dumps({'announcements': [row, row]}).encode()
            self.assertEqual(limit, filings.PDF_LIMIT)
            return raw

        return filings.collect(fetch, lambda _: pages), calls

    def test_index_linked_body(self):
        for identity in ('600001', 'Fixture Works'):
            pages = [identity + '\nSample\nnotice', 'Synthetic body unique to page two.']
            result, calls = self.sample(pages)
            self.assertEqual(calls, [filings.QUERY, filings.STATIC + 'finalpage/2000-01-02/77.PDF'])
            self.assertEqual((result['status'], result['pages'], result['text']),
                             ('full_text', 2, '\n\n'.join(pages)))

    def test_reject_unbound_link_before_fetch(self):
        for path in ('finalpage/2000-01-01/77.pdf', 'finalpage/2000-01-02/78.pdf',
                     '//other.invalid/finalpage/2000-01-02/77.pdf', None):
            result, calls = self.sample([], path=path)
            self.assertEqual(calls, [filings.QUERY])
            self.assertEqual(result['status'], 'directory_only')
            self.assertTrue(result['reason'])

    def test_unverified_original_never_leaks_text_or_retries(self):
        for pages, raw in [(['600001 wrong title'], b'%PDF-x'),
                           (['16000010 sample notice', 'Fixture Works'], b'%PDF-x'),
                           (['600001 sample notice'] * (filings.PAGE_LIMIT + 1), b'%PDF-x'),
                           (['600001 sample notice', ''], b'%PDF-x'),
                           ([], b'not pdf'), ([], b'%PDF-' + bytes(filings.PDF_LIMIT))]:
            result, calls = self.sample(pages, raw=raw)
            self.assertEqual(len(calls), 2)
            self.assertEqual((result['status'], result['pages'], result['text']), ('directory_only', 0, ''))
            self.assertTrue(result['reason'])

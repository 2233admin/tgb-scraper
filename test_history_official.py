import json
import unittest
from datetime import date

from nmd_runtime.history_official import SOURCES


class OfficialHistory(unittest.TestCase):
    def fetch(self, source, day, payload):
        calls = []
        def get(url):
            calls.append(url)
            return payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        result = SOURCES[source][2](date.fromisoformat(day), get)
        self.assertEqual(calls, [result['url']])
        self.assertEqual({r['date'] for r in result['records']}, {day})
        self.assertTrue(result['scope'])
        return result

    def test_calendar_guard(self):
        for source in ('history_fomc_2018', 'history_etf_orders'):
            with self.assertRaises(ValueError):
                SOURCES[source][2](date(2018, 1, 20), self.fail)

    def test_policy_index_only(self):
        day = '2018-12-29'
        row = dict(pubtimeStr='2018.12.29', title='政策', url='https://www.gov.cn/zhengce/zhengceku/2018-12/29/content_123.htm')
        def response(rows):
            bucket = dict(catName='gongwen', totalCount=len(rows), listVO=rows)
            return dict(code=200, searchVO=dict(catMap=dict(gongwen=bucket)))
        result = self.fetch('cn-gov-policy', day, response([row]))
        self.assertIn('mintime=2018-12-29&maxtime=2018-12-29', result['url'])
        self.assertEqual([r['key'] for r in result['records']], ['123'])
        self.assertFalse(result['complete'])
        for rows in ([row, dict(row, pubtimeStr='2018.12.28')], [dict(row, url='https://example.com')], [row, row], [row, {}]):
            with self.assertRaises(ValueError):
                self.fetch('cn-gov-policy', day, response(rows))

    def test_fomc_decision(self):
        doc = b'''<div id="content"><h2>Press Release</h2><h3 class="title">Federal Reserve issues FOMC statement</h3>
<p class="article__time">December 19, 2018</p><p class="releaseTime">For release at 2:00 p.m. EST</p>
<div id="article"><div><p>the Committee decided to raise the target range for the federal funds rate to 2-1/4 to 2-1/2 percent.</p></div></div></div>'''
        r, = self.fetch('history_fomc_2018', '2018-12-19', doc)['records']
        self.assertEqual((r['decision'], r['target_low_pct'], r['target_high_pct']), ('raise', 2.25, 2.5))
        for before, after in [(b'19,', b'18,'), (b'raise', b'maintain'), (b'2-1/2', b'2'), (b'id="article"', b'id="sidebar"')]:
            with self.assertRaises(ValueError):
                self.fetch('history_fomc_2018', '2018-12-19', doc.replace(before, after))

    def test_etf_publication(self):
        day = '2018-01-19'
        doc = dict(type='Notice', document_number='2018-00849', publication_date=day,
                   agencies=[{'slug': 'securities-and-exchange-commission'}],
                   html_url='https://www.federalregister.gov/documents/2018/01/19/2018-00849/approval',
                   title='Self-Regulatory Organizations; NYSE Arca; Order Granting Approval of a Rule to List and Trade JPMorgan Long/Short ETF')
        result = self.fetch('history_etf_orders', day, doc)
        self.assertEqual(result['records'][0]['event_kind'], 'listing_rule_approval')
        self.assertNotEqual(result['url'], doc['html_url'])
        for patch in [dict(publication_date='2018-01-18'), dict(agencies=[None]), dict(document_number='2018-00848'),
                      dict(title=doc['title'].replace('Order Granting Approval', 'Notice'))]:
            with self.assertRaises(ValueError):
                self.fetch('history_etf_orders', day, doc | patch)

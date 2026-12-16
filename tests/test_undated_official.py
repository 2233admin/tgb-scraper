import json
import unittest
from datetime import date
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from nmd_runtime import history_official, undated_official as official

POLICY, FED, ETF = 'cn-gov-policy', 'history_fomc_2018', 'history_etf_orders'
TERM = '养老 & 服务'
HIT = dict(title='关于<em>养老</em> &amp; 服务的通知', pubtimeStr='2022.04.21',
           url='http://www.gov.cn/zhengce/zhengceku/2022-04/21/content_5686402.htm')
EMPTY = dict(code=1001, msg='抱歉，没有找到相关结果', data=[], searchVO=None, paramsVO=None)


def bucket(name, *items):
    return dict(catName=name, totalCount=len(items), currentNum=10, listVO=list(items))


def policy(**buckets):
    params = dict(t='zhengcelibrary', q=TERM, p=1, n=10, searchfield='title',
                  timetype='timeqb', mintime=None, maxtime=None)
    return dict(code=200, searchVO=dict(catMap=buckets), paramsVO=params)


def lookup_policy(doc):
    get = Mock(return_value=json.dumps(doc).encode())
    result = official.query(POLICY, TERM, get)
    get.assert_called_once_with(result['url'])
    return result


def statement(url):
    day = date.fromisoformat(url.split('monetary')[-1].removesuffix('a.htm'))
    # Only May raises in this fixture: a calendar alone cannot answer the query.
    decision = 'raise the target range for the federal funds rate to' if day.month == 5 else (
        'maintain the target range for the federal funds rate at')
    return f'''<div id="content"><h2>Press Release</h2><h3 class="title">Federal Reserve issues FOMC statement</h3>
<p class="article__time">{day:%B %d, %Y}</p><p class="releaseTime">For release at 2:00 p.m. EDT</p>
<div id="article"><div><p>the Committee decided to {decision} 2 to 2-1/2 percent.</p></div></div></div>'''.encode()


def notice(url):
    number = url.rsplit('/', 1)[1].removesuffix('.json')
    day, venue, fund = next((d, v, f) for d, (n, v, f) in history_official.ORDERS.items() if n == number)
    return dict(type='Notice', document_number=number, publication_date=day,
                agencies=[{'slug': 'securities-and-exchange-commission'}],
                title=f'Self-Regulatory Organizations; {venue}; Order Granting Approval of a Rule to List and Trade {fund}',
                html_url=f'https://www.federalregister.gov/documents/{day.replace("-", "/")}/{number}/verified-order')


class OfficialLookup(unittest.TestCase):
    def test_wrong_source_never_fetches(self):
        self.assertEqual(set(official.MODES), {POLICY, FED, ETF})
        self.assertIsInstance(official.HOSTS, frozenset)
        with self.assertRaises((ValueError, KeyError)):
            official.query('oc-gov-policy', TERM, self.fail)

    def test_policy_native_undated_title_and_document_identity(self):
        other = dict(HIT, title='养老新闻', url='https://www.gov.cn/zhengce/202204/content_11.htm')
        unrelated = dict(HIT, title='机构服务', url=HIT['url'].replace('5686402', '1234567'))
        result = lookup_policy(policy(gongwen=bucket('gongwen', HIT, unrelated),
                                      bumenfile=bucket('bumenfile', HIT), otherfile=bucket('otherfile', other)))
        self.assertEqual(urlsplit(result['url']).netloc, 'sousuo.www.gov.cn')
        self.assertEqual(parse_qs(urlsplit(result['url']).query),
                         dict(t=['zhengcelibrary'], q=[TERM], searchfield=['title'], p=['1'], n=['10']))
        row, = result['rows']
        self.assertEqual((row['date'], row['key'], row['title'], row['url']),
                         ('2022-04-21', '5686402', '关于养老 & 服务的通知', HIT['url'].replace('http:', 'https:')))
        self.assertIn('首页', result['scope'])

    def test_policy_recognizes_only_verified_empty_or_out_of_scope_hits(self):
        self.assertEqual(lookup_policy(EMPTY)['rows'], [])
        self.assertEqual(lookup_policy(policy(gongbao=bucket('gongbao', dict(HIT,
            url='https://www.gov.cn/gongbao/2022/content_5686402.htm'))))['rows'], [])
        good = policy(gongwen=bucket('gongwen', HIT))
        for doc in [dict(EMPTY, msg='服务不可用'), {}, [], policy(), policy(other=bucket('other', HIT)),
                    dict(good, paramsVO=dict(good['paramsVO'], q='another query')),
                    dict(good, paramsVO=dict(good['paramsVO'], t='news')),
                    policy(gongwen=bucket('bumenfile', HIT)), policy(gongwen=dict(bucket('gongwen'), totalCount=1)),
                    policy(gongwen=bucket('gongwen', HIT, HIT)),
                    policy(gongwen=bucket('gongwen', HIT), bumenfile=bucket('bumenfile', dict(HIT, title='其他标题'))),
                    policy(gongwen=bucket('gongwen', dict(HIT, url='https://www.gov.cn.example/content_1.htm'))),
                    policy(gongwen=bucket('gongwen', dict(HIT, pubtimeStr='2022.02.31')))]:
            with self.subTest(doc=doc), self.assertRaises(ValueError):
                lookup_policy(doc)

    def test_fed_filters_fetched_decisions_not_known_hikes(self):
        get = Mock(side_effect=statement)
        result = official.query(FED, '加息', get)
        row, = result['rows']
        self.assertEqual((row['date'], row['decision'], row['target_high_pct']), ('2018-05-02', 'raise', 2.5))
        self.assertTrue(row['url'].endswith('monetary20180502a.htm'))
        self.assertEqual(len({c.args[0] for c in get.call_args_list}), 8)
        self.assertEqual(get.call_count, 8)
        self.assertIn('8', result['scope'])
        self.assertEqual(official.query(FED, 'unmatched', statement)['rows'], [])
        with self.assertRaises(ValueError):
            official.query(FED, 'unmatched', lambda url: statement(url).replace(b'2018</p>', b'2017</p>'))

    def test_etf_publication_not_proposal_or_trading_date(self):
        get = Mock(side_effect=lambda url: json.dumps(notice(url)).encode())
        result = official.query(ETF, 'bLacKsWan', get)
        row, = result['rows']
        self.assertEqual((row['date'], row['document_number'], row['venue']), ('2018-10-10', '2018-21901', 'NYSE Arca'))
        self.assertTrue(row['url'].endswith('/2018-21901/verified-order'))
        self.assertEqual(get.call_count, 5)
        self.assertIn('5', result['scope'])
        self.assertIn('刊登', result['scope'])
        self.assertEqual(official.query(ETF, 'unmatched', get)['rows'], [])
        def last_is_proposal(url):
            doc = notice(url)
            if doc['document_number'] == '2018-26735':
                doc['title'] = doc['title'].replace('Order Granting Approval of', 'Notice of Filing of')
            return json.dumps(doc).encode()
        with self.assertRaises(ValueError):
            official.query(ETF, 'BlackSwan', last_is_proposal)

    def test_transport_failure_is_not_empty(self):
        for source in official.MODES:
            with self.subTest(source=source), self.assertRaises(TimeoutError):
                official.query(source, 'unmatched', Mock(side_effect=TimeoutError))

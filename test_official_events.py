import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from nmd_runtime import official_events as events, record_store, source_catalog


class OfficialEventsTest(TestCase):
    def test_future_warning_removal_is_not_full_removal(self):
        title='关于公司股票交易撤销退市风险警示及继续实施其他风险警示暨股票停复牌的公告'
        text='公司股票将于 2026 年 12 月 14 日停牌一天，并于 2026 年 12 月 15 日开市起复牌。公司股票交易自 2026 年 12 月 15 日开市起撤销退市风险警示，继续实施其他风险警示，股票简称由“*ST 南置”变更为“ST 南置”。'
        facts=events._facts(title,[text],'南国置业股份有限公司')
        self.assertIn(('delisting_warning','scheduled_remove'),{(x['kind'],x['status']) for x in facts})
        self.assertIn(('other_warning','continued'),{(x['kind'],x['status']) for x in facts})
        change=next(x for x in facts if x['kind']=='name_change')
        self.assertEqual((change['before'],change['after'],change['dates']),('*ST南置','ST南置',['2026-12-15']))

    def test_other_warning_scheduled_and_trading_date(self):
        text='公司股票将于2026年12月8日停牌一日，复牌后将被实施其他风险警示（ST）。2026年12月9日起实施其他风险警示。'
        facts=events._facts('关于实施其他风险警示暨停牌的公告',[text],'')
        self.assertTrue(any(x['kind']=='other_warning' and x['status']=='scheduled_apply' and x['dates']==['2026-12-09'] for x in facts))
        self.assertTrue(any(x['kind']=='trading_status' and x['dates']==['2026-12-08'] for x in facts))

    def test_historical_removal_does_not_change_current_warning(self):
        text='公司股票自 2026 年 4 月 27 日起被实施其他风险警示。因非经营性资金占用而触及的其他风险警示予以撤销，具体内容详见公司于 2026 年 5 月 8 日披露的《关于撤销部分其他风险警示暨继续被实施其他风险警示的公告》。'
        facts=events._facts('关于公司股票被实施其他风险警示事项的进展公告',[text],'')
        self.assertEqual({x['status'] for x in facts},{'historical_applied','historical_removed'})
        self.assertEqual(facts[-1]['dates'],['2026-05-08'])

    def test_proposed_total_not_double_counted_and_ban_not_inferred(self):
        text='我局拟决定：一、对杭州晶华微电子股份有限公司处以 104,798,720 元罚款。综合上述二项: 一、对杭州晶华微电子股份有限公司责令改正，给予警告，并处以 109,798,720 元罚款; 二、对吕汉泉给予警告，并处以 2,300 万元罚款。拟决定：对吕汉泉采取 10 年证券市场禁入措施。'
        facts=events._facts('关于收到行政处罚事先告知书的公告',[text],'杭州晶华微电子股份有限公司')
        self.assertEqual([(x['subject_role'],x['amount_cny']) for x in facts if x['kind']=='fine'],[('issuer',109798720),('named_party',23000000)])
        self.assertEqual([(x['subject'],x['years'],x['status']) for x in facts if x['kind']=='market_ban'],[('吕汉泉',10,'proposed')])

    def test_policy_original_and_offline_query(self):
        html='''<meta name="manuscriptId" content="123"><meta name="firstpublishedtime" content="2026-12-11-18:53:00"><h1 id="ti">国常会报道</h1><div id="UCAP-CONTENT"><p>会议召开。</p><p>会议强调，要靠前发力保持明年经济平稳运行。能往前赶的尽量往前赶。</p></div>'''.encode('utf8')
        # Explicit charset is part of the source contract.
        html=b'<meta charset="utf-8">'+html
        with TemporaryDirectory() as d:
            root=Path(d)
            saved=events.policy(root,'https://www.gov.cn/yaowen/liebiao/202612/content_123.htm',fetch_factory=lambda:lambda *_a,**_kw:html)
            result=record_store.query(root,events.DATASET,label='policy')['records'][0]['data']
            self.assertEqual(result,saved)
            self.assertEqual(result['published_at'],'2026-12-11T18:53:00+08:00')
            self.assertEqual([e['status'] for e in result['events']],['stated','stated'])
            self.assertNotIn('务必稳住资本市场',json.dumps(result,ensure_ascii=False))
            self.assertTrue((root/result['raw_path']).is_file())

    def test_source_catalog_advertises_new_installed_queries(self):
        with TemporaryDirectory() as d:
            rows=source_catalog.query(Path(d),'a','announcement')['sources']
            risk=next(r for r in rows if r['source']=='cninfo-official-risk-events')
            self.assertEqual(risk['read_command'],'data query official-events --label CODE')
            self.assertEqual(source_catalog.query(Path(d),'kr','article')['sources'][0]['source'],'samsung-newsroom')

    def test_discovery_reports_issuer_budget_and_pages_as_partial(self):
        rows=[dict(secCode=code,announcementTitle='实施风险警示',announcementTime=1797004800000) for code in ('000123','000456')]
        def fetch(url, **_):
            if url==events.theme_identity.URL:
                return b'{"stockList":[]}'
            return json.dumps(dict(announcements=rows,totalAnnouncement=3,hasMore=True)).encode()
        with TemporaryDirectory() as d, patch.object(events,'filings',return_value={'status':'complete'}):
            result=events.scan_risk(Path(d),'2026-12-11','2026-12-12',limit=1,fetch_factory=lambda:fetch)
            self.assertEqual(result['status'],'partial')
            self.assertEqual(result['discovered_codes'],['000123','000456'])
            self.assertEqual(result['skipped_codes'],['000456'])
            self.assertTrue(all(not row['complete'] for row in result['searches']))

    def test_bond_conversion_does_not_become_equity_halt(self):
        pages=['113053 隆22转债 可转债转股停牌 2026/12/14 全天 2026/12/14 2026/12/15。']
        [row]=events._facts('关于修正可转债价格暨转股停牌的公告',pages,'')
        self.assertEqual((row['kind'],row['instrument_code']),('conversion_status','113053'))

    def test_final_subsidiary_decision_is_not_issuer_sanction(self):
        pages=['子公司近日收到《行政处罚决定书》。对该子公司作出如下处罚决定：罚款人民币50万元。']
        rows=events._facts('关于子公司收到行政处罚决定书的公告',pages,'')
        self.assertEqual({(r['kind'],r['status'],r['subject_scope']) for r in rows},{('regulatory_decision','decision_reported','subsidiary')})

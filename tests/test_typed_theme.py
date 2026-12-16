import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from nmd_runtime import theme, theme_business
from test_theme_identity import registry


def event(company, kind, clause, target='', basis=''):
    return dict(company=company, kind=kind, clause=clause, target=target, basis=basis)


class TypedTheme(unittest.TestCase):
    def test_mixed_sentence_nonissuer_target_and_conditional(self):
        text='格林精密已供应结构件，对标海外厂商的加工工艺；若订单增加，有望继续扩产。'
        answer={'events':[event('格林精密','business',1),event('格林精密','comparison',2,'海外厂商','加工工艺'),event('格林精密','expectation',3)]}
        with TemporaryDirectory() as d, patch.object(theme_business,'infer',return_value=answer):
            root=Path(d); registry(root,('格林精密','300968'))
            out=theme.paste(root,text,model='test'); edge,=out['author_comparisons']
            self.assertEqual((edge['issuer'],edge['target_phrase'],edge['target_code'],edge['basis']),('格林精密','海外厂商',None,'加工工艺'))
            self.assertEqual(out['operating_statements'][0]['span'],'格林精密已供应结构件')
            self.assertEqual(out['business_expectations'][0]['span'],'若订单增加，有望继续扩产')
            self.assertEqual(out,theme.run(root,out['article_id'],model='test',offline=True))

    def test_negative_question_and_listing_are_not_positive_edges(self):
        text='格林精密并不对标寒武纪。格林精密能否对标寒武纪？格林精密、寒武纪同时上涨。'
        with TemporaryDirectory() as d, patch.object(theme_business,'infer',return_value={'events':[event('格林精密','comparison',i,'寒武纪') for i in (1,2,3)]}):
            root=Path(d); registry(root,('格林精密','300968'),('寒武纪','688256'))
            self.assertEqual(theme.paste(root,text,model='test')['author_comparisons'],[])

    def test_repeat_benchmark_and_spurious_forecast(self):
        text='格林精密对标海外厂商。格林精密对标海外厂商加工工艺，有望明年增产。格林精密的专题报告称。'
        items=[event('格林精密','comparison',1,'海外厂商'), event('格林精密','comparison',2,'海外厂商加工工艺'),event('格林精密','expectation',3),event('格林精密','expectation',4)]
        out=theme_business.validate(text,{'events':items})['company_claims']
        self.assertEqual((out[1]['target_phrase'],out[1]['basis']),('海外厂商','加工工艺'))
        self.assertEqual([r['span'] for r in out if r['kind']=='expectation'],['有望明年增产'])

    def test_condition_kept_as_business_expectation_not_realized_revenue(self):
        text='一旦合作方实现规模量产，美的集团拿到的是产业协同收益。'
        out=theme_business.validate(text,{'events':[event('美的集团','expectation',1)]})
        [claim]=out['company_claims']
        self.assertEqual(claim['span'],text[:-1])
        self.assertEqual(claim['kind'],'expectation')
        self.assertEqual(claim['status'],'source_claim_unverified')
        self.assertFalse(theme_business.validate(text,{'events':[event('美的集团','business',1)]})['company_claims'])

    def test_sampled_operating_metric_preserves_period_baseline(self):
        text='本周分众传媒四张网去重广告主数量为27家，较M12W1的17家明显回升，为近期较高水平。'
        out=theme_business.validate(text,{'events':[event('分众传媒','comparison',1,'M12W1','广告主数量')]})
        [row]=out['company_claims']
        self.assertEqual(row['kind'],'business')
        self.assertIn('27家，较M12W1的17家',row['span'])
        self.assertEqual(row['status'],'source_claim_unverified')

    def test_linked_capacity_milestone_keeps_timing_local(self):
        text=('扩产角度看，明年q2基膜配套产能上量，年中开始月度出货量随产能扩张积极提升，'
              '当前毛利率接近40%。10-11月出货量5kw平米以上。')
        kinds=('expectation','business','business','business')
        events=[event('洁美科技',kind,index) for index,kind in enumerate(kinds,2)]
        reply={'done':True,'message':{'content':'{"anchor":2}'}}
        for separator in ('，','。'):
            with self.subTest(separator=separator), patch.object(theme_business,'request',return_value=reply):
                source=text.replace('产能上量，','产能上量'+separator)
                result=theme_business.validate(source,{'events':events},model='test',title_subject='洁美科技')
                actual={row['span']:row for row in result['company_claims']}
                linked=actual['年中开始月度出货量随产能扩张积极提升']
                self.assertEqual(linked['kind'],'expectation')
                self.assertEqual(linked['context_evidence']['span'],'明年q2基膜配套产能上量')
                for span in ('当前毛利率接近40%','10-11月出货量5kw平米以上'):
                    self.assertEqual(actual[span]['kind'],'business')
                    self.assertNotIn('context_evidence',actual[span])

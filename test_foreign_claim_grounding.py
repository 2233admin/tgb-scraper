import json
from unittest import TestCase
from unittest.mock import patch
from nmd_runtime import theme_business as semantic


class GroundedActors(TestCase):
    def test_korean_substrings_are_not_issuer_grounding(self):
        text='삼성전자는 새로운 게임 서비스 플레이커넥트를 공개했다.'
        events=[dict(company=name,kind='business',clause=1,target='',basis='') for name in ('레이','삼성전자')]
        out=semantic.validate(text,{'events':events},market='KR',publisher='삼성전자')
        self.assertEqual([row['company'] for row in out['company_claims']],['삼성전자'])
        self.assertEqual(out['rejected'][0]['reason'],'ungrounded_subject')

    def test_korean_direct_propositions_resolve_after_extraction(self):
        text='삼성전자와 넥슨은 신규 서비스를 공개했다.'
        claims={'claims':[dict(company=name,kind='business',comparison_target='서비스',comparison_basis='공개했다') for name in ('삼성전자','넥슨')]}
        with patch.object(semantic,'request',return_value={'done':True,'message':{'content':json.dumps(claims)}}):
            result=semantic.infer(text,'test',{'삼성전자','레이','테스'},market='KR',publisher='삼성전자')
        self.assertEqual([(event['company'],event['kind'],event['basis']) for event in result['events']],[('삼성전자','business','')])

    def test_english_comparison_requires_independent_literal_relation(self):
        text='The GPU delivers 30 percent faster graphics than M5.'
        actor={'claims':[dict(company='Apple',kind='business')]}
        category=dict(kind='comparison',target='M5',basis='M5',relation='than M5')
        evidence=dict(target='M5',basis='30 percent faster graphics',relation='than M5')
        responses=[{'done':True,'message':{'content':json.dumps(v)}} for v in (actor,category,evidence)]
        with patch.object(semantic,'request',side_effect=responses):
            result=semantic.infer(text,'test',{'Apple'},market='US',publisher='Apple')
        out=semantic.validate(text,result,market='US',publisher='Apple')
        self.assertEqual(out['company_claims'][0]['basis'],'30 percent faster graphics')
        self.assertEqual(out['company_claims'][0]['target_phrase'],'M5')

    def test_bare_target_without_original_comparison_dimension_is_rejected(self):
        text='The GPU delivers 30 percent faster graphics than M5.'
        for basis,expected in (('',False),('30 percent faster graphics',True),('M5',False),('a made up metric',False)):
            event=dict(company='Apple',kind='comparison',clause=1,target='M5',basis=basis)
            out=semantic.validate(text,{'events':[event]},market='US',publisher='Apple')
            self.assertEqual(bool(out['company_claims']),expected)

    def test_english_common_word_case_not_listed_issuer(self):
        self.assertFalse(semantic.name_present('Bandwidth','The memory bandwidth improved.'))
        self.assertTrue(semantic.name_present('Bandwidth','Bandwidth Inc. announced results.'))

    def test_future_partnership_is_not_current_rollout(self):
        text = ('As Siri AI continues to roll out to users around the world, Apple will partner with '
                'additional global and regional publishers to deliver locally relevant news content in Siri AI responses.')
        event = dict(company='Apple',kind='business',clause=1,target='',basis='')
        for quote, expected in ((text,'expectation'),('Apple currently partners with publishers.','business'),
                                ('Apple said customers will enjoy more local coverage.','business')):
            result = semantic.validate(quote,{'events':[event]},market='US',publisher='Apple')
            self.assertEqual([row['kind'] for row in result['company_claims']],[expected])
        quote='At Miami Art Week, Apple Music will bring back the gallery.'
        [claim]=semantic.validate(quote,{'events':[event]},market='US',publisher='Apple')['company_claims']
        self.assertEqual(claim['kind'],'expectation')
        quote='On December 15, the game will introduce a new way to play.'
        [claim]=semantic.validate(quote,{'events':[event]},market='US',publisher='Apple')['company_claims']
        self.assertEqual(claim['kind'],'expectation')

    def test_korean_collaboration_is_not_a_benchmark(self):
        event = dict(company='삼성전자',kind='comparison',clause=1,target='모덱서스',basis='플랙트')
        quote = '플랙트에 이어 모덱서스가 합류하면서 삼성전자와의 시너지를 바탕으로 공략을 가속화할 수 있게 됐다.'
        self.assertFalse(semantic.validate(quote,{'events':[event]},market='KR',publisher='삼성전자')['company_claims'])
        quote = '삼성전자 신제품은 기존 모델 대비 전력 소비가 20% 낮다.'
        event.update(target='기존 모델',basis='전력 소비가 20% 낮다')
        self.assertEqual(semantic.validate(quote,{'events':[event]},market='KR',publisher='삼성전자')['company_claims'][0]['target_phrase'],'기존 모델')

    def test_announced_us_distribution_is_future_and_quote_keeps_abbreviation(self):
        quote='Apple and a racing series announced that races will stream on Apple TV for U.S. fans beginning in 2027.'
        event=dict(company='Apple',kind='business',clause=1,target='',basis='')
        [claim]=semantic.validate(quote,{'events':[event]},market='US',publisher='Apple')['company_claims']
        self.assertEqual((claim['kind'],claim['quote']),('expectation',quote))

    def test_quantified_predecessor_benchmark_is_not_just_a_feature(self):
        quote='전작 대비 약 33% 가벼워진 9.15g의 무게로 휴대성이 높아졌다.'
        event=dict(company='삼성전자',kind='business',clause=1,target='',basis='')
        [claim]=semantic.validate(quote,{'events':[event]},market='KR',publisher='삼성전자')['company_claims']
        self.assertEqual((claim['kind'],claim['target_phrase'],claim['basis']),('comparison','전작','약 33% 가벼워진'))

    def test_followup_keeps_future_anchor_and_stops_at_current_business(self):
        first='Apple will launch a multiplayer mode in December.'
        followup='Players can exchange gifts in the mode.'
        current='Apple already operates its existing subscription service.'
        text=' '.join((first,followup,current))
        events=[dict(company='Apple',kind='business',clause=i,target='',basis='') for i in range(1,4)]
        responses=[{'done':True,'message':{'content':json.dumps({'anchor':i})}} for i in (1,0)]
        with patch.object(semantic,'request',side_effect=responses):
            out=semantic.validate(text,{'events':events},market='US',publisher='Apple',model='test')
        self.assertEqual([r['kind'] for r in out['company_claims']],['expectation','expectation','business'])
        row=out['company_claims'][1]
        self.assertEqual(row['quote'],followup)
        self.assertEqual(row['context_evidence'],dict(quote=first,line=1,clause=1))
        self.assertNotIn('context_evidence',out['company_claims'][2])

    def test_explicit_cross_paragraph_reference_retains_future_evidence(self):
        text='Apple will launch a multiplayer mode in December.\nIn this mode, players can exchange gifts.'
        events=[dict(company='Apple',kind='business',clause=1,target='',basis='')]
        out=semantic.validate(text,{'events':events},market='US',publisher='Apple',model='test')
        self.assertEqual(out['company_claims'][1]['context_evidence']['line'],1)
        self.assertEqual(out['company_claims'][1]['context_evidence']['reference'],'this mode')
        self.assertEqual(out['company_claims'][1]['company'],'Apple')

    def test_completed_and_future_conjuncts_keep_their_own_evidence(self):
        quote='Apple has completed development, and will release the product in December.'
        events=[dict(company='Apple',kind='business',clause=i,target='',basis='') for i in (1,2)]
        out=semantic.validate(quote,{'events':events},market='US',publisher='Apple')
        self.assertEqual([(x['kind'],x['span']) for x in out['company_claims']],
                         [('business','Apple has completed development'),('expectation','will release the product in December.')])

    def test_future_access_to_a_framework_is_not_current_capability(self):
        quote=('With the Foundation Models framework, app developers will be able to build on Apple Intelligence '
               'to bring users new experiences that are intelligent, available when they’re offline, and that protect their privacy, '
               'using AI inference that is free of cost.')
        event=dict(company='Apple',kind='business',clause=1,target='',basis='')
        [claim]=semantic.validate(quote,{'events':[event]},market='US',publisher='Apple')['company_claims']
        self.assertEqual((claim['kind'],claim['quote']),('expectation',quote))

    def test_background_operation_does_not_inherit_release_timing(self):
        anchor='Apple and F1 ACADEMY announced that the racing series will stream on Apple TV beginning in 2027.'
        detail='Fans will be able to watch every qualifying session and race throughout the season.'
        background=('Entering its fifth season in 2027, F1 ACADEMY is developing the next generation of female racing talent, '
                    'creating opportunities for women on and off the track, and challenging perceptions of who belongs in motorsport.')
        events=[dict(company='Apple',kind='business',clause=i,target='',basis='') for i in range(1,4)]
        reply={'done':True,'message':{'content':json.dumps({'anchor':1,'reference':''})}}
        with patch.object(semantic,'request',return_value=reply):
            out=semantic.validate(' '.join((anchor,detail,background)),{'events':events},market='US',publisher='Apple',model='test')
        first,second=out['company_claims']
        self.assertEqual((first['kind'],second['kind']),('expectation','expectation'))
        self.assertEqual(second['quote'],detail)
        self.assertEqual(out['rejected'],[{'index':2,'reason':'ungrounded_subject'}])

    def test_current_preview_and_future_beta_remain_separate(self):
        quote=('All of these features are available for testing starting today through the Apple Developer Program, '
               'and a public beta will be available through the Apple Beta Software Program next month.')
        events=[dict(company='Apple',kind='business',clause=i,target='',basis='') for i in (1,2)]
        result=semantic.validate(quote,{'events':events},market='US',publisher='Apple')
        current,future=result['company_claims']
        self.assertEqual((current['kind'],future['kind']),('business','expectation'))
        self.assertIn('starting today',current['span'])
        self.assertIn('next month',future['span'])

    def test_named_chinese_subject_overrides_section_scope(self):
        text='【富创精密】\n华亚智能产品应用于晶圆刻蚀控制设备。菲利华的石英腔体用于光源系统。'
        reply={'done':True,'message':{'content':json.dumps({'kind':'business','target':'','basis':''})}}
        with patch.object(semantic,'request',return_value=reply):
            raw=semantic.infer(text,'test',('富创精密','华亚智能','菲利华'),verified_aliases=('菲利华',))
        result=semantic.validate(text,raw)
        self.assertEqual({row['company'] for row in result['company_claims'] if '光源系统' in row['quote']},{'菲利华'})
        self.assertEqual({row['company'] for row in result['company_claims'] if '晶圆刻蚀' in row['quote']},{'华亚智能'})

    def test_incomplete_context_retains_independent_claims(self):
        anchor='Apple will launch a multiplayer mode in December.'
        followup='Players can exchange gifts.'
        live='Apple currently offers subscription support.'
        events=[dict(company='Apple',kind='business',clause=i,target='',basis='') for i in range(1,4)]
        reply={'done':True,'done_reason':'length','message':{'content':'{"anchor":'}}
        with patch.object(semantic,'request',return_value=reply):
            out=semantic.validate(anchor+' '+followup+'\n\n'+live,{'events':events},market='US',publisher='Apple',model='test')
        self.assertEqual([(r['kind'],r['quote']) for r in out['company_claims']],[('expectation',anchor),('business',live)])
        self.assertEqual(out['coverage'],'partial')
        self.assertEqual(out['rejected'],[dict(clause=2,company='Apple',reason='future_context_unresolved')])

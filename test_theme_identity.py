from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from nmd_runtime import theme
from nmd_runtime.theme_identity import refresh


def registry(root, *pairs):
    payload = json.dumps({'stockList':[dict(zwjc=n,code=c,category='A股') for n,c in pairs]}).encode()
    return refresh(root, lambda *a, **kw: payload)


class IdentityGate(unittest.TestCase):
    def test_absent_registry_does_not_publish_claims(self):
        with TemporaryDirectory() as d:
            out=theme.paste(Path(d), '#田中精机，公司已交付绕线机。')
            self.assertEqual(out['tagged_leads'], [])
            self.assertEqual(out['issuer_evidence'], [])
            self.assertEqual(out['issuer_registry']['status'], 'unavailable')

    def test_ambiguous_and_conflicting_names_are_not_returned(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            registry(root, ('一致魔芋','839273'), ('一致魔芋','920273'), ('田中精机','300461'))
            for note in ('', '（300461）'):
                out=theme.paste(root,'#一致魔芋，公司有产品。'+ '一致魔芋'+note+'。')
                self.assertEqual(out['tagged_leads'],[])
            text='#一致魔芋，公司有产品。一致魔芋（920273）。'
            result=theme.paste(root,text)
            self.assertEqual(result['tagged_leads'][0]['code'],'920273')
            registry(root, ('田中精机','300461'))
            self.assertFalse(theme.run(root,result['article_id'],offline=True)['tagged_leads'])

    def test_article_alias_requires_unique_tag_title_and_body(self):
        from nmd_runtime import theme_identity
        with TemporaryDirectory() as d:
            root=Path(d)
            article=dict(title='美的合作',text='美的签订合作协议。',tags=['美的集团'])
            registry(root,('美的集团','000333'))
            names,meta=theme_identity.for_article(root,article)
            self.assertEqual(names['美的'],{'000333'})
            self.assertEqual(meta['article_aliases'],{'美的':'美的集团'})
            self.assertNotIn('美的',theme_identity.for_article(root,dict(article,tags=[]))[0])
            registry(root,('美的集团','000333'),('美的股份','600001'))
            self.assertNotIn('美的',theme_identity.for_article(root,article)[0])

    def test_exchange_listing_dates_disambiguate_only_after_delisting(self):
        from unittest.mock import patch
        from nmd_runtime import theme_identity
        article=dict(title='东方明珠：业务',text='东方明珠业务。',tags=[])
        for day, expected in [('2014-12-11',{'600637','600832'}),('2026-12-11',{'600637'})]:
            directory=({'东方明珠':{'600637','600832'}}, {'sse_listings':{
                '600637':('2','-','19930316'),'600832':('3','20150520','19940301')}})
            with self.subTest(day=day), patch.object(theme_identity,'_load',return_value=directory):
                names,_=theme_identity.for_article(Path('.'),dict(article,published_at_raw=day))
                self.assertEqual(names['东方明珠'],expected)

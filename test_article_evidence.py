import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from nmd_runtime import article_evidence as ev, theme


class ArticleEvidence(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = theme.paste(self.root, '荣丰控股披露控制权变更。\n协议称36个月内不存在注入资产的计划。')['article_id']

    def test_field_and_numeric_inputs_do_not_rank(self):
        with patch.object(ev, 'request', side_effect=AssertionError('unexpected model call')):
            self.assertEqual(ev.query(self.root,self.source,field='published_at_raw')['status'], 'field_missing')
            self.assertEqual(ev.query(self.root,self.source,field='body_sha256')['value'], self.source[6:])
            self.assertEqual(ev.query(self.root,self.source,question='601728')['status'], 'no_exact_match')
            ident=theme.paste(self.root, '2026-11-30,12.35,29000\n2026-12-01,12.40,35000')['article_id']
            self.assertEqual(ev.query(self.root,ident,question='哪天价格上涨？',model='local')['status'], 'not_rankable')

    def test_verified_sentence_replay_and_query_isolation(self):
        def answer(path, payload):
            self.assertEqual(path,'chat')
            return {'done':True,'message':{'content':'{"ids":[2]}'}}
        with patch.object(ev,'request',side_effect=answer):
            r=ev.query(self.root,self.source,question='限制是什么？',model='local')
        self.assertEqual(r['evidence'],[{'sentence':2,'line':2,'quote':'协议称36个月内不存在注入资产的计划。'}])
        with patch.object(ev,'request',side_effect=AssertionError('replay contacted model')):
            self.assertEqual(ev.query(self.root,self.source,question='限制是什么？',model='local',offline=True),r)
            with self.assertRaises(ValueError): ev.query(self.root,self.source,question='订单？',model='local',offline=True)

    def test_abstention_is_not_model_error(self):
        for response,status in [('{"ids":[]}', 'no_selected_evidence'), ('{"ids":[999]}', None)]:
            with patch.object(ev,'request',return_value={'done':True,'message':{'content':response}}):
                if status: self.assertEqual(ev.query(self.root,self.source,question='有多少订单？',model='local')['status'],status)
                else:
                    with self.assertRaises(ValueError): ev.query(self.root,self.source,question='有多少订单？',model='local')

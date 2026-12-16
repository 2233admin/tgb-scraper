import unittest
from nmd_runtime.theme import extract


class ThemeClaims(unittest.TestCase):
    def test_list_comparison_has_local_subject(self):
        r=extract({'title':'板块', 'tags':['甲股份'], 'text':'甲股份（已交付）、乙科技（客户复购、最对标丙电子）。'})
        self.assertEqual([(c['issuer'],c['target_phrase']) for c in r['author_comparisons']], [('乙科技','丙电子')])

    def test_question_not_a_comparison(self):
        r=extract({'title':'动态','tags':['甲股份'],'text':'甲股份：产品是否对标乙公司？'})
        self.assertFalse(r['author_comparisons'])

    def test_parallel_business_not_directional(self):
        r=extract({'title':'市场', 'tags':['甲公司','乙公司'], 'text':'【甲公司】\n已有液冷项目。\n【乙公司】\n液冷项目尚未确认。'})
        self.assertFalse(r['author_comparisons'])
        self.assertEqual(r['shared_axes'][0]['axis'],'液冷')
        self.assertEqual(r['issuer_evidence'][1]['quote'],'液冷项目尚未确认。')

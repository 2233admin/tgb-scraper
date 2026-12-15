import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from nmd_runtime import theme
from test_theme_identity import registry


class Paste(unittest.TestCase):
    def test_teaser_and_product_roles(self):
        full = '行业需求增长，#星海电子，公司控股子公司星辰公司有冷却设备，可支持园区、机房等场景。'
        text = '**' + full[:32] + '…**\n\n' + full
        with TemporaryDirectory() as d:
            registry(Path(d), ('星海电子', '600001'))  # Isolated test directory, not production issuer evidence.
            result = theme.paste(Path(d), text)
            self.assertEqual(result['omitted_preview_lines'], [1])
            [lead] = result['tagged_leads']
            self.assertEqual((lead['issuer'], lead['subsidiary'], lead['product'], lead['potential_use']), ('星海电子', '星辰公司', '冷却设备', '可支持园区、机房等场景'))
            self.assertEqual(lead['context_quote'], '行业需求增长')
            self.assertEqual(lead['line'], 3)
            self.assertEqual(lead['quote'], full)
            self.assertEqual(lead['status'], 'source_claim_unverified')
            self.assertIsNone(result['published_at_raw'])
            replay = theme.run(Path(d), result['article_id'], offline=True)
            self.assertEqual(replay['tagged_leads'], [lead])

    def test_negation_and_different_headline(self):
        with TemporaryDirectory() as d:
            registry(Path(d), ('星海电子', '600001'))
            r = theme.paste(Path(d), '**需求上升…**\n需求下降，#星海电子，公司控股子公司星辰公司尚无冷却设备。')
            self.assertEqual(r['omitted_preview_lines'], [])
            self.assertIsNone(r['tagged_leads'][0]['product'])
            self.assertIn('尚无', r['tagged_leads'][0]['quote'])

    def test_reject_blank(self):
        with TemporaryDirectory() as d, self.assertRaises(ValueError):
            theme.paste(Path(d), ' \n ')

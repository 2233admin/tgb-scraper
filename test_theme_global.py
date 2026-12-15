from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from nmd_runtime import theme, theme_business, theme_identity


class GlobalTheme(TestCase):
    def test_market_scoped_replay_and_unmatched_status(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            text = 'Apple announced a new model.'
            first = theme.paste(root, text, market='US', model='test')
            self.assertEqual(first['semantic']['coverage'], 'directory_unavailable')
            self.assertEqual(first['semantic']['model_calls'], 0)
            second = theme.paste(root, text, market='JP')
            self.assertNotEqual(first['article_id'], second['article_id'])
            self.assertEqual(theme.run(root, first['article_id'], offline=True, model='test'), first)

    def test_official_article_preserves_non_chinese_claims(self):
        text = 'Apple introduced a computer.\nIts GPU is faster than M5.\nIt will ship November 6.'
        url = 'https://www.apple.com/newsroom/2026/10/sample/'
        article = dict(url=url, market='US', publisher_name='Apple', title='New computer', author='Apple',
                       published_at_raw='2026-10-27', text=text, tags=[], fetched_at='2026-12-11T00:00:00Z')
        directory = ({'Apple': {'AAPL'}}, {'status':'disclosure_directory','market':'US','sha256':'test'})
        answer = {'events':[dict(company='Apple', kind='business', clause=1, target='',basis=''),
                            dict(company='Apple', kind='comparison',clause=2,target='M5',basis='GPU'),
                            dict(company='Apple', kind='expectation',clause=3,target='',basis='')], 'model_calls':1}
        with TemporaryDirectory() as tmp, patch.object(theme_identity,'_load',return_value=directory), \
                patch('nmd_runtime.global_articles.fetch_article',return_value=article), \
                patch.object(theme_business,'infer',return_value=answer):
            root=Path(tmp)
            result=theme.run(root,url,model='test')
            self.assertEqual(result['operating_statements'][0]['code'],'AAPL')
            self.assertEqual(result['author_comparisons'][0]['target_phrase'],'M5')
            self.assertIsNone(result['author_comparisons'][0]['target_code'])
            self.assertEqual(result['business_expectations'][0]['span'],'It will ship November 6.')
            self.assertEqual(result['issuer_registry']['market'],'US')
            self.assertEqual(theme.run(root,url,offline=True,model='test'),dict(result,offline=True))

    def test_available_registry_without_match_skips_model(self):
        with TemporaryDirectory() as tmp, patch.object(theme_identity,'_load',return_value=({'Apple':{'AAPL'}},{'status':'disclosure_directory','market':'US','sha256':'test'})), patch.object(theme_business,'request',side_effect=AssertionError('unexpected model call')):
            result=theme.paste(Path(tmp),'No listed issuer is mentioned.',market='US',model='test')
            self.assertEqual(result['semantic']['coverage'],'no_matched_issuer')
            self.assertEqual(result['semantic']['model_calls'],0)

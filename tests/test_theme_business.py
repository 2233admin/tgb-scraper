import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from nmd_runtime import theme, theme_business as semantic
from test_theme_identity import registry


class SemanticEvents(unittest.TestCase):
    text = '消息：云岭(600123)拟建新厂。\n另一家企业已经发货。'
    row = dict(company='云岭',clause=1,kind='expectation',target='',basis='')

    def test_quote_grounding_and_replay_without_provider(self):
        with TemporaryDirectory() as d, patch.object(semantic,'infer',return_value={'events':[self.row,dict(self.row,company='外部企业'),dict(self.row,clause=2)]}) as provider:
            root=Path(d)
            registry(root, ('云岭','600123'))
            real=theme.paste(root,self.text,model='test')
            row,=real['semantic']['company_claims']
            self.assertEqual((row['quote'],row['code'],row['span']),('消息：云岭(600123)拟建新厂。','600123','消息：云岭(600123)拟建新厂'))
            self.assertEqual(len(real['semantic']['rejected']),2)
            provider.side_effect=AssertionError('offline called inference')
            self.assertEqual(real,theme.run(root,real['article_id'],model='test',offline=True))
            with self.assertRaisesRegex(ValueError,'no saved semantic extraction'):
                theme.run(root,real['article_id'],model='different',offline=True)

    def test_failed_inference_not_empty_and_keeps_raw(self):
        with TemporaryDirectory() as d, patch.object(semantic,'infer',side_effect=ValueError('unavailable')):
            registry(Path(d), ('云岭','600123'))
            old=theme.paste(Path(d),self.text)
            with self.assertRaisesRegex(ValueError,'unavailable'): theme.paste(Path(d),self.text,model='test')
            self.assertEqual(old,theme.run(Path(d),old['article_id'],offline=True))

    def test_invalid_provider_and_size(self):
        with self.assertRaisesRegex(ValueError,'events array'): semantic.validate(self.text,{})
        with self.assertRaisesRegex(ValueError,'exceeds'): semantic.infer('x'*100001,'test')
        self.assertEqual(semantic.validate(self.text,{'events':[]})['company_claims'],[])

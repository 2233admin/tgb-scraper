import unittest
from unittest.mock import MagicMock, patch
from nmd_runtime import current_docs as docs


class DocumentReceipts(unittest.TestCase):
    def test_incomplete_document_cannot_publish_text(self):
        with patch.object(docs.policy_docs, 'collect', return_value={'status':'directory_only','reason':'no original','text':'preview'}):
            with self.assertRaisesRegex(ValueError, 'directory-only'):
                docs.collect('policy', include_text=True)

    def test_budget_stops_before_opening_fourth_connection(self):
        reply = MagicMock(status=200, length=1)
        reply.read.return_value = b'x'
        with patch.object(docs, 'HTTPSConnection') as http:
            http.return_value.getresponse.return_value.__enter__.return_value = reply
            fetch = docs.Fetch()
            for _ in range(3):
                fetch(docs.policy_docs.INDEX)
            with self.assertRaisesRegex(ValueError, 'budget'):
                fetch(docs.policy_docs.INDEX)
            self.assertEqual((fetch.bytes, http.call_count), (3, 3))

    def test_receipt_and_expanded_body_agree(self):
        def policy(_):
            return {'status':'full_text', 'source_id':'demo', 'text':'正文。'}
        with patch.object(docs.policy_docs, 'collect', policy):
            receipt, body = docs.collect('policy'), docs.collect('policy', include_text=True)
        self.assertNotIn('text', receipt)
        self.assertEqual((receipt['text_sha256'], receipt['characters']), (body['text_sha256'], len(body['text'])))

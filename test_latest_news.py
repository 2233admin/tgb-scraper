import unittest
from unittest.mock import MagicMock, patch

from nmd_runtime import latest_news


class TransportTests(unittest.TestCase):
    def test_rejects_redirect_and_capped_response(self):
        response = MagicMock()
        url = latest_news.ARTICLE_LIST
        with patch.object(latest_news, 'HTTPSConnection') as connection:
            connection.return_value.getresponse.return_value.__enter__.return_value = response
            for status, payload in [(302, b''), (200, b'x' * (latest_news.MAX_BYTES + 1))]:
                with self.subTest(status=status):
                    response.status = status
                    response.read.return_value = payload
                    with self.assertRaises(ValueError):
                        latest_news.get(url)
            self.assertEqual(connection.call_count, 2)

    def test_no_arbitrary_host_or_kind(self):
        with patch.object(latest_news, 'HTTPSConnection') as connection:
            for url in ['http://localhost/', 'https://localhost/', 'https://example.com/']:
                with self.assertRaises(ValueError):
                    latest_news.get(url)
            with self.assertRaises(ValueError):
                latest_news.collect('archive')
            connection.assert_not_called()

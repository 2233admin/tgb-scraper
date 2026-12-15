import unittest

if __package__:
    from .public_rss import MAX_BYTES, parse_rss
else:
    from public_rss import MAX_BYTES, parse_rss


class PublicRSSTest(unittest.TestCase):
    def test_item_projection(self):
        item = ('<item><title>A &amp; B</title><link>https://example.org/a</link>'
                '<pubDate>Wed, 01 Jan 2025 12:00:00 GMT</pubDate>'
                '<description>' + 'x' * 400 + '</description>'
                '<body>not a snippet</body></item>')
        items = parse_rss(('<rss><channel>' + item * 21 + '</channel></rss>').encode())
        self.assertEqual(items, [{'title': 'A & B', 'link': 'https://example.org/a',
                                  'published': 'Wed, 01 Jan 2025 12:00:00 GMT',
                                  'snippet': 'x' * 280}] * 20)

    def test_rejects_non_feed_dtd_and_oversize(self):
        for data in (b'<html/>', b'<!DOCTYPE rss><rss><channel/></rss>', b'x' * (MAX_BYTES + 1)):
            with self.subTest(prefix=data[:20]), self.assertRaises(ValueError):
                parse_rss(data)


if __name__ == '__main__':
    unittest.main()

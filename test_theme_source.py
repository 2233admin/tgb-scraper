import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from nmd_runtime.theme_source import _html_to_text, _parse_article, fetch_article

FIXTURE = Path("F:/temp/theme-1hz7-original.html")
URL = "https://www.jiuyangongshe.com/a/1hz7tbt41xm"


def _fixture_html() -> str:
    return FIXTURE.read_bytes().decode("utf-8-sig")


class ThemeSource(unittest.TestCase):
    def test_fixture_binds_all_fields(self):
        article = _parse_article(URL, "1hz7tbt41xm", _fixture_html(), "2026-12-11T00:00:00+00:00")
        self.assertEqual(article["url"], URL)
        self.assertEqual(article["title"], "景区板块重点“猴”概念标的，峨眉山/三特索道")
        self.assertEqual(article["author"], "逻辑挖掘王")
        self.assertEqual(article["published_at_raw"], "2026-12-10 11:42:19")
        self.assertEqual(article["tags"], ["峨眉山A", "三特索道"])
        self.assertIn("【峨眉山】", article["text"])
        self.assertIn("【三特索道】", article["text"])
        self.assertIn("猴岛项目25年营收/利润0.91/0.25亿元", article["text"])
        self.assertNotIn("<", article["text"])
        self.assertNotIn("暂无数据", article["text"])
        datetime.fromisoformat(article["fetched_at"])

    def test_fixture_text_box_is_empty_premise(self):
        html = _fixture_html()
        self.assertIn('class="text-box', html)
        self.assertIn("window.__NUXT__=", html)

    def test_payload_must_match_url(self):
        with self.assertRaises(ValueError):
            _parse_article(
                "https://www.jiuyangongshe.com/a/otherid123",
                "otherid123",
                _fixture_html(),
                "2026-12-11T00:00:00+00:00",
            )

    def test_rejects_meta_only_page(self):
        html = (
            "<html><head><title>景区板块重点标的</title>"
            '<meta name="description" content="猴岛索道"></head>'
            '<body><div class="text-box"></div></body></html>'
        )
        with self.assertRaises(ValueError):
            _parse_article(URL, "1hz7tbt41xm", html, "2026-12-11T00:00:00+00:00")

    def test_strips_scripts_and_breaks(self):
        text = _html_to_text(
            "<html><head><script>var x=1;</script></head>"
            "<body><style>.a{}</style><p>第一行<br>第二行</p><p>第三行</p></body></html>"
        )
        self.assertEqual(text, "第一行\n第二行\n第三行")

    def test_rejects_bad_urls_without_network(self):
        for bad in (
            "http://www.jiuyangongshe.com/a/1hz7tbt41xm",
            "https://www.jiuyangongshe.com/a/ABC",
            "https://www.jiuyangongshe.com/a/1hz7tbt41xm?q=1",
            "https://www.jiuyangongshe.com/a/1hz7tbt41xm#x",
            "https://evil.com/a/1hz7tbt41xm",
            "https://www.jiuyangongshe.com/b/1hz7tbt41xm",
            "not a url",
        ):
            with self.assertRaises(ValueError):
                fetch_article(bad)

    def test_fetch_article_uses_bounded_get(self):
        payload = FIXTURE.read_bytes()

        class FakeResponse:
            status = 200

            def read(self, n=-1):
                return payload

            def close(self):
                pass

        class FakeConn:
            def __init__(self, *args, **kwargs):
                pass

            def request(self, method, path, headers=None):
                self.method, self.path, self.headers = method, path, headers

            def getresponse(self):
                return FakeResponse()

            def close(self):
                pass

        with patch("nmd_runtime.theme_source.HTTPSConnection", FakeConn):
            article = fetch_article(URL)
        self.assertEqual(article["title"], "景区板块重点“猴”概念标的，峨眉山/三特索道")
        self.assertEqual(article["tags"], ["峨眉山A", "三特索道"])
        self.assertIsInstance(article["text"], str)
        self.assertTrue(article["text"])

    def test_fetch_article_rejects_http_error(self):
        class BadResponse:
            status = 404

            def read(self, n=-1):
                return b""

            def close(self):
                pass

        class BadConn:
            def __init__(self, *args, **kwargs):
                pass

            def request(self, *args, **kwargs):
                pass

            def getresponse(self):
                return BadResponse()

            def close(self):
                pass

        with patch("nmd_runtime.theme_source.HTTPSConnection", BadConn):
            with self.assertRaises(ValueError):
                fetch_article(URL)


if __name__ == "__main__":
    unittest.main()

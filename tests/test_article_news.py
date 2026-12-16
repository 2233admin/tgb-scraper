import unittest

from nmd_runtime.article_news import parse_article, select_article, valid_detail

URL = "https://www.chinanews.com.cn/cj/2026/01-02/12345678.shtml"
LEAD = "中新网某城1月2日电 (虚构记者)虚构导语。"
PAGE = f"""<html><body><h1 class="content_left_title">样本标题</h1>
<span id="pubtime_baidu">2026-01-02 12:00:00</span><span id="source_baidu">来源：中国新闻网</span>
<div class="left_zw"><p>{LEAD}</p><div>图片说明</div><p>样本结尾。(完)</p></div></body></html><!--<meta name="demo"/>--><!--publisher stamp-->"""


class ArticleNewsTests(unittest.TestCase):
    def test_feed_to_body(self):
        feed = f"""<rss><channel><item><title>样本标题</title><link>{URL}</link><description>{LEAD}</description>
        <pubDate>Fri, 2 Jan 2026 12:00:00 +0800</pubDate></item></channel></rss>"""
        url, title = select_article(feed.encode())
        row = parse_article(PAGE.encode(), url, title)
        self.assertEqual(row["text"], LEAD + "\n\n样本结尾。(完)")
        self.assertEqual(row["published_at"], "2026-01-02T12:00:00+08:00")

    def test_dialogue_headline_uses_rss_date_without_reading_body(self):
        from unittest.mock import patch
        from nmd_runtime import latest_news

        feed = f"<rss><channel><item><title>目录标题</title><link>{URL}</link><description>{LEAD}</description><pubDate>Fri, 2 Jan 2026 12:00:00 +0800</pubDate></item></channel></rss>"
        with patch.object(latest_news, "get", side_effect=[feed.encode()]):
            item = latest_news.collect("headline")
        self.assertEqual(
            (item["url"], item["published_at"], item["title"]),
            (URL, "2026-01-02T12:00:00+08:00", "目录标题"),
        )
        self.assertNotIn("text", item)

    def test_invalid_details(self):
        for old, new in [
            ("(完)", ""),
            ("(完)", "登录后阅读(完)"),
            ("</html>", ""),
            ("样本标题", "别的标题"),
            ("中国新闻网", "其他媒体"),
            ("<body>", '<body><div class="left_zw"></div>'),
        ]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                parse_article(PAGE.replace(old, new).encode(), URL, "样本标题")

    def test_url_boundary(self):
        for url in (
            URL + "?",
            URL + "#",
            URL.replace("https:", "http:"),
            URL.replace("/cj/", "/other/"),
            URL.replace(".cn/", ".cn:443/"),
            URL.replace("www.", "user@www."),
        ):
            self.assertFalse(valid_detail(url))

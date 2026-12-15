import unittest

from nmd_runtime.undated_broadcast import CCTV, READHUB, query


class UndatedBroadcastTests(unittest.TestCase):
    def test_cctv_segment_label_does_not_make_it_an_episode(self):
        url = "https://tv.cctv.com/2024/02/29/VIDEabc.shtml"

        def page(title):
            return f'<a href="{url}"><i>完整版</i>{title}</a>'

        full = "《新闻联播》 20240229 19:00"
        segment = page("[视频]苹果")
        get = {CCTV: (segment + page(full) + "</html>").encode()}.__getitem__
        self.assertEqual(
            query("cctv-early", "联播", get)["rows"],
            [dict(date="2024-02-29", title=full, url=url)],
        )
        self.assertEqual(query("cctv-early", "苹果", get)["rows"], [])
        for body in (segment, page(full.replace("0229", "0228")), "blocked"):
            with self.subTest(body=body), self.assertRaises(ValueError):
                query("cctv-early", "", lambda _: (body + "</html>").encode())

    def test_cctv_all_episode_links_regardless_of_attribute_order(self):
        urls = [f"https://tv.cctv.com/2024/03/0{d}/VIDEx{d}.shtml" for d in (1, 2)]
        body = (
            f'<a href="{urls[0]}"><i>完整版</i>《新闻联播》 20240301</a>'
            f"<a class='ep' href='{urls[1]}'><i>完整版</i>《新闻联播》 20240302</a>"
            f'<a data-href="{urls[1]}" href="/segment"><i>完整版</i>《新闻联播》 20240303</a></html>'
        )
        result = query("cctv-early", "", lambda _: body.encode())
        self.assertEqual(
            [(r["date"], r["url"]) for r in result["rows"]],
            [("2024-03-01", urls[0]), ("2024-03-02", urls[1])],
        )

    def test_digest_follows_only_three_distinct_newest_edition_links(self):
        days = ["2024-03-01", "2024-02-29", "2024-02-28", "2024-02-27"]
        links = "".join(f'<a href="/daily/{day}">往期</a>' for day in days[::-1] + days)
        pages = {
            READHUB: ("<title>Readhub 每日早报</title>" + links + "</html>").encode()
        }
        for i, day in enumerate(days[:3]):
            pages[f"{READHUB}/{day}"] = (
                f"<title>Readhub 每日早报 {day}</title>"
                f'<h2><a href="/topic/t{i}">AI {i}</a></h2></html>'
            ).encode()
        result = query("readhub-digest", "ai 1", pages.__getitem__)
        self.assertEqual(
            result["rows"],
            [dict(date=days[1], url="https://readhub.cn/topic/t1", title="AI 1")],
        )
        self.assertEqual(result["url"], READHUB)
        self.assertIn(days[2], result["scope"])
        self.assertEqual(
            query("readhub-digest", "missing", pages.__getitem__)["rows"], []
        )
        pages[f"{READHUB}/{days[2]}"] = pages[f"{READHUB}/{days[0]}"]
        with self.assertRaisesRegex(ValueError, "identity"):
            query("readhub-digest", "missing", pages.__getitem__)

    def test_topic_search_or_block_page_is_not_an_empty_digest(self):
        for body in (
            '<h2><a href="/topic/t1">AI</a></h2>',
            "<title>Readhub 每日早报</title>",
            "blocked",
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                query("readhub-digest", "AI", lambda _: (body + "</html>").encode())

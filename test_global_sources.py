from io import BytesIO
from unittest import TestCase
from nmd_runtime import global_articles as articles, global_issuers as issuers


class SourceParsers(TestCase):
    def test_korean_directory_keeps_codes_as_text(self):
        html='<table><tr><th>회사명</th><th>시장구분</th><th>종목코드</th></tr><tr><td>삼성전자</td><td>유가</td><td>005930</td></tr><tr><td>엔키화이트햇</td><td>코스닥</td><td>0091L0</td></tr></table>'
        names,meta=issuers.parse('KR',{issuers.SOURCES['KR'][0]:html.encode('cp949')})
        self.assertEqual(names['삼성전자'],{'005930'})
        self.assertEqual(names['엔키화이트햇'],{'0091L0'})
        self.assertEqual(meta['exchanges']['005930'],'KOSPI')

    def test_japanese_bilingual_common_stocks_only(self):
        from openpyxl import Workbook
        def workbook(headers, rows):
            b=Workbook(); b.active.append(headers)
            for row in rows: b.active.append(row)
            stream=BytesIO(); b.save(stream); b.close(); return stream.getvalue()
        jp=workbook(['日付','コード','銘柄名','市場・商品区分'],[[20261130,7203,'トヨタ自動車','プライム（内国株式）'],[20261130,25935,'伊藤園第１種優先株式','プライム（内国株式）']])
        en=workbook(['Effective Date','Local Code','Name (English)','Section/Products'],[[20261130,7203,'TOYOTA MOTOR CORPORATION','Prime Market (Domestic)'],[20261130,25935,'Class-A Preferred Stock of ITO EN,LTD.','Prime Market (Domestic)']])
        names,meta=issuers.parse('JP',dict(zip(issuers.SOURCES['JP'],(jp,en))))
        self.assertEqual(names['トヨタ自動車'],{'7203'})
        self.assertEqual(names['TOYOTA MOTOR CORPORATION'],{'7203'})
        self.assertNotIn('25935',meta['exchanges'])

    def test_nasdaq_common_stock_and_ambiguous_legal_alias(self):
        a=b'Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF|NextShares\nAAPL|Apple Inc. - Common Stock|Q|N|N|40|N|N\nFAKE|Apple Corp. - Common Stock|Q|N|N|100|N|N\nETF|ABC - Common Stock|Q|N|N|100|Y|N\nFile Creation Time: 1211202610:01|||||||'
        b=b'ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol\nB|Other Co. Common Stock|N|B|N|100|N|B\nFile Creation Time: 1211202610:01|||||||'
        names,meta=issuers.parse('US',dict(zip(issuers.SOURCES['US'],(a,b))))
        self.assertEqual(names['Apple'],{'AAPL','FAKE'})
        self.assertEqual(names['Apple Inc.'],{'AAPL'})
        self.assertNotIn('ETF',meta['exchanges'])

    def test_apple_body_not_meta_description(self):
        url='https://www.apple.com/newsroom/2026/10/example/'
        html='<h1 class="hero-headline">Apple release</h1><span class="category-eyebrow__date">October 27, 2026</span><meta name="description" content="summary"><div class="pagebody-copy"><ul><li>First detail.</li><li>Second detail.</li></ul></div>'
        self.assertEqual(articles.parse_article(url,html,'now')['text'],'First detail.\nSecond detail.')
        with self.assertRaises(ValueError): articles.parse_article(url,html.split('<div')[0],'now')

    def test_toyota_stops_at_footer(self):
        url='https://global.toyota/jp/newsroom/toyota/123.html'
        html='<meta property="og:site_name" content="トヨタ自動車株式会社 公式サイト"><div class="contents_main"><div class="section html article_info"><h1 class="title">新型車</h1><p class="date">2026年11月25日</p></div><div class="section html"><p>TOYOTAは、発売します。</p><p class="vertical_end">以上</p><p>footer</p></div></div>'
        row=articles.parse_article(url,html,'now')
        self.assertEqual((row['publisher_legal'],row['text']),('トヨタ自動車','TOYOTAは、発売します。'))

    def test_samsung_slug_and_visible_body(self):
        url='https://news.samsung.com/kr/삼성전자-공식-뉴스'
        html='<h1 class="single-title">발표</h1><p class="single-date">2026/12/03</p><div class="single_contents"><p>삼성전자는 발표했다.</p></div><p>not body</p>'
        regional=html.replace('2026/12/03','스웨덴, 2026/12/03')
        self.assertEqual(articles.parse_article(url,regional,'now')['published_at_raw'],'2026-12-03')
        self.assertEqual(articles.parse_article(url,html,'now')['text'],'삼성전자는 발표했다.')
        self.assertEqual(articles.market_for_url(articles.canonical_url(url)),'KR')
        with self.assertRaises(ValueError): articles.market_for_url('https://news.samsung.com.evil.test/kr/article')

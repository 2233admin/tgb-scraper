import json
import unittest
from unittest.mock import Mock, patch

from nmd_runtime import research_docs


DAY = '2026-01-15'
BASE = 'https://data.eastmoney.com/report/'
ORIGINAL = 'https://pdf.dfcfw.com/pdf/H3_AP880045_1.pdf?100045.pdf'
RAW = b'%PDF-invented payload passed to the extractor'
ORG = '样本证券股份有限公司'
INDUSTRY = dict(title='虚构行业《样本条例》学习笔记：一份虚构的行业结论', infoCode='AP880001',
                orgName=ORG, orgSName='样本证券', publishDate=DAY + ' 00:00:00.000',
                researcher='张样,李例', attachPages=2)
STRATEGY = dict(title='样本周报：明确的虚构策略标题', id=880002, encodeUrl='Fa+ke/ID=',
                orgName=ORG, orgSName='样本证券', publishDate=DAY + ' 00:00:00.000')
DETAILS = {'industry': BASE + 'zw_industry.jshtml?infocode=AP880001',
           'strategy': BASE + 'zw_strategy.jshtml?encodeUrl=Fa+ke/ID='}


def link(url=ORIGINAL):
    return f'<a class="pdf-link" href="{url}"><span></span> 查看PDF原文 </a>'


class ResearchDocsTests(unittest.TestCase):
    def collect(self, kind, row, pages, *, links=None, heading=None, raw=RAW, extra_rows=()):
        """No network: an incorrect method, URL, order or fourth call fails the test."""
        endpoint, qtype = ('list', 1) if kind == 'industry' else ('jg', 2)
        listing = (f'https://reportapi.eastmoney.com/report/{endpoint}?beginTime=2026-01-08'
                   f'&endTime={DAY}&pageNo=1&pageSize=1&qType={qtype}')
        title = row.get('title', '') if heading is None else heading
        detail = f'<h1>{title}</h1>{link() * 2 if links is None else links}'
        rows = ([row] if row else []) + list(extra_rows)
        responses = [(listing, json.dumps({'data': rows}).encode()),
                     (DETAILS[kind], detail.encode()), (ORIGINAL, raw)]
        self.urls = []

        def fetch(url, *, form=None, limit):
            expected, response = responses[len(self.urls)]
            self.assertIsNone(form)
            self.assertEqual(url, expected)
            self.urls.append(url)
            if isinstance(response, Exception):
                raise response
            self.assertLessEqual(len(response), limit)
            return response

        self.pdf = Mock(side_effect=pages if isinstance(pages, Exception) else None, return_value=pages)
        with patch.object(research_docs, '_today', return_value=research_docs.date.fromisoformat(DAY)):
            return research_docs.collect(kind, fetch, self.pdf)

    def assert_directory(self, result, requests):
        self.assertEqual(result['status'], 'directory_only')
        self.assertTrue(result['reason'])
        self.assertEqual((result['text'], result['pages']), ('', 0))
        self.assertEqual(len(self.urls), requests)

    def test_strategy_full_report_is_linked_not_guessed_from_id(self):
        pages = ['样本周报\n样本证券研究中心\n明确的虚构策略标题', '策略结果，来自虚构的正文。']
        result = self.collect('strategy', STRATEGY, pages)
        self.pdf.assert_called_once_with(RAW)
        self.assertEqual(result['status'], 'full_text')
        self.assertEqual(result['source_id'], 'eastmoney-strategy-880002')
        self.assertEqual(result['publisher'], ORG)
        self.assertEqual(result['title'], STRATEGY['title'])
        self.assertEqual(result['published_at'], DAY + 'T00:00:00+08:00')
        self.assertEqual(result['url'], ORIGINAL)
        self.assertEqual(result['detail_url'], DETAILS['strategy'])
        self.assertEqual((result['pages'], result['text']), (2, '\n\n'.join(pages)))

    def test_industry_cover_with_separate_sector_and_publisher_colophon(self):
        pages = ['《样本条例》学习笔记\n一份虚构的行业结论\n虚构行业\n张样 李例', ORG + ' 研究声明及虚构结论']
        result = self.collect('industry', INDUSTRY, pages)
        self.assertEqual(result['status'], 'full_text')
        self.assertEqual(result['source_id'], 'eastmoney-industry-AP880001')
        self.assertEqual(result['publisher_match'], 'cover_byline_and_imprint')
        self.assertEqual(result['text'], '\n\n'.join(pages))

    def test_rejects_stale_first_row_without_trying_a_second(self):
        stale = dict(STRATEGY, publishDate='2025-12-31 00:00:00.000')
        result = self.collect('strategy', stale, [], extra_rows=[STRATEGY])
        self.assert_directory(result, 1)
        self.assertIn('date', result['reason'])

    def test_row_and_detail_evidence_required_before_download(self):
        for row, changes, requests in [({}, {}, 1), (dict(STRATEGY, encodeUrl=None), {}, 1),
                                       (STRATEGY, {'heading': '另一份研报'}, 2),
                                       (STRATEGY, {'links': f'<a href="{ORIGINAL}">相关附件</a>'}, 2),
                                       (STRATEGY, {'links': link().replace('查看PDF原文', '查看摘要')}, 2),
                                       (STRATEGY, {'links': link() + link(ORIGINAL.replace('045', '046'))}, 2),
                                       (STRATEGY, {'links': link(ORIGINAL.replace('dfcfw.com', 'dfcfw.com.invalid'))}, 2)]:
            with self.subTest(row=row, changes=changes):
                self.assert_directory(self.collect('strategy', row, [], **changes), requests)
                self.pdf.assert_not_called()

    def test_wrong_cover_or_incomplete_original_is_not_text(self):
        cover = INDUSTRY['title'] + '\n样本证券研究中心'
        for pages in ([cover, ' \n '], [], [cover], ['引用其他标题\n样本证券', cover],
                      [INDUSTRY['title'] + '\n其他证券', '正文'],
                      [INDUSTRY['title'] + '\n张样', ORG], ['一份虚构的行业结论\n样本证券', '正文'],
                      ValueError('cannot extract this PDF')):
            with self.subTest(pages=pages):
                self.assert_directory(self.collect('industry', INDUSTRY, pages), 3)

    def test_missing_or_non_pdf_original_is_not_extracted(self):
        for raw in (OSError('unavailable'), b'<html>sign in</html>'):
            with self.subTest(raw=raw):
                self.assert_directory(self.collect('strategy', STRATEGY, [], raw=raw), 3)
                self.pdf.assert_not_called()

    def test_unsupported_category_never_fetches(self):
        with self.assertRaises(ValueError):
            research_docs.collect('stock', self.fail, self.fail)

from datetime import date

import httpx
import pytest

from finance_topics import classify
from history.cnstock_paper import fetch

DAY = date(2018, 12, 28)


def section(number, name, href, headline):
    return f'<div class="section"><h2><a href="node_{number}.htm">{name}</a></h2><ul><li><h3><a href="{href}">{headline}</a></h3></li></ul></div>'


def test_count_one_article_not_one_per_page_or_topic():
    link = 'content_100.htm'
    story = section(700, '1版 封面', link, '上期所原油期货交易')
    body = ('<html><head><title>2018年12月28日|上海证券报</title><base href="https://paper.cnstock.com/html/2018-12/28/">'
            '<meta name="description" content="第2018-12-28期"></head><body><div class="paper-list">'+story+story
            +section(5, '2版 信息披露', 'content_101.htm', 'A股基金分红公告')+'</div></body></html>')
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body))) as client:
        row, = fetch(client, DAY)
        assert row['edition_date'] == str(DAY) and 'published_at' not in row
        assert row['key'] == 'cnstock-paper:100' and row['section'] == '1版 封面'
        assert set(row['topic_evidence']) == {'国内期货', '大宗商品'}
        assert not row['body_complete'] and 'text' not in row
        with pytest.raises(ValueError, match='issue identity'):
            fetch(client, date(2018,12,27))


def test_ambiguous_headlines_do_not_satisfy_missing_topics():
    assert classify('ETF基金再度扩容') == {}
    assert '海外ETF' not in classify('境内上市的美股ETF')
    assert not {'国内期货','国际期货'}.intersection(classify('原油期货'))
    assert '灾害事故' not in classify('科技企业吸引资金')
    assert '海外ETF' in classify('ETF在纽约上市')

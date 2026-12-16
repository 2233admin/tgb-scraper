import json
from pathlib import Path

import pytest

from news import parse_web_html


SOURCES = {
    src['id']: src
    for src in json.loads((Path(__file__).resolve().parents[1] / 'sources.json').read_text(encoding='utf-8'))['sources']
}


@pytest.mark.parametrize(('href', 'listed', 'expected'), [
    ('./202512/t20251231_3308621.shtml', '12/31  23:55', '2025-12-31 23:55'),
    ('./202512/t20251231_3308621.shtml', '01/01 00:05', ''),
    ('https://example.org/t20251231_3308621.shtml', '12/31 23:55', ''),
    ('./202512/t20251231_3308621.shtml', '23:55', ''),
])
def test_ce_domestic_date_requires_matching_article_day(href, listed, expected):
    page = f'<ul class="con"><li><span class="f1"><a href="{href}">News</a></span><span class="f2">{listed}</span></li></ul>'
    rows = parse_web_html(SOURCES['cn-ce-xwzx'], page)
    assert [row['created_at'] for row in rows] == ([expected] if expected else [])


@pytest.mark.parametrize(('listed', 'expected'), [
    ('[ 2025/12/31  16:55 ]', '2025-12-31 16:55'),
    ('[ 2025/02/29  16:55 ]', ''),
    ('', ''),
])
def test_ce_rolling_date_uses_only_the_listed_timestamp(listed, expected):
    page = (
        '<table><tr><td class="font14">'
        '<a href="../stock/gsgdbd/202512/t20251231_3306441.shtml">News 15:00</a>'
        f'<span class="rq1">{listed}</span></td></tr></table>'
    )
    rows = parse_web_html(SOURCES['cn-ce-rolling'], page)
    assert [row['created_at'] for row in rows] == ([expected] if expected else [])

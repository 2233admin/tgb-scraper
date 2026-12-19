from datetime import date
from hashlib import sha256

import httpx
import pytest

from history.safe_qa import HOST, fetch_article

DAY = date(2018,1,7)
URL = HOST+'/safe/2018/0107/8141.html'
TITLE = '国家外汇管理局有关负责人答记者问'
ENTRY = dict(url=URL,title=TITLE,index_url=HOST+'/safe/sjjd/index_42.html',index_sha256='1'*64)


def page():
    return ('<html><meta name="ArticleTitle" content="'+TITLE+'"><meta name="PubDate" content="2018-01-07">'
            '<meta name="columndisplayname" content="数据解读"><meta name="ContentSource" content="国家外汇管理局">'
            '<div class="detail_tit">'+TITLE+'</div><div id="content" class="detail_content"><p>问：指标如何变化？</p>'
            '<p><span>答：</span>'+('统计期内出现明显变化。'*12)+'</p><p>未来仍需观察。</p></div><div>相关推荐</div></html>')


def parse(html):
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200,text=html))) as client:
        return fetch_article(client,DAY,ENTRY)


def test_body_ends_at_last_answer_and_not_outline():
    row = parse(page())
    assert row['text'].startswith('问：') and row['text'].endswith('未来仍需观察。')
    assert '相关推荐' not in row['text'] and sha256(row['text'].encode()).hexdigest()==row['text_sha256']
    assert row['use_status']=='reference_cache_only' and row['body_complete']


@pytest.mark.parametrize('before,after',[('2018-01-07','2018-01-08'),('content="国家外汇管理局"','content="转载"'),
                                        ('未来仍需观察。','<a href="2.html">下一页</a>'),('</html>','')])
def test_incomplete_or_wrong_release_rejected(before,after):
    with pytest.raises(ValueError): parse(page().replace(before,after))

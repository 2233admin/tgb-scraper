import json
import sqlite3
from urllib.parse import parse_qs

import httpx
import pymupdf
import pytest

import flash.followup as queue
from flash.filing import filing_issuer, inspect_filing


TITLE = '【样本科技：收到部分设备补偿款共计3.9亿元】'
BODY = TITLE + '金十数据12月6日讯，样本科技12月6日公告，近日，公司先后两次收到部分设备补偿款共计3.9亿元。'
SEED = dict(source='jin10-flash', title=TITLE, text=BODY, published_at='2026-12-06T08:30:22+00:00')
HIT = dict(secName='<em>样本科技</em>', secCode='000123', announcementId='123456', announcementTime=1796572800000,
           announcementTitle='关于收到部分设备补偿款的公告', adjunctUrl='finalpage/2026-12-07/123456.PDF')


def pdf(fact):
    with pymupdf.open() as doc:
        page = doc.new_page()
        for i, line in enumerate(['证券代码：000123 证券简称：样本科技', HIT['announcementTitle'], fact]):
            page.insert_text((30, 30 + 20*i), line, fontname='china-s', fontsize=11)
        return doc.tobytes()


def lookup(root, *, hits=None, more=False, fact='近日，公司先后两次收到部分设备补偿款共计39,000万元。'):
    hits = [HIT] if hits is None else hits
    calls = []
    def serve(req):
        calls.append(req.method)
        if req.method == 'POST':
            q = parse_qs(req.content.decode()); assert q['searchkey'] == ['样本科技']
            assert q['seDate'] == ['2026-12-04~2026-12-07']
            return httpx.Response(200, json={'announcements':hits, 'totalAnnouncement':len(hits), 'hasMore':more})
        return httpx.Response(200, content=pdf(fact))
    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        result = inspect_filing(client, SEED, root=root)
    return calls, result


def test_finds_source_and_verifies_event_in_pdf(tmp_path):
    calls, result = lookup(tmp_path)
    assert calls == ['POST','GET'] and result['outcome'] == 'issuer_original_matched'
    assert result['security_code'] == '000123' and result['evidence']['page'] == 1
    assert result['published_at_exact'] is None


@pytest.mark.parametrize('options,expected', [({'hits':[]}, ['POST']), ({'more':True}, ['POST']),
    ({'hits':[HIT, HIT | {'announcementId':'123457','adjunctUrl':'finalpage/2026-12-07/123457.PDF'}]},['POST']),
    ({'fact':'近日，公司先后两次收到部分设备补偿款共计400万元。'},['POST','GET'])])
def test_does_not_promote_partial_stale_or_ambiguous_evidence(tmp_path,options,expected):
    calls, result = lookup(tmp_path, **options)
    assert calls == expected and result['outcome'] == 'unknown'


def test_cited_issuer_not_headline_subject():
    assert filing_issuer(SEED) == '样本科技'
    assert not filing_issuer(SEED | {'text': TITLE+'交易所发布公告，将对样本科技进行问询。'})
    assert not filing_issuer(SEED | {'text': TITLE+'样本科技尚未发布公告。'})
    assert filing_issuer(SEED | {'text': BODY.removeprefix(TITLE), 'title':''}) == '样本科技'
    assert not filing_issuer(SEED | {'text': TITLE+'市场流传“样本科技公告称已收到补偿款”，公司表示尚未就此发布公告。'})


@pytest.mark.parametrize('issuer,verb,document,expected', [
    ('行云科技','发布','投资者关系活动记录表','行云科技'),
    ('样本科技','发布','《年度报告》','样本科技'),
    ('行云科技','拟发布','投资者关系活动记录表',None),
    ('行云科技','尚未发布','投资者关系活动记录表',None),
    ('另一家公司','发布','投资者关系活动记录表',None),
])
def test_named_filing_does_not_merge_document_into_issuer(issuer,verb,document,expected):
    headline = '样本科技' if issuer == '样本科技' else '行云科技'
    text = f'【{headline}：相关业务进展】金十数据12月6日讯，{issuer}{verb}{document}公告，目前国内高端算力供给持续紧张。'
    assert filing_issuer(dict(text=text)) == expected


def test_ir_record_comes_from_relation_tab_not_a_same_issuer_guarantee(tmp_path):
    statement = '今年公司累计公告披露的算力相关订单规模已超过200亿元'
    title = '【样本科技：累计公告披露的算力相关订单规模已超过200亿元】'
    ir_title = '样本科技投资者关系活动记录表'
    def serve(req):
        if req.method == 'POST':
            relation = parse_qs(req.content.decode())['tabName'] == ['relation']
            hit = HIT | {'announcementTitle':ir_title} if relation else HIT
            return httpx.Response(200, json={'announcements':[hit], 'totalAnnouncement':1, 'hasMore':False})
        with pymupdf.open() as doc:
            page = doc.new_page()
            for i,line in enumerate(['证券代码：000123 证券简称：样本科技', ir_title, '答：市场供给持续紧张。'+statement+'。']):
                page.insert_text((24,30+20*i),line,fontname='china-s',fontsize=10)
            return httpx.Response(200, content=doc.tobytes())
    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        result = inspect_filing(client, SEED | dict(title=title, text=title+'样本科技发布投资者关系活动记录表公告，市场供给持续紧张。'+statement+'。'), root=tmp_path)
    assert result['outcome'] == 'issuer_original_matched' and result['evidence']['quote'] == statement


def test_one_round_prioritizes_filing_over_previous_rules(tmp_path):
    con = sqlite3.connect(':memory:'); items=[]
    for i,(title,text) in enumerate([('新闻','央视'),('',''),(TITLE,BODY)]):
        items.append(dict(code=str(i),board='jin10-flash',url='https://flash.jin10.com/detail/'+str(i),title=title,text=text))
    with con: assert queue.enqueue(con,'a','new.parquet',items)==2
    assert con.execute('SELECT code,rule FROM flash_followups ORDER BY rowid').fetchall()==[('2','jin10-cninfo/1'),('0',queue.RULE)]


def test_extra_filing_leads_are_not_silently_lost():
    con = sqlite3.connect(':memory:')
    rows = [dict(SEED, board='jin10-flash', code=str(i)) for i in range(3)]
    with con: assert queue.enqueue(con, 'a', 'new.parquet', rows) == 2
    state,receipt = con.execute('SELECT state,receipt FROM flash_followups WHERE code=?',('2',)).fetchone()
    assert state == 'stopped' and json.loads(receipt)['reason'] == 'round task limit'

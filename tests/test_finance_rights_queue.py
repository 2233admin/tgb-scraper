import pytest

from finance_rights_queue import choose, fingerprint, dispositions


def item(key, month, labels, host='中新网'):
    return dict(key=key, title=key, url='https://example.org/'+key, date=month+'-11',
                archive_host=host, native_section='财经', topic_evidence=labels, locator='receipt:'+key)


def test_rarity_month_rotation_and_versioned_review():
    a = item('a','2018-01',{'欧股':'欧股','A股':'A股'})
    b = item('b','2018-01',{'A股':'A股'})
    c = item('c','2018-02',{'A股':'A股'})
    first = choose([b,c,a], {'2018-01','2018-02'}, set(), 2)
    assert [r['key'] for r in first['next']] == ['a','c']
    again = choose([a,b,c], {'2018-01','2018-02'}, {fingerprint(a)}, 2)
    assert [r['key'] for r in again['next']] == ['b','c']
    assert fingerprint(a) != fingerprint(dict(a,title='更正后的标题'))
    assert not choose([b], {'2018-02'}, set(), 1)['next']


def test_decisions_cannot_admit(tmp_path):
    import json
    from newsroom.decision import _json_line, _sha
    r = item('a','2018-01',{'欧股':'欧股'})
    r['version'] = fingerprint(r)
    raw = _json_line({'next':[r]})
    packet = f'market-editorial-review-{_sha(raw)}.json'
    (tmp_path/packet).write_bytes(raw)
    path = tmp_path/'market-rights-decisions-1.json'
    def record(decision):
        path.write_text(json.dumps({'packet':packet,'items':[dict(r,decision=decision,basis='checked original page')]}))
    record('not_original')
    assert dispositions(tmp_path) == {r['version']}
    record('approved')
    with pytest.raises(ValueError):
        dispositions(tmp_path)


def test_rare_labels_do_not_match_inside_names_or_trading_verbs():
    from finance_topics import classify
    for company in ('利欧股份', '渝欧股份'):
        assert '欧股' not in classify(company+'拟收购资产')
    assert '欧股' in classify('美欧股市资金回流新兴市场')
    assert '灾害事故' not in classify('看空容易做空难 原油期货玩家纠结的45天')
    assert '灾害事故' in classify('空难发生后保险公司回应')

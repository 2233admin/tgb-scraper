import hashlib
import json
from datetime import datetime, timedelta, timezone

import pytest

import nmd_runtime.acquisition_cache as cache
from newsroom.alignment import align


def test_alignment_keeps_versions_sources_and_cutoff(tmp_path):
    db = tmp_path / 'cache.sqlite3'
    row = dict(_origin_key='id:77', title='甲方拟收购乙方', text='拟作价4.68亿元取得乙方60%股权。原股东承诺未来三年累计净利润不低于2.1亿元。', published_at='2020-01-01')
    a = cache.capture(db, 'news:wire', [row, row], stage='parsed_rows')
    cutoff = cache.replay(db, a)['captured_at']
    first = align(db, ['甲方','乙方'], cutoff)
    assert len(first['versions']) == 1
    one = first['versions'][0]
    assert one['sightings'] == 2 and one['locator'] == {'batch_id':a, 'ordinal':0}
    facts = {(f['role'],f['value'],f['unit']) for f in first['quantities']}
    assert facts == {('交易对价','468000000','元'),('股权比例','60','%'),('承诺净利润','210000000','元')}
    assert all(q['quote'] in row[q['field']] for f in first['quantities'] for q in f['evidence'])
    cache.capture(db, 'news:wire', [dict(row,text='甲方尚未完成收购乙方。')], stage='parsed_rows')
    cache.capture(db, 'news:other', [dict(row,text='据传甲方拟收购乙方，仅供讨论。')], stage='parsed_rows')
    assert align(db, ['甲方','乙方'], cutoff) == first
    later = align(db, ['甲方','乙方'])
    assert len({v['version_id'] for v in later['versions']}) == 3
    assert any('尚未完成' in p['quote'] for v in later['versions'] for p in v['passages'])
    assert any('传闻' in p['qualifiers'] for v in later['versions'] for p in v['passages'])


def test_paste_is_section_scoped_and_arrival_gated(tmp_path):
    db = tmp_path/'archive'; cache.capture(db,'news:wire',[],stage='parsed_rows')
    text = '◇其他：拟作价90亿元取得丙方股权。\n◇甲方：拟作价4.68亿元取得乙方60%股权。\n原股东承诺净利润不低于2.1亿元。\n◇丙方：已完成收购丁方。'
    note = tmp_path/'note.json'; digest=hashlib.sha256(text.encode()).hexdigest()
    stamp = datetime.now(timezone.utc); envelope = dict(input_type='user_paste',original=text,sha256_utf8=digest,chat_received_at=stamp.isoformat())
    note.write_text(json.dumps(envelope),encoding='utf-8')
    args=(db,['甲方','乙方']); before=(stamp-timedelta(seconds=1)).isoformat()
    assert not align(*args,before,[note])['versions']
    out=align(*args,stamp.isoformat(),[note,note]); assert len(out['versions'])==1
    assert out['versions'][0]['source']=='user_paste' and out['versions'][0]['published_at'] is None
    assert {f['value'] for f in out['quantities']}=={'468000000','60','210000000'}
    assert not align(db,['乙方','丙方'],stamp.isoformat(),[note])['versions']
    note.write_text(json.dumps(dict(envelope,original=text+'改')),encoding='utf-8')
    with pytest.raises(ValueError, match='摘要'):align(*args,stamp.isoformat(),[note])


def test_unrelated_rates_and_nonfinancial_records(tmp_path):
    db=tmp_path/'db'
    cache.capture(db,'news:wire',[dict(title='沿海风暴预警', text='风暴抵达沿海，设备利用率60%。')],stage='parsed_rows')
    out=align(db,['风暴','沿海']); assert out['versions'][0]['title']=='沿海风暴预警'
    assert not any(f['role']=='股权比例' for f in out['quantities'])
    with pytest.raises(ValueError):align(db,[''],None)
    with pytest.raises(ValueError):align(db,['风暴'],'2026-12-07')


def test_digest_sections_repeat_and_opinion_outline(tmp_path):
    from newsroom.alignment import note_sections
    body = '◇甲方：拟取得乙方60%股权。\n原股东承诺净利润不低于2.1亿元。'
    text = body + ' 本期速览\n1. 黄金的观点\n2. 煤炭的观点\n黄金的观点\n我们偏乐观。\n煤炭的观点\n我们仍然谨慎。'
    sections = list(note_sections(text))
    assert [(kind, label) for kind,label,_ in sections] == [('题材摘录','甲方'),('作者观点','黄金的观点'),('作者观点','煤炭的观点')]
    assert sections[0][2] == body
    assert '黄金的观点' not in sections[-1][2]
    db = tmp_path/'archive'; cache.capture(db,'news:wire',[],stage='parsed_rows')
    paths=[]
    for i,raw in enumerate((body,text)):
        p=tmp_path/f'{i}.json'; paths.append(p)
        p.write_text(json.dumps(dict(input_type='user_paste',original=raw,sha256_utf8=hashlib.sha256(raw.encode()).hexdigest(),chat_received_at=f'2026-12-07T12:0{i}:00+08:00')),encoding='utf-8')
    result=align(db,['甲方','乙方'],notes=paths)
    assert len(result['versions'])==1 and len(result['versions'][0]['observations'])==2
    opinions=align(db,['黄金'],notes=paths)['versions']
    assert len(opinions)==1 and opinions[0]['material']=='作者观点'
    assert '我们偏乐观。' in [p['quote'] for p in opinions[0]['passages']]
    assert not any('谨慎' in p['quote'] for p in opinions[0]['passages'])

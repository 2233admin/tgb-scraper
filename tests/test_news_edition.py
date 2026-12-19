from datetime import date
import sqlite3

import pytest
from newsroom.organization import project
from newsroom.edition import build, markdown, publish

DAY = date(2026, 2, 9)
EARLY = '2026-02-08T23:50:00.000000+00:00'
CUT = '2026-02-09T00:00:00.000000+00:00'


def story(title, key='1', **kw):
    return dict(title=title, text=title, _origin_key='id:'+key,
                item_url='https://press.example/detail/'+key, published_at=EARLY,
                published_at_precision='second', published_timezone='UTC') | kw


def add(path, batch, rows, at=EARLY, source='news:wire'):
    with sqlite3.connect(path) as db:
        project(db, batch, source, 'parsed_rows', '', at, rows)


def test_replay_cutoff_and_unknown_precision(tmp_path):
    path = tmp_path/'cache.db'
    old = story('市应急管理局发布全市暴雨红色预警')
    add(path, 'pre', [old, story('应急部门发布山洪预警', '2', observed_at=CUT),
                      story('海洋部门发布海浪预警', '3', published_at='2026-02-09', published_at_precision='day', published_timezone='+08:00')])
    edition = build(path, DAY)
    assert [r['title'] for r in edition['selected']] == [old['title']]
    add(path, 'at', [story('市应急管理局更正：预警仅限城北')], CUT)
    add(path, 'late-copy', [old], '2026-02-09T00:01:00.000000+00:00', 'news:reprint')
    assert build(path, DAY) == edition
    assert '仅限城北' not in markdown(edition)


def test_revisions_copies_and_agenda(tmp_path):
    path = tmp_path/'cache.db'
    old = story('市气象台发布全市暴雨红色预警')
    new = story('市气象台更正：暴雨红色预警仅限北部')
    add(path, 'a', [old])
    add(path, 'b', [new, story('市博物馆将于2月9日举行开放日活动', '2')], '2026-02-08T23:55:00.000000+00:00')
    add(path, 'c', [new], '2026-02-08T23:56:00.000000+00:00', 'news:other')
    result = build(path, DAY)
    assert [(r['section'], r['title']) for r in result['selected']] == [('昨日今晨',new['title']), ('今日看点','市博物馆将于2月9日举行开放日活动')]
    assert sorted(r['decision'] for r in result['decisions']) == ['duplicate','selected','selected','superseded']
    assert result['selected'][0]['batch_id'] == 'b'
    assert result['selected'][0]['ordinal'] == 0


def test_not_agenda_today_or_missing_item_link(tmp_path):
    path = tmp_path/'cache.db'
    add(path, 'a', [story('省博物馆将于3月1日举行开放日活动'),
                    story('供水部门发布停水通知', '2', item_url=None, url='https://press.example/list'),
                    story('机构研报：市场有望迎来行情', '3')])
    result = build(path, DAY)
    assert not result['selected']
    assert len(result['decisions']) == 3
    publish(result, tmp_path)
    publish(result, tmp_path)
    with pytest.raises(FileExistsError):
        publish(result | {'rule':'different'}, tmp_path)


def test_preliminary_report_and_repetitive_agenda(tmp_path):
    path = tmp_path/'cache.db'
    add(path, 'one', [story('自动测定某县发生4.4级地震', text='最终结果以正式速报为准。'),
                      story('正式测定某县发生4.2级地震', '2'),
                      story('甲基金将于2月9日停牌一小时', '3'),
                      story('乙基金将于2月9日停牌一小时', '4')])
    result = build(path, DAY)
    assert [r['title'] for r in result['selected'] if r['section']=='昨日今晨'] == ['正式测定某县发生4.2级地震']
    assert len([r for r in result['selected'] if r['section']=='今日看点']) == 1
    assert len(result['decisions']) == 4

import pytest


def test_search_keeps_only_well_formed_search_rows():
    from social.xhs_search import topic_rows

    stamp = '2026-11-27 12:00'
    payload = {'ok': True, 'data': [
        {'rank': 1, 'url': 'https://www.xiaohongshu.com/search_result/6b07dd78000000001803bb05'
                '?xsec_token=secret', 'title': '创业笔记', 'likes': '8',
         'author': '某人', 'author_url': 'https://www.xiaohongshu.com/user/profile/x'},
        {'rank': 2, 'url': 'https://www.xiaohongshu.com/search_result/not-a-note', 'title': '跳过'},
        {'rank': 3, 'url': 'https://example.com/search_result/6b07dd78000000001803bb05',
         'title': '跳过'},
    ]}
    assert topic_rows(payload, '创业', stamp) == [
        {'keyword': '创业', 'note_id': '6b07dd78000000001803bb05', 'title': '创业笔记',
         'likes': '8', 'taken_at': stamp},
    ]


def test_search_never_stores_the_signed_link_or_the_author():
    from social.xhs_search import topic_rows

    stamp = '2026-11-27 12:00'
    payload = {'ok': True, 'data': [
        {'rank': 1, 'url': 'https://www.xiaohongshu.com/explore/6b07dd78000000001803bb05'
                '?xsec_token=secret', 'title': '创业笔记', 'likes': '8', 'author': '某人'},
    ]}
    row = topic_rows(payload, '创业', stamp)[0]
    assert 'xsec_token' not in str(row)
    assert '某人' not in str(row)
    assert row['note_id'] == '6b07dd78000000001803bb05'


def test_search_refuses_explore_feed_rows():
    from social.xhs_search import topic_rows

    # feed（探索页）的行没有 rank，不能当成关键词结果收下。
    payload = {'ok': True, 'data': [
        {'id': '6b07dd78000000001803bb05', 'type': 'normal', 'title': '探索页笔记', 'likes': '8',
         'url': 'https://www.xiaohongshu.com/explore/6b07dd78000000001803bb05?xsec_token=secret'},
    ]}
    with pytest.raises(ValueError, match='没有可保存'):
        topic_rows(payload, '创业', '2026-11-27 12:00')


def test_search_reports_an_empty_result_page():
    from social.xhs_search import topic_rows

    with pytest.raises(ValueError, match='没有可保存'):
        topic_rows({'ok': True, 'data': []}, '创业', '2026-11-27 12:00')


def test_failure_reason_names_the_opencli_error_code():
    import subprocess

    from social.xhs_search import failure_reason

    process = subprocess.CompletedProcess(
        ['opencli'], 77, b'{"ok":false,"error":{"code":"AUTH_REQUIRED",'
                       b'"message":"Xiaohongshu search results are blocked behind a login wall"}}',
        b'')
    assert failure_reason(process).startswith('AUTH_REQUIRED：')

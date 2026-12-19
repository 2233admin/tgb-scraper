import pytest


def test_feed_keeps_one_snapshot_row_per_public_note_without_urls():
    from social.xhs_index import snapshot_rows

    data = {'ok': True, 'data': [
        {'id': '6b07dd78000000001803bb05', 'title': ' 投资笔记 ', 'likes': '1.2万',
         'url': 'https://www.xiaohongshu.com/explore/6b07dd78000000001803bb05?private=discard', 'author': 'discard'},
        {'id': '6b07dd78000000001803bb05', 'title': '重复', 'likes': '1'},
        {'id': 'not-a-note', 'title': '无效'},
    ]}
    assert list(snapshot_rows(data, '2026-11-27 12:00')) == [
        {'note_id': '6b07dd78000000001803bb05', 'title': '投资笔记', 'likes': '1.2万',
         'taken_at': '2026-11-27 12:00'}]
    with pytest.raises(ValueError):
        list(snapshot_rows({'ok': False, 'data': data['data']}, '2026-11-27 12:00'))

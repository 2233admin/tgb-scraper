import pytest


def test_only_direct_unique_blog_paths_from_pinned_tree_are_routed():
    from history.blog_queue import join, BLOG
    files = [('test.md','a'*40,'candidate'), ('old.md','b'*40,'prior_review'),
             ('done.md','c'*40,'candidate'), ('outside.md','d'*40,'candidate')]
    source = [BLOG + name for name in ('test','old','done','not-in-tree')]
    urls, stats = join(source, files, {BLOG+'done'})
    assert list(urls.values()) == [BLOG+'test']
    assert stats['prior_review'] == 1 and stats['not_in_tree'] == 1 and stats['approved'] == 1
    with pytest.raises(ValueError): join(source+[BLOG+'%74est'], files, set())


def test_sitemap_directory_only_uses_its_pinned_index_and_keeps_public_identity():
    from history.blog_queue import join, BLOG
    from hashlib import sha256

    url = BLOG + 'RISC-V/'
    urls, stats = join([url, BLOG+'unlisted/'], [('RISC-V/index.md', 'a'*40, 'candidate')], set())
    assert urls == {sha256(url.encode()).hexdigest(): url+'index'}
    assert stats['not_in_tree'] == 1
    with pytest.raises(ValueError):
        join([url, url+'index'], [('RISC-V/index.md', 'a'*40, 'candidate')], set())


def test_reviewed_blog_id_is_suppressed_only_for_its_verified_packet(tmp_path):
    import json
    from history.domestic_cycle import review_queue, save

    h = dict(source_commit='pin', source_tree='tree', index='idx', by_missing_month={'2019-01':['a','b']})
    packet = save(tmp_path, 'blog-date-candidates', h)
    record = dict(format='domestic-review-dispositions/1', packet=packet, source_commit='pin', index_sha256='idx',
                  rows=[dict(month='2019-01',id='a',status='held')])
    (tmp_path/'blog-review-dispositions-1.json').write_text(json.dumps(record))
    assert review_queue(tmp_path,h,'idx',blog=True)['next_by_month']=={'2019-01':['b']}
    assert review_queue(tmp_path,h,'idx')['next_by_month']=={'2019-01':['a','b']}
    with pytest.raises(ValueError,match='tree'):
        review_queue(tmp_path, h|{'source_tree':'other'},'idx',blog=True)

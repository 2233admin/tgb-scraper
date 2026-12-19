"""Rank pinned blog file headers, never fetch candidate article pages or grant training rights."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic
from urllib.parse import unquote

import history.openeuler as oe
from history.openeuler_dates import BLOG, BLOG_RAW, _blog_source_url, date_blog_candidate
from history.candidate_queue import resolve_batch

FILES = (Path(__file__).resolve().parent / 'config/history/history_blog_files.json')
FILES_SHA = '0dfe2aa5f00f113132fae254aafc68510703545e082eddb3b38aca7945218967'


def join(locators, files, approved):
    records = {path: status for path, _, status in files}
    seen, urls, stats = set(), {}, Counter()
    for url in locators:
        if not url.startswith(BLOG):
            continue
        # Directory pages can only route to an index.md actually present in the fixed tree.
        source_locator = url + 'index' if url.endswith('/') else url
        path = unquote(_blog_source_url(source_locator)[len(BLOG_RAW):])
        if path in seen:
            raise ValueError('ambiguous blog sitemap path')
        seen.add(path)
        status = 'approved' if url in approved else records.get(path, 'not_in_tree')
        stats[status] += 1
        if status == 'candidate':
            urls[oe._sha(url)] = source_locator
    if not seen:
        raise ValueError('missing blog sitemap entries')
    return urls, dict(stats)


def scan(client, directory, missing, budget):
    raw = FILES.read_bytes()
    if sha256(raw).hexdigest() != FILES_SHA:
        raise ValueError('blog file manifest changed')
    tree = json.loads(raw)
    if tree['commit'] != oe.COMMIT:
        raise ValueError('blog file commit mismatch')
    window = int(monotonic() // 60)
    oe._check_grant(client, window)
    digest, locators = oe.sitemap(client, window)
    urls, stats = join(locators, tree['files'], {oe.HOST+s.path for s in oe.CATALOG.values()})
    result = resolve_batch(directory/'blog-headers.sqlite3',client,urls,missing,oe.COMMIT,
                           fetch=date_blog_candidate,budget=budget)
    return dict(result, index=digest, source_tree=tree['tree'], routing=stats,
                prior_scope='Prior version-specific header checks suppress requests, not grant or deny full text.')

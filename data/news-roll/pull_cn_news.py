"""Index public mainland news references. Publisher article bodies are not persisted."""

import hashlib
import json
import re
import sqlite3
import sys
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from urllib.parse import urljoin
from uuid import uuid4

import httpx
from lxml import etree, html

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from cn_news_history import completed_counts, finish_source, record_candidates, start_source
from cn_news_status import LOOKBACK_DAYS, MAX_CANDIDATES, NEWS_DB, SOURCES, record_check

CST = timezone(timedelta(hours=8))
ROOT = 'https://paper.people.com.cn/rmrb/pc/'
LISTS = {
    'xinhua': ('https://www.news.cn/politics/szlb/index.html',),
    'qiushi': ('https://www.qstheory.cn/qsyw/index.htm', 'https://www.qstheory.cn/'),
}
RIGHTS = {
    'xinhua': 'https://www.news.cn/company/copyright.htm',
    'rmrb': 'http://www.people.com.cn/GB/50142/104580/index.html',
    'qiushi': 'https://www.qstheory.cn/qssyggw/2021-02/18/c_1112042256.htm',
}
PATTERNS = {
    'xinhua': re.compile(r'https://www\.news\.cn/(?:[a-z][a-z0-9_-]*/)?(\d{8})/[a-f0-9]{32}/c\.html'),
    'rmrb': re.compile(r'https://paper\.people\.com\.cn/rmrb/pc/content/(\d{6})/(\d{2})/content_\d+\.html'),
    'qiushi': re.compile(r'https://www\.qstheory\.cn/(\d{8})/[a-f0-9]{32}/c\.html'),
}


def article_date(source, url):
    match = PATTERNS[source].fullmatch(url)
    if not match:
        raise ValueError('unexpected article URL')
    return date.fromisoformat(''.join(match.groups()))


def _check_xinhua_canonical(doc, url):
    requested_id = url.rsplit('/', 2)[-2]
    for link in doc.xpath('//head/link[@rel and @href]'):
        if 'canonical' not in link.get('rel').lower().split():
            continue
        try:
            canonical = urljoin(url, link.get('href').strip())
        except ValueError:
            continue  # A malformed URL supplies no recognized article ID.
        canonical = re.split(r'[?#]', canonical, maxsplit=1)[0]
        if PATTERNS['xinhua'].fullmatch(canonical):
            canonical_id = canonical.rsplit('/', 2)[-2]
            if canonical_id != requested_id:
                raise ValueError(f'canonical article ID mismatch: expected {requested_id}, got {canonical_id}')


def parse_article(source, url, content, today):
    doc = html.fromstring(content)
    expected = article_date(source, url)
    if source == 'rmrb':
        printed = doc.xpath('normalize-space(//p[@class="sec"]//span[@class="newstime"])')
        matched = re.fullmatch(r'(\d{4})年(\d{1,2})月(\d{1,2})日', printed)
        if not matched or date(*map(int, matched.groups())) != expected or expected > today:
            raise ValueError(f'newspaper print date mismatch: expected {expected}, got {printed[:40]!r}')
        published, precision, attribution = expected.isoformat(), 'day', '人民日报'
        body = '//div[@id="ozoom"]//p'
    else:
        printed = doc.xpath('normalize-space(//meta[@name="publishdate"]/@content)')
        try:
            meta_date = date.fromisoformat(printed)
        except ValueError:
            raise ValueError('publication date metadata mismatch')
        if expected > today or (meta_date != expected and not (source == 'qiushi' and meta_date == expected + timedelta(days=1))):
            raise ValueError('publication date metadata mismatch')
        if source == 'xinhua':
            _check_xinhua_canonical(doc, url)
            stamp = doc.xpath('normalize-space(//span[@class="time"])')
            attribution = doc.xpath('normalize-space(//div[@class="source"])')
        else:
            full = doc.xpath('normalize-space(//span[@class="pubtime"])')
            printed, _, stamp = re.sub(r'^发表于\s*', '', full).partition(' ')
            if printed != meta_date.isoformat():
                raise ValueError('visible Qiushi date disagrees with page metadata')
            attribution = doc.xpath('normalize-space(//span[@class="appellation"][1])')
            if not attribution:
                attribution = doc.xpath('normalize-space(//meta[@name="source"]/@content)')
        attribution = re.sub(r'^来源\s*[:：]\s*', '', attribution)
        if not attribution:
            raise ValueError('missing source attribution')
        if stamp:
            if not re.fullmatch(r'\d{2}:\d{2}:\d{2}', stamp):
                raise ValueError('missing publication time')
            when = datetime.fromisoformat(f'{printed}T{stamp}+08:00')
            if when > datetime.now(CST):
                raise ValueError('future publication time')
            published, precision = when.isoformat(), 'second'
        elif source == 'xinhua':
            raise ValueError('missing publication time')
        else:
            published, precision = printed, 'day'
        body = '//*[@id="detailContent"]//p'
    title = doc.xpath('normalize-space(//head/title)' if source == 'rmrb' else 'normalize-space((//h1)[1])')
    paragraphs = [' '.join(p.text_content().split()) for p in doc.xpath(body)]
    has_video = source == 'xinhua' and doc.xpath(
        'boolean(//*[@id="detailContent"]//span[contains(concat(" ", normalize-space(@class), " "),'
        ' " pageVideo ") and normalize-space(@video_src)])')
    if not title or not (has_video or any(p and p != title for p in paragraphs)):
        raise ValueError('missing article title or body paragraphs')
    if source == 'rmrb' and re.match(r'^新华社.{0,12}\d{1,2}月\d{1,2}日电', next(p for p in paragraphs if p)):
        attribution = '新华社'
    return source, url, published, precision, attribution, title, RIGHTS[source]


def _ensure_articles(db):
    db.execute('''CREATE TABLE IF NOT EXISTS articles (
        source TEXT NOT NULL, url TEXT PRIMARY KEY, published_at TEXT NOT NULL,
        precision TEXT NOT NULL, attribution TEXT NOT NULL, title TEXT NOT NULL,
        rights_url TEXT NOT NULL, verified_at TEXT NOT NULL,
        use_status TEXT NOT NULL CHECK(use_status = 'reference_only')
    )''')


def _record_discovery(path, run_id, source, urls):
    """Keep a candidate's first observation even if its detail fetch later fails."""
    seen_at = datetime.now(timezone.utc)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        record_candidates(db, run_id, source, urls, seen_at)
        _ensure_articles(db)
        db.execute('''CREATE TABLE IF NOT EXISTS article_sightings (
            source TEXT NOT NULL, url TEXT NOT NULL, first_seen_at TEXT NOT NULL,
            PRIMARY KEY (source, url))''')
        db.execute('''CREATE VIEW IF NOT EXISTS articles_with_timing AS
            SELECT a.*, s.first_seen_at FROM articles AS a
            LEFT JOIN article_sightings AS s USING (source, url)''')
        # Existing articles without a sighting predate observation tracking. Leave them unknown.
        db.executemany('''INSERT INTO article_sightings (source, url, first_seen_at)
            SELECT ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM articles WHERE url=?)
            ON CONFLICT (source, url) DO NOTHING''',
            ((source, url, seen_at.isoformat(timespec='microseconds'), url) for url in urls))


def _write_articles(db, rows):
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    _ensure_articles(db)
    return db.executemany('''INSERT INTO articles VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'reference_only')
        ON CONFLICT(url) DO UPDATE SET source = excluded.source, published_at = excluded.published_at,
            precision = excluded.precision, attribution = excluded.attribution, title = excluded.title,
            rights_url = excluded.rights_url, verified_at = excluded.verified_at
        WHERE (articles.source, articles.published_at, articles.precision, articles.attribution,
               articles.title, articles.rights_url) IS NOT
              (excluded.source, excluded.published_at, excluded.precision, excluded.attribution,
               excluded.title, excluded.rights_url)
    ''', ((*row, now) for row in rows)).rowcount


def _ensure_health(db):
    db.execute('''CREATE TABLE IF NOT EXISTS source_health (
        source TEXT PRIMARY KEY, state TEXT NOT NULL,
        consecutive_failures INTEGER NOT NULL DEFAULT 0,
        skip_remaining INTEGER NOT NULL DEFAULT 0,
        last_checked_at TEXT NOT NULL, last_error TEXT NOT NULL DEFAULT '')''')


def _update_health(db, source, counts):
    # Auto-maintenance: per-source state ok/degraded/down. Whole-source failure
    # (verified == 0) builds a streak; at 3 the source is down and skipped for
    # the next 3 runs, then probed again. Any verified article resets the streak.
    _ensure_health(db)
    row = db.execute('SELECT consecutive_failures FROM source_health WHERE source = ?', (source,)).fetchone()
    streak = (row[0] if row else 0)
    if counts['verified'] == 0:
        streak += 1
        state = 'down' if streak >= 3 else 'degraded'
        skip = 3 if state == 'down' else 0
    elif counts['errors']:
        streak = 0
        state, skip = 'degraded', 0
    else:
        streak = 0
        state, skip = 'ok', 0
    last_error = (counts['errors'][0][:200] if counts['errors'] else '')
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    db.execute('''INSERT INTO source_health VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(source) DO UPDATE SET state = excluded.state,
            consecutive_failures = excluded.consecutive_failures,
            skip_remaining = excluded.skip_remaining,
            last_checked_at = excluded.last_checked_at,
            last_error = excluded.last_error''',
        (source, state, streak, skip, now, last_error))
    return {'state': state, 'consecutive_failures': streak, 'skip_remaining': skip}


def _due(path, source):
    # Returns the health row; decrements skip_remaining while down so a later run probes again.
    with closing(sqlite3.connect(path)) as db, db:
        _ensure_health(db)
        row = db.execute('SELECT state, consecutive_failures, skip_remaining FROM source_health WHERE source = ?', (source,)).fetchone()
        if row is None:
            return None
        state, streak, skip = row
        if state == 'down' and skip > 0:
            current = skip
            db.execute('UPDATE source_health SET skip_remaining = ? WHERE source = ?', (skip - 1, source))
            return {'state': state, 'consecutive_failures': streak, 'skip_remaining': current}
        return {'state': state, 'consecutive_failures': streak, 'skip_remaining': skip}


def _save_check(path, run_id, source, outcomes, rows, errors):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        prior = completed_counts(db, run_id, source)
        if prior is not None:
            return prior
        verified = len(rows)
        db.execute('SAVEPOINT articles_batch')
        try:
            writes = _write_articles(db, rows)
        except sqlite3.DatabaseError as exc:
            if not db.in_transaction:
                raise
            db.execute('ROLLBACK TO articles_batch')
            reason = f'article write failed: {exc}'
            errors.append(reason)
            outcomes.update((row[1], ('write_failed', reason)) for row in rows)
            rows = []
            writes = 0
        db.execute('RELEASE articles_batch')
        counts = dict(discovered=len(outcomes), verified=verified, writes=writes, errors=errors)
        checked_at = datetime.now(timezone.utc)
        record_check(db, source, checked_at=checked_at, **counts)
        finish_source(db, run_id, source, checked_at, counts, outcomes, rows)
        counts['health'] = _update_health(db, source, counts)
    return counts


def get(http, url):
    page = http.get(url)
    page.raise_for_status()
    return html.fromstring(page.text)


def rmrb_edition(http, today):
    """The People's Daily posts each day's edition after midnight.

    Early in the morning today's edition is not up yet, so fall back to the
    most recent published one.
    """
    for back in range(LOOKBACK_DAYS + 1):
        day = today - timedelta(days=back)
        front = ROOT + day.strftime('layout/%Y%m/%d/node_01.html')
        try:
            return front, get(http, front)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (404, 410):
                raise
    raise ValueError('no published People Daily edition found')


def discover(http, source, today):
    if source == 'rmrb':
        front, cover = rmrb_edition(http, today)
        editions = [(front, cover)]
        for link in cover.xpath('//a[@id="pageLink"]'):
            href = link.get('href', '')
            if (re.fullmatch(r'node_\d{2}\.html', href) and href != 'node_01.html'
                    and link.text_content().strip().endswith(('：经济', '：综合', '：记者调查'))):
                page = urljoin(front, href)
                editions.append((page, get(http, page)))
    else:
        editions = [(url, get(http, url)) for url in LISTS[source]]
    urls = {}
    for base, doc in editions:
        for link in doc.xpath('//a[@href]'):
            if source == 'rmrb' and re.match(r'^本版责编\s*[:：]', link.text_content().strip()):
                continue
            url = urljoin(base, link.get('href'))
            if not PATTERNS[source].fullmatch(url):
                continue
            try:
                published = article_date(source, url)
            except ValueError:
                continue
            if today - timedelta(days=LOOKBACK_DAYS) <= published <= today:
                urls[url] = published
    return sorted(urls, key=urls.__getitem__, reverse=True)[:MAX_CANDIDATES]


def _refresh_source(http, source, today, run_id, rule_version):
    start_source(NEWS_DB, run_id, source, datetime.now(timezone.utc), rule_version)
    started = monotonic()
    try:
        urls = list(discover(http, source, today))
    except (httpx.HTTPError, ValueError, etree.ParserError) as exc:
        return _save_check(NEWS_DB, run_id, source, {}, [], [str(exc) or type(exc).__name__])
    _record_discovery(NEWS_DB, run_id, source, urls)
    outcomes, rows = {}, []
    errors = [] if urls else ['no candidate URLs found']
    for i, url in enumerate(urls):
        if monotonic() - started >= 50:
            reason = 'source time budget exceeded'
            errors.append(reason)
            outcomes.update((skipped, ('unattempted', reason)) for skipped in urls[i:])
            break
        try:
            page = http.get(url)
            page.raise_for_status()
            rows.append(parse_article(source, url, page.text, today))
        except (httpx.HTTPError, ValueError, etree.ParserError) as exc:
            reason = str(exc) or type(exc).__name__
            errors.append(f'{url}: {reason}')
            outcomes[url] = ('failed', reason)
        else:
            outcomes[url] = ('verified', None)
    return _save_check(NEWS_DB, run_id, source, outcomes, rows, errors)


def main():
    today = datetime.now(CST).date()
    run_id = uuid4().hex
    rule_version = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    summary = {}
    with httpx.Client(timeout=6, follow_redirects=False) as http:
        for source in SOURCES:
            health = _due(NEWS_DB, source)
            if health and health['state'] == 'down' and health['skip_remaining'] > 0:
                summary[source] = {'discovered': 0, 'verified': 0, 'writes': 0, 'errors': [],
                                   'health': {**health, 'skipped': True}}
            else:
                summary[source] = _refresh_source(http, source, today, run_id, rule_version)
    print(json.dumps({'db': str(NEWS_DB), 'run_id': run_id, 'sources': summary}, ensure_ascii=True))
    # Per-article errors (404/date mismatch) are recorded but do not fail the round;
    # only a non-skipped source with zero verified articles returns 1. A down source
    # inside its skip window is known-broken and quiet until probed.
    return int(any(entry['verified'] == 0 and not entry.get('health', {}).get('skipped')
                   for entry in summary.values()))


if __name__ == '__main__':
    raise SystemExit(main())

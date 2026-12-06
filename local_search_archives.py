"""Read local search evidence without acquiring, merging, or updating observations."""
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import acquisition_cache


TDX = 'tdx:jhzx'
WSC = 'news:cn-wallstreetcn-live'
CONFIG = Path(__file__).with_name('crawlers.json')


def _reader(path):
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=30)
    db.row_factory = sqlite3.Row
    return closing(db)


def _string(value):
    return str(value) if type(value) in (str, int) else ''


def _row(raw, *, code=None, text=None, title=None, complete=False):
    title = _string(raw.get('title') if title is None else title)
    text = _string(text)
    material = 'title'
    if text.strip() and complete:
        material = 'full_text'
    elif text.strip() and text.strip() != title.strip():
        material = 'excerpt'
    return dict(title=title, text=text, url=_string(raw.get('url')), code=_string(code),
                attribution=raw.get('attribution'), material=material,
                published_at=raw.get('published_at'),
                published_at_precision=raw.get('published_at_precision'),
                first_seen_at=raw.get('first_seen_at'), observed_at=raw.get('observed_at'),
                edition_date=raw.get('edition_date'), raw=raw)


def _parsed(raw):
    # news.row's code is a local digest, not an upstream identifier.
    origin = _string(raw.get('_origin_key'))
    native = origin[3:] if origin.startswith('id:') else raw.get('upstream_id')
    complete = raw.get('body_complete') is True or bool(raw.get('_body_at'))
    row = _row(raw, code=native, text=raw.get('text'), complete=complete)
    row['attribution'] = row['attribution'] or raw.get('author')
    row['observed_at'] = row['observed_at'] or raw.get('_observed_at')
    for field in ('published_at_raw', 'published_timezone', 'source_created_at',
                  'timestamp_confidence', 'timestamp_provenance', 'first_fetched_at', 'last_fetched_at'):
        if field in raw:
            row[field] = raw[field]
    return row


def _field(record, path):
    for part in path.split('.'):
        if not isinstance(record, dict):
            return None
        record = record.get(part)
    return record


def _opencli(raw, fields):
    def field(key, default):
        return _field(raw, fields.get(key, default))

    row = _row(raw, code=field('uid', 'id'), text=field('text', 'text'),
               title=field('title', 'title'))
    row['url'] = _string(field('url', 'url'))
    row['attribution'] = row['attribution'] or field('author', 'author')
    if 'date' in fields:
        # Configured dates also include ranking/trade/report dates, not just publication.
        row['source_date_field'] = fields['date']
        row['source_date_raw'] = field('date', 'date')
    return row


def _cache(path):
    sql = '''SELECT id FROM batches WHERE
        (source != 'tdx:jhzx' AND stage IN ('parsed_rows', 'opencli_records')) OR
        (source = 'tdx:jhzx' AND stage = 'jhzx_list') ORDER BY rowid'''
    with _reader(path) as db:
        batch_ids = [r[0] for r in db.execute(sql)]
    jobs = None
    for batch in batch_ids:
        receipt = acquisition_cache.replay(path, batch)
        stage, source, scope = receipt['stage'], receipt['source'], receipt['scope']
        for ordinal, raw in enumerate(receipt['rows'] or ()):
            locator = f'{path.name}#batch={batch}&ordinal={ordinal}'
            if not isinstance(raw, dict):
                raise ValueError(f'{locator}: expected a record')
            if stage == 'jhzx_list':
                row = _row(raw, code=raw.get('rec_id'))
                day, sep, channel = scope.partition(':')
                if sep:
                    row.update(edition_date=day, edition_key=channel)
            elif stage == 'opencli_records':
                if jobs is None:
                    jobs = {'hot:' + j['id']: j.get('fields', {}) for j in
                            json.loads(CONFIG.read_text(encoding='utf-8'))['jobs']}
                row = _opencli(raw, jobs.get(source, {}))
            else:
                row = _parsed(raw)
            row.update(batch_id=batch, ordinal=ordinal, stage=stage, scope=scope,
                       captured_at=receipt['captured_at'], sha256=receipt['sha256'])
            row['observed_at'] = row['observed_at'] or receipt['captured_at']
            yield source, locator, row


def _national(path):
    with _reader(path) as db:
        # Older databases have verified articles but no discovery journal.
        sightings = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='article_sightings'").fetchone()
        first, join = 'NULL', ''
        if sightings:
            first, join = 's.first_seen_at', 'LEFT JOIN article_sightings s USING (source, url)'
        sql = f'''SELECT a.source, a.url, a.published_at, a.precision, a.attribution, a.title,
            a.rights_url, a.verified_at, a.use_status, {first} AS first_seen_at
            FROM articles a {join} WHERE a.use_status='reference_only' ORDER BY a.url'''
        for record in db.execute(sql):
            raw = dict(record)
            row = _row(raw)
            row.update(material='reference', observed_at=raw['verified_at'],
                       published_at_precision=raw['precision'], rights_url=raw['rights_url'],
                       verified_at=raw['verified_at'], use_status=raw['use_status'])
            yield 'ref:' + raw['source'], f"news-roll/{path.name}#articles:{raw['url']}", row


def _hk(path):
    with _reader(path) as db:
        records = db.execute('''SELECT article_id, published_at, url, title, text, observed_at,
            revision_hash, attribution, rights_url FROM articles ORDER BY article_id, revision_hash''')
        for record in records:
            raw = dict(record)
            # pull_hk_isd.parse_release requires the publisher's end marker and footer.
            row = _row(raw, code=raw['article_id'], text=raw['text'], complete=True)
            row.update(rights_url=raw['rights_url'], revision_hash=raw['revision_hash'],
                       use_status='reference_only')
            locator = f"news-roll/{path.name}#articles:{raw['article_id']}:{raw['revision_hash']}"
            yield 'ref:hk-isd', locator, row


def _jsonl(data, path, source):
    relative = path.relative_to(data).as_posix()
    with path.open(encoding='utf-8-sig') as file:
        for number, line in enumerate(file, 1):
            if not line.strip():
                continue
            locator = f'{relative}:{number}'
            try:
                raw = json.loads(line)
            except ValueError as exc:
                raise ValueError(f'{locator}: invalid JSON') from exc
            if not isinstance(raw, dict):
                raise ValueError(f'{locator}: expected a record')
            if source == TDX:
                row = _row(raw, code=raw.get('upstream_id'))
                row.update(edition_key=raw.get('edition_key'), batch_id=raw.get('batch_id'),
                           verified_at_utc=raw.get('verified_at_utc'))
                row['observed_at'] = raw.get('verified_at_utc') or row['observed_at']
            else:
                row = _row(raw, code=raw.get('upstream_id'), text=raw.get('excerpt'))
                row['observed_at'] = raw.get('observed_at_utc') or row['observed_at']
                if type(raw.get('display_time')) is int and row['published_at']:
                    # The recovery writer formatted epoch seconds with a padded .000Z.
                    row['published_at_precision'] = row['published_at_precision'] or 'second'
                    row['published_at_raw'] = raw['display_time']
            yield source, locator, row


def iter_archives(data: Path) -> Iterator[tuple[str, str, dict]]:
    """Yield each retained occurrence. Cache ordinals are zero-based; JSONL lines are one-based.

    Missing stores yield nothing; malformed stores and failed replay checks propagate.
    The raw entry and locator distinguish source evidence from projected fields.
    """
    cache = data / 'acquisition-cache.sqlite3'
    if cache.is_file():
        yield from _cache(cache)
    for name, reader in [('cn-news-reference.sqlite', _national), ('hk-isd-reference.sqlite', _hk)]:
        path = data / 'news-roll' / name
        if path.is_file():
            yield from reader(path)
    for pattern, source in [('news-roll/tdx-jhzx/*/index.jsonl', TDX),
                            ('recovered-*/tdx-jhzx.jsonl', TDX),
                            ('recovered-*/cn-wallstreetcn-live.jsonl', WSC)]:
        for path in sorted(data.glob(pattern)):
            yield from _jsonl(data, path, source)

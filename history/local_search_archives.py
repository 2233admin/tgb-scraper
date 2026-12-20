"""Read local search evidence without acquiring, merging, or updating observations."""
import hashlib
import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import nmd_runtime.acquisition_cache as acquisition_cache
from newsroom.material import text_form
from history.wikinews_archive import iter_wikinews


TDX = 'tdx:jhzx'
WSC = 'news:cn-wallstreetcn-live'
CONFIG = Path(__file__).parent.parent / 'crawlers.json'
LEXICAL_TOKEN = re.compile(r'[\u3400-\u9fffA-Za-z0-9]')


def _visible_text(value):
    from html import unescape

    if not isinstance(value, str):
        return ''
    text = re.sub(r'<script\b[^>]*>.*?</script\s*>', '', value, flags=re.I | re.S)
    text = re.sub(r'<style\b[^>]*>.*?</style\s*>', '', text, flags=re.I | re.S)
    text = re.sub(r'<[^>]+>', '', text)
    return re.sub(r'\s+', ' ', unescape(text)).strip().casefold()


def _marker_hit(visible):
    from jin10.mcp_poll import ACCESS_MARKERS
    from news import INCOMPLETE_ARTICLE

    for marker in ACCESS_MARKERS:
        folded = marker.casefold()
        if folded in visible:
            return True
        if INCOMPLETE_ARTICLE.search(visible):
            for cut in range(6, len(folded)):
                if folded[:cut] in visible:
                    return True
    return bool(INCOMPLETE_ARTICLE.search(visible))



def jin10_news_body_class(detail_data):
    """Classify a stored get_news detail without retaining its body.

    Returns 'no_body' for missing/blank/no-lexical content or content
    identical to the stored title/introduction, 'markers_only' for
    access-gated or truncated bodies, else 'substantive'. Pure function
    of the stored detail mapping; never touches the network.
    """
    if not isinstance(detail_data, dict):
        return 'no_body'
    visible = _visible_text(detail_data.get('content'))
    if not visible or not LEXICAL_TOKEN.search(visible):
        return 'no_body'
    if _marker_hit(visible):
        return 'markers_only'
    copies = {_visible_text(detail_data.get('title')), _visible_text(detail_data.get('introduction'))}
    copies.discard('')
    if visible in copies:
        return 'no_body'
    joined = {_visible_text(a + ' ' + b) for a in copies for b in copies if a != b}
    if visible in joined:
        return 'no_body'
    return 'substantive'




def _reader(path):
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=30)
    db.row_factory = sqlite3.Row
    return closing(db)


def _string(value):
    return str(value) if type(value) in (str, int) else ''


def _row(raw, *, code=None, text=None, title=None, complete=False):
    title = _string(raw.get('title') if title is None else title)
    text = _string(text)
    material = text_form(title, text, complete=complete)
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
    row['item_key'] = ('id:'+_string(native) if native else origin if origin.startswith('url:') else None)
    if complete:
        row['evidence_basis'] = 'parsed_row_contract'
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
        (source IN ('news:jin10-flash','news:cn-gelonghui-live') AND stage='history_rows') OR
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
            row['item_key'] = 'url:'+raw['url']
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
            stored = [raw[k] for k in ('published_at', 'url', 'title', 'text')]
            digest = hashlib.sha256(json.dumps(stored, ensure_ascii=False).encode()).hexdigest()
            binding = re.fullmatch(r'https://www\.info\.gov\.hk/gia/general/\d{6}/\d{2}/(P\d{13})\.htm', raw['url'])
            bound = (digest == raw['revision_hash'] and binding and binding[1] == raw['article_id']
                     and raw['attribution'] == '香港特別行政區政府新聞處'
                     and raw['rights_url'] == 'https://www.isd.gov.hk/chi/notices.htm')
            row.update(rights_url=raw['rights_url'], revision_hash=raw['revision_hash'],
                       revision=raw['revision_hash'], item_key='id:'+raw['article_id'],
                       evidence_basis='release_revision' if bound else None, use_status='reference_only')
            locator = f"news-roll/{path.name}#articles:{raw['article_id']}:{raw['revision_hash']}"
            yield 'ref:hk-isd', locator, row

def _jin10_details(path):
    """Yield reference metadata for stored get_news receipts, never body text.

    Selects only tool='get_news'; honors the stored args id, native URL and
    SHA256; each receipt row is one per-version observation. Detail bodies
    stay replayable via the gateway and are not retained here.
    """
    relative = 'ops/jin10-mcp/state.sqlite3'
    with _reader(path) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='receipts'"
        ).fetchone():
            return
        rows = db.execute(
            "SELECT id,args,observed_at,payload,sha256 FROM receipts"
            " WHERE tool='get_news' ORDER BY id"
        ).fetchall()
    import jin10.mcp as gateway

    for rid, args_text, observed_at, payload_text, sha256 in rows:
        locator = f'{relative}#receipts:{rid}'
        try:
            args = json.loads(args_text)
        except ValueError as exc:
            raise ValueError(f'{locator}: invalid args') from exc
        if not isinstance(args, dict) or set(args) != {'id'}:
            raise ValueError(f'{locator}: get_news receipt without exact id arg')
        want = args['id']
        if not isinstance(want, str) or not want.isascii() or not want.isdigit():
            raise ValueError(f'{locator}: get_news receipt without numeric id arg')
        if gateway._digest(payload_text) != sha256:
            raise ValueError(f'{locator}: cached receipt digest mismatch')
        try:
            body = json.loads(payload_text)
        except ValueError as exc:
            raise ValueError(f'{locator}: invalid payload') from exc
        gateway._output('get_news', args, body)
        data = body['data']
        url = data['url'] if isinstance(data.get('url'), str) else ''
        if url != f'https://xnews.jin10.com/details/{want}':
            raise ValueError(f'{locator}: news detail URL mismatch')
        title = data['title'] if isinstance(data.get('title'), str) else ''
        published_at = data['time'] if isinstance(data.get('time'), str) else None
        row = _row({'title': title, 'url': url}, code=want, text='')
        row.update(material='reference', item_key='id:' + want,
                   jin10_news_id=want, jin10_body_class=jin10_news_body_class(data),
                   published_at=published_at, published_at_precision=None,
                   timestamp_provenance='jin10-get_news',
                   observed_at=observed_at, receipt_id=rid, sha256=sha256,
                   raw={'args': {'id': want},
                        'data': {'id': data.get('id'), 'title': title,
                                 'time': published_at, 'url': url},
                        'sha256': sha256})
        yield 'news:jin10-news', locator, row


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


def _history_row(raw):
    kind = raw['material']
    complete = kind == 'full_text' and raw.get('body_complete') is True
    text = raw.get('text') if isinstance(raw.get('text'), str) and kind != 'title' else ''
    row = _row(raw, code=raw['key'], text=text, complete=complete)
    if kind == 'reference' or (kind != 'title' and not text.strip()):
        row['material'] = 'reference'
    row.update(item_key=raw.get('item_key') or raw['key'],
               attribution=raw.get('attribution') or raw.get('publisher'),
               evidence_basis=raw.get('evidence_basis'), revision=raw.get('revision'),
               use_status=raw.get('use_status'), rights_url=raw.get('rights_url'))
    if kind == 'platform_schedule_reference':
        # bangumi-data's license describes the listing, not the linked show.
        row.update(use_status=row['use_status'] or raw.get('license'),
                   rights_url=row['rights_url'] or raw.get('license_url'))
    if not row['published_at']:
        row.update(edition_date=raw['date'], published_at_precision=None)
    for field in ('published_at_raw', 'published_timezone', 'timestamp_provenance'):
        if field in raw:
            row[field] = raw[field]
    return row


def _history(path, relative):
    from nmd_runtime.news_archive import history_rows

    for source, loc, raw, receipt, ordinal in history_rows(path, relative):
        row = _history_row(raw)
        row.update(batch_id=receipt['id'], ordinal=ordinal, stage=receipt['stage'], scope=receipt['scope'],
                   captured_at=receipt['captured_at'], sha256=receipt['sha256'],
                   observed_at=row['observed_at'] or receipt['captured_at'])
        yield source, loc, row


def _qiuwen_editions(path, relative):
    from history.qiuwen import reviewed_edition_row

    source, stage = 'periodical:qiuwen', 'reviewed_issue_month_v1'
    with _reader(path) as db:
        batches = db.execute('SELECT id,scope FROM batches WHERE source=? AND stage=? AND outcome=? ORDER BY rowid',
                             (source, stage, 'captured')).fetchall()
    for batch, month in batches:
        receipt = acquisition_cache.replay(path,batch)
        for ordinal, raw in enumerate(receipt['rows']):
            if raw.get('edition_month') != month or not reviewed_edition_row(raw):
                raise ValueError('unreviewed periodical edition in search')
            row = _row(raw,code=raw['key'],text=raw['text'],complete=True)
            row.update(item_key=raw['key'],edition_month=month,revision=raw['revision'],
                       use_status=raw['license'],rights_url=raw['license_url'],evidence_basis=raw['evidence_basis'],
                       observed_at=receipt['captured_at'])
            yield source, f'{relative}#batch={batch}&ordinal={ordinal}', row


def iter_archives(data: Path) -> Iterator[tuple[str, str, dict]]:
    """Yield each retained occurrence. Cache ordinals are zero-based; JSONL lines are one-based.

    Missing stores yield nothing; malformed stores and failed replay checks propagate.
    The raw entry and locator distinguish source evidence from projected fields.
    History jobs expose only checkpointed source-days, never uncommitted receipts.
    """
    cache = data / 'acquisition-cache.sqlite3'
    if cache.is_file():
        yield from _cache(cache)
    for name in ('mainland-history', 'history-supplement', 'history-charts', 'history-newswire','history-domestic','history-qiuwen',
                 'history-markets-2018','history-cnstockwire-2018','history-fomc-2018','history-etf-orders-2018',
                 'body-cache-2018-safe-qa','body-cache-2018-voa-markets'):
        relative = f'ops/{name}/job.sqlite3'
        if (data / relative).is_file():
            yield from _history(data / relative, relative)
            if name == 'history-qiuwen':
                yield from _qiuwen_editions(data / relative, relative)
    mcp = data / 'ops/jin10-mcp/state.sqlite3'
    if mcp.is_file():
        yield from _jin10_details(mcp)
    for name, reader in [('cn-news-reference.sqlite', _national), ('hk-isd-reference.sqlite', _hk)]:
        path = data / 'news-roll' / name
        if path.is_file():
            yield from reader(path)
    for pattern, source in [('news-roll/tdx-jhzx/*/index.jsonl', TDX),
                            ('recovered-*/tdx-jhzx.jsonl', TDX),
                            ('recovered-*/cn-wallstreetcn-live.jsonl', WSC)]:
        for path in sorted(data.glob(pattern)):
            yield from _jsonl(data, path, source)
    for source, locator, row in iter_wikinews(data):
        yield source, locator, row | {'item_key': 'id:'+str(row['code'])}

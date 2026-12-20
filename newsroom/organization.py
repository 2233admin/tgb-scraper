"""按采集批次整理新闻，不需要指定专题，不访问网络。

python news_organization.py --pending       补齐现有缓存，每批单独提交
python news_organization.py --batch BATCH   校验原始批次并补录（可重复）
python news_organization.py --show BATCH    只读查看；ordinal 是原始行号，从 0 开始

project() receives the sanitized rows after raw acquisition commits. Its caller
owns the connection and transaction. Offline replay never opens a source URL.
"""
import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

import nmd_runtime.acquisition_cache as acquisition_cache
from newsroom.temporal import publication
from newsroom.material import text_form


# Freeze the raw wire layouts; a later change to live crawler config must not
# reinterpret yesterday's immutable object. Other hot jobs are not newswires.
# (title, text, native ID, publication field, declared UTC offset)
WIRES = {
    'hot:eastmoney-kuaixun': ('title', 'summary', 'code', 'time', '+08:00'),
    'hot:sinafinance-news': ('content', 'content', 'id', 'time', '+08:00'),
    'hot:sinafinance-rolling': ('title', 'title', None, 'date', None),
}
HISTORY_FEEDS = ('news:tiingo-replay', 'news:tushare-news', 'news:tushare-major_news', 'news:tushare-official-cctv_news')


def _supported(source, stage):
    return ((source.startswith('news:') and stage == 'parsed_rows') or
            (source in ('news:jin10-flash', 'news:cn-gelonghui-live', *HISTORY_FEEDS) and stage == 'history_rows') or
            (source in WIRES and stage == 'opencli_records') or
            (source == 'tdx:jhzx' and stage == 'jhzx_list'))


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _string(value):
    return (value.strip() or None) if isinstance(value, str) else None


def _native(value):
    return str(value) if type(value) is int else _string(value)


def _http(value):
    if not value or re.search(r'[\s\x00-\x1f\\{}]', value):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme in ('http', 'https') and parts.hostname and not parts.username and not parts.password:
            return parts
    except ValueError:
        pass
    return None


_ITEM_PATH = re.compile(r'/(?:articles?|items?|detail|story|status)/[^/]+/?$|/[^/]*\d[^/]*\.(?:s?html?|pdf)$', re.I)
_SHARED_PATH = re.compile(r'/(?:index|home|feed|rss|list|search|category|channel)(?:[./_-]|$)', re.I)


def _identity(row, source, batch_id, ordinal):
    origin = _string(row.get('_origin_key')) or ''
    listed = _string(row.get('url'))
    if source in WIRES:
        native = _native(row.get(WIRES[source][2]))
    elif source == 'tdx:jhzx':
        native = _native(row.get('rec_id'))
    else:
        native = (origin[3:].strip() if origin.startswith('id:') else None) or _native(row.get('upstream_id'))
        native = native or _native(row.get('native_id')) or _native(row.get('id'))
    # news.row.url may be a list endpoint even when there is a native ID.
    # Without an adapter-qualified URL, accept only identifiable item paths.
    explicit = _string(row.get('item_url')) or (origin[4:] if origin.startswith('url:') else None)
    candidate = explicit or listed
    parts = _http(candidate)
    item_url = None
    if parts and (parts.path.strip('/') or parts.query) and '[redacted]' not in candidate:
        wire_url = source in ('hot:sinafinance-news', 'hot:sinafinance-rolling')
        inferred = not _SHARED_PATH.search(parts.path) and (wire_url or _ITEM_PATH.search(parts.path))
        if explicit or (parts.path.strip('/') and inferred):
            item_url = candidate
    parts = _http(listed) or parts
    key = f'id:{native}' if native else f'url:{item_url}' if item_url else f'batch:{batch_id}:{ordinal}'
    if source in HISTORY_FEEDS and not native and not item_url and row.get('observation_key'):
        key = 'observation:' + row['observation_key']
    return key, dict(native_id=native, url=item_url, listed_url=listed, site=parts.hostname if parts else None)


def _publication(row, source):
    if source in WIRES:
        field, zone = WIRES[source][3:]
        raw = row.get(field)
        evidence = publication(raw, field=field, kind='opencli', offset=zone)
    else:
        evidence = row if source.startswith('news:') else {}
        raw = evidence.get('published_at_raw')
        # news_temporal serializes the original scalar as JSON text.
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                pass
    precision = _string(evidence.get('published_at_precision'))
    return dict(published_at=_string(evidence.get('published_at')), published_at_raw=raw,
                published_at_precision=None if precision == 'unknown' else precision,
                published_timezone=_string(evidence.get('published_timezone')),
                timestamp_provenance=_string(evidence.get('timestamp_provenance')),
                source_created_at=_string(evidence.get('source_created_at')))


_DOCUMENT = re.compile(r'《([^《》\n]{1,100})》')
_SENTENCE = re.compile(r'[^。！？!?；;\n]+[。！？!?；;]*')
_ACTION = re.compile(r'发布|公布|披露|宣布|签署|批准|通过|启动|暂停|恢复|实施|撤回|终止|召回|开通|关闭|增持|减持|回购|'
                     r'\b(?:announced|released|published|signed|approved|launched|suspended|resumed|recalled|withdrew)\b', re.I)
_LABEL = re.compile(r'(?:^|[\n（(；;])\s*(来源|作者|供稿|发行人|发布机构)\s*[：:]\s*([^，,；;。\n()（）]{1,60})(?=[，,；;。\n()）]|$)')
_DATELINE = re.compile(r'^(?:【[^】]{1,240}】\s*)?(?P<credit>金十数据|财联社|新华社|中新社|中新网)\s*'
                       r'(?:[\u3400-\u9fff]{0,8})?\d{1,2}月\d{1,2}日(?:讯|电)')


def _citation(field, value, quote):
    return dict(field=field, value=value, quote=quote)


def _evidence(row, source, fields):
    def stated(*names):
        for name in names:
            if value := _string(row.get(name)):
                return _citation(name, value, value)
        return None

    credit = stated('credit', 'attribution', 'byline', 'author', 'publisher')
    issuer = stated('issuer', 'issuing_organization')
    descriptors, actions = [], []
    for name in ('topic', 'keywords', 'tags'):
        values = row.get(name)
        for value in values if isinstance(values, list) else [values]:
            if term := _string(value):
                descriptors.append(_citation(name, term, term))
    # Quotes always refer to a named field in the original row, not a generated
    # summary. An action mention includes its negatives, conditions and speaker.
    passages = []
    for field in dict.fromkeys(fields):
        passage = _string(row.get(field))
        if not passage or passage in passages:
            continue
        passages.append(passage)
        for m in _DOCUMENT.finditer(passage):
            descriptors.append(_citation(field, m[1], m[0]))
        for sentence in _SENTENCE.finditer(passage):
            quote = sentence[0].strip()
            if _ACTION.search(quote):
                actions.append(_citation(field, quote, quote))
        for m in _LABEL.finditer(passage):
            item = _citation(field, m[2].strip(), m[0].strip())
            if m[1] in ('发行人', '发布机构'):
                issuer = issuer or item
            else:
                credit = credit or item
        if not credit and (m := _DATELINE.match(passage)):
            credit = _citation(field, m['credit'], m[0])
    if not issuer and source == 'news:jin10-flash' and passages:
        from flash.filing import filing_issuer
        if name := filing_issuer({'title': _string(row.get('title')), 'text': _string(row.get('text'))}):
            field = 'text' if _string(row.get('text')) else 'title'
            quote = _string(row[field])
            # The existing rule can resolve 公司 from a separate headline. Don't
            # cite the body alone as proof of a name absent from it.
            if name in quote:
                issuer = _citation(field, name, quote)
    if not descriptors and passages:
        field = next(f for f in fields if _string(row.get(f)))
        quote = passages[0][:160]
        descriptors.append(_citation(field, quote, quote))
    return dict(credit=credit['value'] if credit else None, credit_evidence=credit,
                issuer=issuer['value'] if issuer else None, issuer_evidence=issuer,
                descriptors=descriptors or None, actions=actions or None)


def _record(source, batch_id, ordinal, row):
    if not isinstance(row, dict):
        raise ValueError(f'{batch_id} ordinal={ordinal}: expected an object')
    fields = WIRES[source][:2] if source in WIRES else ('title', 'text')
    title, text = (' '.join((_string(row.get(f)) or '').split()) or None for f in fields)
    if source == 'tdx:jhzx':
        text = None  # JHZx list rows are an index, not a fetched body.
        fields = ('title',)
    complete = source.startswith('news:') and (row.get('body_complete') is True or _string(row.get('_body_at')))
    material = text_form(title, text, complete=complete)
    key, metadata = _identity(row, source, batch_id, ordinal)
    content = (source, key, title, text, material)
    version_id = hashlib.sha256(_json(content).encode()).hexdigest()
    metadata.update(_publication(row, source), **_evidence(row, source, fields))
    observed = _string(row.get('_observed_at')) or _string(row.get('observed_at'))
    return (version_id, *content), (batch_id, ordinal, version_id, observed, _json(metadata))


def _schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS news_organized_batches(
        batch_id TEXT PRIMARY KEY NOT NULL, source TEXT NOT NULL, stage TEXT NOT NULL,
        scope TEXT NOT NULL, captured_at TEXT NOT NULL, row_count INTEGER NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS news_article_versions(
        version_id TEXT PRIMARY KEY NOT NULL, source TEXT NOT NULL, article_key TEXT NOT NULL,
        title TEXT, text TEXT, material TEXT)''')
    db.execute('CREATE INDEX IF NOT EXISTS news_article_history ON news_article_versions(source, article_key)')
    db.execute('''CREATE TABLE IF NOT EXISTS news_occurrences(
        batch_id TEXT NOT NULL REFERENCES news_organized_batches(batch_id), ordinal INTEGER NOT NULL,
        version_id TEXT NOT NULL REFERENCES news_article_versions(version_id), observed_at TEXT,
        metadata TEXT NOT NULL, PRIMARY KEY(batch_id, ordinal))''')
    db.execute('CREATE INDEX IF NOT EXISTS news_version_sightings ON news_occurrences(version_id)')


def project(db, batch_id, source, stage, scope, captured_at, rows):
    """Project exactly one immutable receipt, atomically. Never commit caller work."""
    result = dict(batch_id=batch_id, projected_rows=0)
    if not _supported(source, stage):
        return result | {'status': 'unsupported'}
    if rows is None:
        return result | {'status': 'error'}
    if not isinstance(rows, list):
        raise ValueError(f'{batch_id}: expected a list of records')
    # RELEASE of an outermost savepoint would commit on a fresh connection.
    if not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')
    db.execute('SAVEPOINT organize_batch')
    try:
        _schema(db)
        inserted = db.execute('''INSERT INTO news_organized_batches VALUES (?,?,?,?,?,?)
            ON CONFLICT(batch_id) DO NOTHING''', (batch_id, source, stage, scope, captured_at, len(rows))).rowcount
        if inserted:
            for ordinal, row in enumerate(rows):
                version, occurrence = _record(source, batch_id, ordinal, row)
                db.execute('''INSERT INTO news_article_versions VALUES (?,?,?,?,?,?)
                    ON CONFLICT(version_id) DO NOTHING''', version)
                db.execute('INSERT INTO news_occurrences VALUES (?,?,?,?,?)', occurrence)
    except BaseException:
        db.execute('ROLLBACK TO organize_batch')
        raise
    finally:
        db.execute('RELEASE organize_batch')
    return result | dict(status='projected' if inserted else 'already_projected',
                         projected_rows=len(rows) if inserted else 0)


def _connect(path, mode):
    db = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=' + mode, uri=True, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    return closing(db)


def replay_batch(path, batch_id):
    """Validate the acquisition digest/count before opening the writer."""
    receipt = acquisition_cache.replay(path, batch_id)
    with _connect(path, 'rw') as db, db:
        return project(db, batch_id, receipt['source'], receipt['stage'], receipt['scope'],
                       receipt['captured_at'], receipt['rows'])


def _initialized(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='news_organized_batches'").fetchone() is not None


def catch_up(path):
    """Consider a finite snapshot in pages. A corrupt batch stays pending for retry."""
    report = dict(projected_batches=0, projected_rows=0, failed_batches=0, failures=[])
    with _connect(path, 'ro') as reader:
        end = reader.execute('SELECT max(rowid) FROM batches').fetchone()[0] or 0
        cursor = 0
        while cursor < end:
            missing = ('AND NOT EXISTS (SELECT 1 FROM news_organized_batches n WHERE n.batch_id=b.id)'
                       if _initialized(reader) else '')
            page = reader.execute(f'''SELECT b.rowid, b.id, b.source, b.stage FROM batches b
                WHERE b.rowid>? AND b.rowid<=? AND b.outcome IN ('captured','empty') {missing}
                ORDER BY b.rowid LIMIT 128''', (cursor, end)).fetchall()
            if not page:
                break
            for cursor, batch_id, source, stage in page:
                if not _supported(source, stage):
                    continue
                try:
                    result = replay_batch(path, batch_id)
                except (KeyError, ValueError, sqlite3.DatabaseError) as exc:
                    report['failed_batches'] += 1
                    report['failures'].append(dict(batch_id=batch_id, error=str(exc)))
                    continue
                report['projected_batches'] += result['status'] == 'projected'
                report['projected_rows'] += result['projected_rows']
    return report


def show(path, batch_id):
    """Read the projection in immutable batch order without creating or repairing anything."""
    with _connect(path, 'ro') as db:
        db.execute('BEGIN')
        receipt = db.execute(f'SELECT {acquisition_cache.FIELDS} FROM batches WHERE id=?', (batch_id,)).fetchone()
        if receipt is None:
            raise KeyError(f'unknown batch: {batch_id}')
        info = dict(receipt)
        if info['outcome'] == 'error':
            status = 'error'
        elif not _supported(info['source'], info['stage']):
            status = 'unsupported'
        elif _initialized(db) and db.execute('SELECT 1 FROM news_organized_batches WHERE batch_id=?', (batch_id,)).fetchone():
            status = 'projected'
        else:
            status = 'pending'
        records = []
        if status == 'projected':
            rows = db.execute('''SELECT o.batch_id, o.ordinal, v.source, b.stage, b.scope, b.captured_at,
                o.observed_at, v.article_key, v.version_id, v.title, v.text, v.material, o.metadata
                FROM news_occurrences o JOIN news_article_versions v ON v.version_id=o.version_id
                JOIN news_organized_batches b ON b.batch_id=o.batch_id WHERE o.batch_id=? ORDER BY o.ordinal''', (batch_id,))
            for row in rows:
                item = dict(row)
                item.update(json.loads(item.pop('metadata')))
                records.append(item)
        return dict(batch=info, status=status, records=records)


def _print_batch(result):
    info = result['batch']
    labels = {'pending': '尚未整理', 'projected': '已整理', 'error': '采集失败', 'unsupported': '不在新闻整理范围'}
    print(f"批次 {info['id']} · {info['source']} · {labels[result['status']]}")
    print(f"采集时间：{info['captured_at']}　范围：{info['scope'] or '未指定'}")
    if result['status'] == 'pending':
        print(f"可用 --batch {info['id']} 离线补录。")
    elif info['error']:
        print(info['error'])
    elif result['status'] == 'projected' and not result['records']:
        print('原始批次为空。')
    for r in result['records']:
        print(f"\n[{r['ordinal']}] {r['title'] or '（无标题）'}")
        print(f"发布：{r['published_at'] or '未知'}（精度：{r['published_at_precision'] or '未知'}）　观察：{r['observed_at'] or '未知'}")
        print(f"站点：{r['site'] or '未知'}　署名：{r['credit'] or '未知'}　发布机构：{r['issuer'] or '未知'}")
        material = {'title': '仅标题', 'excerpt': '摘录', 'full_text': '全文'}.get(r['material'], '无文本')
        print(f"材料：{material}" + (f"　{r['text']}" if r['text'] and r['text'] != r['title'] else ''))
        if r['url']:
            print(f"条目链接：{r['url']}")
        for key, label in [('credit_evidence', '署名依据'), ('issuer_evidence', '机构依据'),
                           ('descriptors', '描述依据'), ('actions', '动作原句')]:
            items = r[key] or []
            for item in items if isinstance(items, list) else [items]:
                print(f"{label} [{item['field']}]：{item['quote']}")


def main(argv=None):
    import sys
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--db', type=Path, default=acquisition_cache.DEFAULT, help='已有的采集缓存 SQLite 文件')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--batch', metavar='BATCH', help='离线重放一个批次')
    group.add_argument('--pending', action='store_true', help='补齐缺少整理记录的批次')
    group.add_argument('--show', metavar='BATCH', help='查看来源、时间、内容、引文和原始行号；null 表示没有证据')
    group.add_argument('--align', nargs='+', metavar='TERM', help='按词对齐来源版本和可定位的数值引文')
    parser.add_argument('--as-of', help='只看此时已经收到的记录，必须带时区')
    parser.add_argument('--note', action='append', type=Path, default=[], help='同时查看粘贴或截图转录回执，可重复')
    args = parser.parse_args(argv)
    if args.align is None and (args.note or args.as_of):
        parser.error('--note and --as-of require --align')
    try:
        if args.align is not None:
            from newsroom.alignment import align
            result = align(args.db, args.align, args.as_of, args.note)
        elif args.show is not None:
            result = show(args.db, args.show)
        elif args.batch is not None:
            result = replay_batch(args.db, args.batch)
        else:
            result = catch_up(args.db)
    except (KeyError, OSError, ValueError, sqlite3.DatabaseError) as exc:
        parser.exit(1, f'{exc}\n')
    if args.show is not None and sys.stdout.isatty():
        _print_batch(result)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(result.get('failed_batches')))


if __name__ == '__main__':
    raise SystemExit(main())

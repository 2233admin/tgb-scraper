"""Read retained tgb-scraper records during explicit, offline index preparation.

Weather/training selectors pin one SHA-256 manifest. Omission requires exactly
one candidate, never the newest mtime. Bilibili/social selectors name a lane;
CCTV and entertainment need none. No module-level discovery or acquisitions.
"""
from contextlib import closing
from datetime import date
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3

from .crawler_jobs import METRIC_PACKS, load_jobs
from .key_index import checked_rows
from .receipts import replay_on
from .record_market import _local, parquet_rows

DATASETS = ("hot", 'weather', 'training', 'cctv-early', 'bilibili', 'entertainment', 'social')
_DIGEST = r'[0-9a-f]{64}'
_DAY = r'[0-9]{4}-[0-9]{2}-[0-9]{2}'
_HISTORY = {
    'bilibili-schedule': ('mainland-history', 'platform_schedule_reference'),
    'bili-hot-search': ('history-charts', 'archived_hot_search_observation'),
    'bili-weekly-picks': ('history-charts', 'weekly_issue_member'),
    'bili-engagement-release': ('history-charts', 'derived_message_counts'),
    'entertainment': ('mainland-history', 'index_reference'),
}
_COLUMNS = {
    'douyin': ('tag_id', 'name', 'hot_value', 'taken_at'),
    'douyin-search': ('keyword', 'rank', 'desc', 'author', 'likes', 'comments', 'shares', 'url', 'taken_at', 'create_time', 'collects'),
    'xiaohongshu': ('note_id', 'title', 'likes', 'taken_at'),
    'xiaohongshu-search': ('keyword', 'note_id', 'title', 'likes', 'taken_at'),
}
_PILOTS = {
    'xiaohongshu': ('feed-investment-pilot.jsonl', 'topic-search-pilot.jsonl'),
    'jiuyangongshe': ('study-publish-opencli-pilot.jsonl', 'study-publish-visible-bodies-pilot.jsonl', 'article-body-opencli-pilot.jsonl'),
}


def _file(path):
    path = _local(path)
    if not path.is_file():
        raise FileNotFoundError(f'missing corpus file: {path}')
    return path


def _day(value):
    if value is None or value == '':
        return ''
    if not isinstance(value, str) or not re.fullmatch(_DAY, value):
        raise ValueError(f'expected dated evidence, got {value!r}')
    return date.fromisoformat(value).isoformat()


def _required(row, key):
    value = row[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'expected nonempty {key}')
    return value


def _object(raw):
    row = json.loads(raw)
    if not isinstance(row, dict):
        raise ValueError('expected JSON object')
    return row


def _manifest(folder, selector, weather=False):
    prefix, suffix = ('index-', '.json') if weather else ('', '')
    if selector is None:
        pattern = re.compile(prefix + '(' + _DIGEST + ')' + re.escape(suffix))
        candidates = [match[1] for p in _local(folder).iterdir() if (match := pattern.fullmatch(p.name))]
        if not candidates:
            raise FileNotFoundError(f'no corpus manifest in {folder}')
        if len(candidates) != 1:
            raise ValueError('multiple corpus manifests; select one exact SHA-256 ID')
        selector, = candidates
    elif not re.fullmatch(_DIGEST, selector):
        raise ValueError('expected exact lowercase SHA-256 manifest ID')
    path = folder / (prefix + selector + suffix) if weather else folder / selector / 'manifest.json'
    raw = _file(path).read_bytes()
    if sha256(raw).hexdigest() != selector:
        raise ValueError(f'manifest digest mismatch: {path}')
    return selector, path.parent, _object(raw)


def _shard(path, spec):
    raw = _file(path).read_bytes()
    if sha256(raw).hexdigest() != spec['sha256']:
        raise ValueError(f'shard digest mismatch: {path.name}')
    count = raw.count(b'\n') + int(bool(raw) and not raw.endswith(b'\n'))
    if type(spec['rows']) is not int or count != spec['rows']:
        raise ValueError(f'shard row count mismatch: {path.name}')
    for line in BytesIO(raw):
        yield _object(line)


def _weather(root, selector):
    release, folder, meta = _manifest(root/'data/ops/weather', selector, weather=True)
    if (meta['format'] != 'weather-news-index/1' or not re.fullmatch(_DIGEST, meta['sha256'])
            or meta['file'] != 'mentions-' + meta['sha256'] + '.jsonl'):
        raise ValueError('invalid weather index manifest')
    path = folder / meta['file']
    origin = path.relative_to(root).as_posix()
    for ordinal, row in enumerate(_shard(path, meta)):
        # Two retained occurrences can have the same source version.
        key = f"{row['version']}:{ordinal}"
        yield key, _day(row['day']), _required(row, 'source'), dict(row, origin=origin, ordinal=ordinal,
                                                                    release=release, material='weather_topic_mention')


def _training(root, selector):
    release, folder, meta = _manifest(root/'data/ops/training-releases', selector)
    if meta['format'] != 'local-text-release/1' or meta['purpose'] != 'local-text':
        raise ValueError('expected local-text release')
    for name, spec in sorted(meta['shards'].items()):
        match = re.fullmatch(r'([a-z0-9]+(?:-[a-z0-9]+)*)-(train|holdout)', name)
        if not match or spec['file'] != name + '.jsonl':
            raise ValueError('invalid training shard name or split')
        group, split = match.groups()
        path = folder / spec['file']
        origin = path.relative_to(root).as_posix()
        for ordinal, row in enumerate(_shard(path, spec)):
            if row['group'] != group or not row['origins'] or not isinstance(row['origins'], list):
                raise ValueError(f'training source mismatch: {name}:{ordinal}')
            _required(row, 'material')
            text = _required(row, 'text')
            for evidence in row['origins']:
                _required(evidence, 'license')
                _required(evidence, 'attribution')
                if 'text_sha256' in evidence and sha256(text.encode()).hexdigest() != evidence['text_sha256']:
                    raise ValueError(f'training text digest mismatch: {name}:{ordinal}')
            yield _required(row, 'id'), _day(row.get('day')), group, dict(row, source=group, origin=origin,
                  ordinal=ordinal, split=split, release=release, purpose=meta['purpose'])


def _cctv(root):
    rel = 'data/ops/cctv-xwlb-early-archive/receipt.json'
    receipt = _object(_file(root/rel).read_bytes())
    items = receipt['items']
    if not isinstance(items, list) or len(items) != receipt['counts']['item_references']:
        raise ValueError('early archive item count mismatch')
    for row in items:
        _required(row, 'source')
        yield _required(row, 'id'), _day(row.get('broadcast_date')), _required(row, 'kind'), dict(
            row, origin=rel, observed_on=receipt.get('observed_on'), material='archival_reference')


def _history(root, lane):
    folder, material = _HISTORY[lane]
    rel = f'data/ops/{folder}/job.sqlite3'
    path = _file(root/rel)
    # Immutable mode never creates sidecars. Don't omit uncheckpointed writes.
    for suffix in ('-wal', '-journal'):
        sidecar = _local(path.with_name(path.name + suffix))
        if sidecar.exists() and sidecar.stat().st_size:
            raise ValueError(f'not a checkpointed offline history database: {rel}')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        units = db.execute("SELECT day,batch,n FROM units WHERE source=? AND state='captured' ORDER BY rank", (lane,))
        for day, batch, count in units:
            day = _day(day)
            receipt = replay_on(db, batch)
            for ordinal, row in enumerate(checked_rows(receipt, lane, day, count)):
                if row['material'] != material:
                    raise ValueError(f'unexpected {lane} material: {row["material"]}')
                yield f"{lane}:{day}:{row['key']}", day, lane, dict(row, source=row.get('source') or receipt['source'],
                      origin=rel, batch=batch, batch_source=receipt['source'], batch_sha256=receipt['sha256'],
                      captured_at=receipt['captured_at'], ordinal=ordinal)


def _social_files(root, lane):
    # Only a dated directory's published files, never staging, receipts or aggregate reports.
    folder = _local(root/'data/index'/lane)
    for part in sorted(folder.iterdir()):
        if not re.fullmatch(_DAY, part.name):
            continue
        _day(part.name)
        for path in sorted(_local(part).iterdir()):
            if path.name in _PILOTS.get(lane, ()) or (lane in _COLUMNS and re.fullmatch(r'part-[0-9]{6}(?:[0-9]{6})?\.parquet', path.name)):
                yield _file(path)


def _json_lines(path):
    with path.open('rb') as source:
        for ordinal, line in enumerate(source):
            yield ordinal, _object(line)


def _search_count(root, path):
    token = path.stem.removeprefix('part-')
    report = _local(root/'data/staging/douyin-search'/f'run-{path.parent.name}-{token}.json')
    if not report.exists():
        return None  # Older snapshots predate per-run receipts.
    meta = _object(_file(report).read_bytes())
    # Compare the logical path; never follow a path declared in a receipt.
    rel = path.relative_to(root).as_posix()
    declared = meta['parquet'].replace('\\', '/') if isinstance(meta.get('parquet'), str) else ''
    if (meta.get('status') != 'published' or not (declared == rel or declared.endswith('/' + rel))
            or type(meta['rows']) is not int or meta['rows'] < 0):
        raise ValueError(f'invalid published search receipt: {report.name}')
    return meta['rows']


def _social(root, lane):
    found = False
    for path in _social_files(root, lane):
        found = True
        origin = path.relative_to(root).as_posix()
        parquet = path.suffix == '.parquet'
        expected = _search_count(root, path) if lane == 'douyin-search' else None
        count = 0
        records = parquet_rows(root, path, _COLUMNS[lane]) if parquet else _json_lines(path)
        for ordinal, row in records:
            count += 1
            if not parquet and row.get('platform') != lane:
                raise ValueError(f'unexpected platform: {origin}:{ordinal}')
            if lane == 'jiuyangongshe':
                basis = 'published_at_raw'
                _required(row, 'text_scope')
                _required(row, 'url')
            else:
                basis = 'taken_at' if parquet else 'observed_at_utc'
                identity = {'douyin': 'tag_id', 'douyin-search': 'url'}.get(lane, 'note_id')
                _required(row, identity)
            stamp = row.get(basis) or ''
            match = re.match(rf'^({_DAY})(?:[ T]|$)', stamp)
            day = _day(match[1]) if match else ''
            data = dict(row, origin=origin, ordinal=ordinal, source=row.get('source') or lane, day_basis=basis if day else None)
            if lane == 'douyin-search':
                data['description'] = row['desc']  # Searchable caption, not video text.
            yield f'{origin}:{ordinal}', day, lane, data
        if expected is not None and count != expected:
            raise ValueError(f'search shard row count mismatch: {origin}')
    if not found:
        raise FileNotFoundError(f'no retained {lane} record shards')


def _hot(root, selector):
    if selector is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", selector):
        raise ValueError("invalid hot job selector")
    jobs = load_jobs(_file(root / "crawlers.json"))
    matches = [job for job in jobs if job.id == selector]
    if not selector or len(matches) != 1:
        raise ValueError("hot requires --selector with one registered job id")
    job = matches[0]
    board = job.board
    if not isinstance(board, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", board):
        raise ValueError("invalid hot board")
    if not isinstance(job.fields, dict):
        raise ValueError("invalid hot field map")
    if sum(isinstance(j.board, str) and j.board.casefold() == board.casefold() for j in jobs) != 1:
        raise ValueError("shared hot board cannot identify one job")
    path = _file(root / "data" / "hot" / board / "rows.parquet")
    columns = ["code", "board", "source", "title", "text", "url", "author", "uid", "created_at",
               "published_at", "published_at_raw", "published_at_precision", "published_timezone",
               "source_created_at", "timestamp_provenance", "timestamp_confidence", "first_seen_at",
               "first_fetched_at", "last_fetched_at"]
    # Unmapped numeric columns contain legacy defaults, not measured zeros.
    columns.extend(key for pack in METRIC_PACKS.values() for key in pack if job.fields.get(key))
    for _, row in parquet_rows(root, path, columns):
        if row.get("board") != board:
            raise ValueError(f"hot board mismatch: {board}")
        stamp = row.get("created_at")
        if not isinstance(stamp, str):
            raise ValueError("expected stored hot created_at string")
        yield _required(row, "code"), _day(stamp[:10]), board, row


def rows(dataset, root, selector=None):
    """Yield (key, day or '', source/category label, JSON data) from the explicit workspace."""
    text = os.fspath(root)
    if not text or '://' in text or text.replace('\\', '/').startswith('//') or '..' in Path(text).parts:
        raise ValueError('expected an explicit local workspace root')
    root = _local(Path(text))
    if dataset not in DATASETS or (selector is not None and not isinstance(selector, str)):
        raise ValueError('invalid corpus dataset or selector')
    if dataset == "hot":
        yield from _hot(root, selector)
    elif dataset == 'weather':
        yield from _weather(root, selector)
    elif dataset == 'training':
        yield from _training(root, selector)
    elif dataset in ('cctv-early', 'entertainment'):
        if selector is not None:
            raise ValueError(f'{dataset} does not take a selector')
        yield from (_cctv(root) if dataset == 'cctv-early' else _history(root, dataset))
    else:
        if dataset == 'bilibili':
            lanes = tuple(k for k in _HISTORY if k != 'entertainment')
            reader = _history
        else:
            lanes = (*_COLUMNS, 'jiuyangongshe')
            reader = _social
        if selector is not None and selector not in lanes:
            raise ValueError(f'expected one of: {", ".join(lanes)}')
        for lane in (lanes if selector is None else (selector,)):
            yield from reader(root, lane)

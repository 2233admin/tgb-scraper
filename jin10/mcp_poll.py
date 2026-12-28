"""Adapt one guarded list_flash receipt to the news archive and collector."""
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from nmd_runtime.acquisition_cache import capture
from newsroom.temporal import CLOCKS, publication, record_observations

SOURCE = 'jin10-flash'
ACCESS_MARKERS = ('该内容仅为VIP用户提供', '升级至最新版本解锁')


def poll(data):
    from jin10.mcp import query

    page = query('list_flash', {}, db_path=data/'ops/jin10-mcp/state.sqlite3')
    receipt, at = page['receipt'], page['observed_at']
    if (page['origin'] not in ('remote', 'cache') or type(receipt) is not int or receipt < 1
            or datetime.fromisoformat(at).utcoffset() != timedelta(0)):
        raise ValueError('invalid list_flash receipt')
    result = page['structuredContent']
    if result['status'] != 200 or not isinstance(result['data']['items'], list):
        raise ValueError('unsuccessful list_flash page')
    rows = [flash_row(item, at, receipt) for item in result['data']['items']]
    scope = f'jin10_mcp:list_flash:{receipt}'
    batch = capture(data/'acquisition-cache.sqlite3', 'news:'+SOURCE, rows, stage='parsed_rows',
                    scope=scope, batch_id=scope, captured_at=at)
    return rows, batch


def flash_row(item, at, receipt):
    from news import INCOMPLETE_ARTICLE, row

    url, text, stamp = (item[k] for k in ('url', 'content', 'time'))
    title = item.get('title')
    if not all(isinstance(v, str) for v in (url, text, stamp)) or ('title' in item and not isinstance(title, str)):
        raise ValueError('invalid list_flash item')
    parts = urlsplit(url)
    if parts.scheme not in ('https', 'http') or not parts.hostname or parts.username is not None or any(c.isspace() for c in url):
        raise ValueError('invalid list_flash item URL')
    # The URL is the native identity. The code indexes an exact version, not an upstream ID.
    version = json.dumps((SOURCE, url, title, text, stamp), ensure_ascii=False, separators=(',', ':'))
    r = row(SOURCE, url, title, text, stamp, 'jin10_mcp')
    visible = re.sub(r'<[^>]+>', '', text).strip()
    complete = bool(visible) and not INCOMPLETE_ARTICLE.search(visible) and not any(m in visible for m in ACCESS_MARKERS)
    r.update(publication(stamp, field='time', kind='list_flash'), code=hashlib.sha256(version.encode()).hexdigest(),
             created_at=stamp, _origin_key='url:'+url, _observed_at=at, observed_at=at, mcp_receipt=receipt,
             body_complete=complete)
    if r['body_complete']:
        r['_body_at'] = at
    return r


def publish(db, root, rows, batch, *, run_id, regular):
    """Serialize publishers; the caller commits the receipt with seen, never with capture."""
    import flash.followup as flash_followup
    from news import MCP_FLASH_SCHEMA, partition_rows_by_month, write_part

    db.execute('CREATE TABLE IF NOT EXISTS jin10_mcp_commits(batch TEXT PRIMARY KEY NOT NULL)')
    if not db.execute('INSERT OR IGNORE INTO jin10_mcp_commits VALUES (?)', (batch,)).rowcount:
        return 0, 0
    new = []
    for item in rows:
        inserted = db.execute('INSERT OR IGNORE INTO seen(code,floor,board) VALUES (?,1,?)',
                              (item['code'], SOURCE)).rowcount
        # The journal may retain a prior effective publication time; a version keeps its own wire time.
        journal = item | {'_legacy_known': not inserted}
        record_observations(db, 'news:'+SOURCE, [journal])
        if inserted:
            item.update({key: journal[key] for key in CLOCKS})
            new.append(item)
    part = None
    part_chunks: list[tuple[str, list[dict]]] = []
    if new:
        buckets = partition_rows_by_month(new)
        for month in sorted(buckets):
            chunk = buckets[month]
            folder = root/'data/parquet/board=news'/month
            # Reuse the same destination if a crash leaves a shard before the SQLite commit.
            path = folder/f"part-mcp-{chunk[0]['mcp_receipt']}-{SOURCE}.parquet"
            write_part(path, chunk, MCP_FLASH_SCHEMA)
            rel = path.relative_to(root).as_posix()
            part_chunks.append((rel, chunk))
        part = part_chunks[0][0]
    queued = 0
    if run_id:
        filings = [r for r in new if flash_followup.filing_issuer(r)]
        for rel, chunk in part_chunks:
            chunk_filings = [r for r in chunk if flash_followup.filing_issuer(r)]
            queued += flash_followup.enqueue(db, run_id, rel, chunk_filings)
        if regular:
            outcome = 'candidates' if filings else 'no_match' if new else 'no_new' if rows else 'empty'
            flash_followup.record_poll(db, run_id, sys.argv, outcome=outcome, parsed=len(rows), checked=len(new),
                                       hits=len(filings), queued=queued, part=part)
    return len(new), queued

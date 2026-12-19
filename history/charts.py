"""One archived TrendRadar observation of B站热搜 per day, not an official bulletin
or a ranking of videos. Search URLs are locators only and are never fetched.
"""
from contextlib import closing
from datetime import date
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

REVISION = 'c4dd6063814018585399bcbc3d1a3d06c02bc7aa'
BASE = f'https://raw.githubusercontent.com/sansan0/TrendRadar/{REVISION}/output/news'
PLATFORM = 'bilibili-hot-search'
START_DATE = date(2025, 12, 21)
END_DATE = date(2025, 12, 27)
ROWS_PER_DAY = 30
TOTAL_ROWS = 210
# Last recorded platform crawl minute and SHA-256 of the corresponding daily file.
SNAPSHOTS = {
    '2025-12-21': ('23-40', '68a2a712c1c24d3428f98e5fb6f4d8d9d4c906d6cde3c9a562cc675c8898f63e'),
    '2025-12-22': ('23-45', '59dce0a801a9b3d93c20b99a18c0fde9023b2084b3ec947b9fd91cc41937cbdb'),
    '2025-12-23': ('23-44', '29a33d1eca367d3c42449a47c0daff33d225d85a8c2d46512a6436a9cf19bf8e'),
    '2025-12-24': ('23-43', '618fcabad5377082cce9006febeb8451a9705210ee57b29bf94f1116dc715339'),
    '2025-12-25': ('23-42', '957c4295a11aaf57a2033275492f1a7b4ffb3da7e88f3e90c005d4dc139b0b29'),
    '2025-12-26': ('23-43', '0b3e527e277cd6f503ab3b90d92567f58d477860e9968da144e2fddfeb43b175'),
    '2025-12-27': ('23-40', '9b9253381ab81bd3008929cf1fd18c7e02d59f35e473d5e955ee473055b8dc43'),
}
MAX_BYTES = 1024 * 1024


def fetch(client, day: date) -> list[dict]:
    stamp = day.isoformat()
    if stamp not in SNAPSHOTS:
        return []
    minute, digest = SNAPSHOTS[stamp]
    source = f'{BASE}/{stamp}.db'
    with TemporaryDirectory() as directory:
        path = Path(directory, 'snapshot.db')
        checksum = sha256()
        with client.stream('GET', source, headers={'Accept-Encoding': 'identity'}, follow_redirects=False) as response:
            response.raise_for_status()
            with path.open('wb') as out:
                for chunk in response.iter_raw(65536):
                    if out.tell() + len(chunk) > MAX_BYTES:
                        raise ValueError('TrendRadar archive exceeds size limit')
                    checksum.update(chunk)
                    out.write(chunk)
        if checksum.hexdigest() != digest:
            raise ValueError('TrendRadar archive SHA-256 mismatch')
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA query_only=ON')
            entries = db.execute('''SELECT r.id, r.rank, n.title, n.url FROM rank_history r
                JOIN news_items n ON n.id = r.news_item_id
                WHERE n.platform_id = ? AND r.crawl_time = ? ORDER BY r.rank, r.id LIMIT 31''',
                (PLATFORM, minute)).fetchall()
    if len(entries) != ROWS_PER_DAY:
        raise ValueError('Unexpected TrendRadar snapshot count')
    observed_at = f"{stamp}T{minute.replace('-', ':')}+08:00"
    return [dict(key=f'{PLATFORM}:{stamp}:{row_id}', date=stamp, title=title, url=url,
                 rank=rank, observed_at=observed_at, platform=PLATFORM,
                 material='archived_hot_search_observation', attribution='sansan0/TrendRadar',
                 revision=REVISION, source_url=source, source_sha256=digest)
            for row_id, rank, title, url in entries]

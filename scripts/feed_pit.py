"""Offline observation-time replay of platform feeds; never backdate report availability."""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

import pyarrow as pa
import pyarrow.parquet as pq
from social.index import feed_daily, is_finance, parse_count, zscore

ROOT = Path(__file__).resolve().parent.parent / 'data/index'
CN = timezone(timedelta(hours=8))
FIELDS = {'douyin': ('tag_id', 'name', 'hot_value'), 'xiaohongshu': ('note_id', 'title', 'likes')}


def rebuild(root, cutoff):
    if cutoff.tzinfo is None:
        raise ValueError('cutoff requires timezone')
    daily, latest, inputs = [], {}, []
    for platform, (key, text, counter) in FIELDS.items():
        posts = []
        for path in sorted((root / platform).glob('*/*.parquet')):
            raw = path.read_bytes()
            table = pq.ParquetFile(pa.BufferReader(raw)).read()
            values = table.to_pylist()
            stamps = {r['taken_at'] for r in values}
            if len(stamps) != 1:
                raise ValueError(f'expected one observation minute: {path}')
            stamp = stamps.pop()
            end = datetime.strptime(stamp, '%Y-%m-%d %H:%M').replace(tzinfo=CN) + timedelta(minutes=1)
            if end > cutoff:
                continue
            receipt = dict(file=path.relative_to(root).as_posix(), taken_at=stamp, rows=len(values), sha256=hashlib.sha256(raw).hexdigest())
            inputs.append(receipt)
            previous = latest.get(platform)
            if previous is None or (stamp, receipt['file']) > (previous['taken_at'], previous['file']):
                latest[platform] = receipt
            for row in values:
                if row.get(key) and row.get(text):
                    posts.append(dict(platform=platform, day=stamp[:10], post_id=row[key], finance=is_finance(row[text]), engagement=parse_count(row.get(counter))))
        days = feed_daily(posts).get(platform, {})
        history = []
        for day, metrics in sorted(days.items()):
            ratio = metrics['relative_engagement']
            if not metrics['finance_posts'] or not metrics['posts_with_engagement'] or not metrics['finance_engagement_avg']:
                ratio = None
            if ratio is not None:
                history.append(ratio)
            daily.append(dict(platform=platform, day=day, **(metrics | {'relative_engagement':ratio}),
                              relative_engagement_z=zscore(history)[-1] if ratio is not None else None))
    return dict(latest=latest, inputs=inputs, daily=daily, observation_cutoff=cutoff.isoformat())


def main():
    report = rebuild(ROOT, datetime.now(CN))
    report['generated_at'] = datetime.now(CN).isoformat()
    path = ROOT / 'social-asset/feed-pit.json'
    path.parent.mkdir(exist_ok=True)
    with NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as f:
        json.dump(report, f, ensure_ascii=False, indent=2, allow_nan=False)
    Path(f.name).replace(path)
    for platform in FIELDS:
        rows = [r for r in report['daily'] if r['platform'] == platform]
        print(platform, report['latest'].get(platform), rows[-1] if rows else None)


if __name__ == '__main__':
    main()

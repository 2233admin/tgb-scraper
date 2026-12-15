"""Read the pinned normalized Chinese Wikinews archive, not live or guaranteed complete articles."""
from collections.abc import Iterator
from datetime import date
import hashlib
from io import BytesIO
import json
from pathlib import Path


ARCHIVE = 'history-pilot-20261127/wikinews-dated-articles.jsonl'
ARCHIVE_SHA256 = 'b986725873264031cba496a1e8ffee8f9b4fee9e70db370863d25b63d601ddbf'
MAX_ARCHIVE_BYTES = 24 * 1024 * 1024
WIKI_POLICY = 'https://zh.wikinews.org/wiki/Wikinews:版权信息'


def wiki_allowed(row):
    rev = row.get('revision_id')
    return (type(rev) is int and rev > 0 and row.get('publisher') == '中文维基新闻'
            and row.get('url') == f'https://zh.wikinews.org/wiki/Special:PermanentLink/{rev}'
            and row.get('text_license') == 'CC BY 4.0' and row.get('license_policy_url') == WIKI_POLICY
            and all(isinstance(row.get(k), str) and row[k].strip() for k in ('attribution', 'title')))


def iter_wikinews(data: Path) -> Iterator[tuple[str, str, dict]]:
    """Yield archive text from verified bytes. Only a missing archive is optional."""
    try:
        with (data / ARCHIVE).open('rb') as stream:
            payload = stream.read(MAX_ARCHIVE_BYTES + 1)
    except FileNotFoundError:
        return
    if len(payload) > MAX_ARCHIVE_BYTES:
        raise ValueError(f'{ARCHIVE}: archive exceeds {MAX_ARCHIVE_BYTES} bytes')
    if hashlib.sha256(payload).hexdigest() != ARCHIVE_SHA256:
        raise ValueError(f'{ARCHIVE}: SHA-256 digest mismatch')

    for number, line in enumerate(BytesIO(payload), 1):
        locator = f'{ARCHIVE}:{number}'
        try:
            row = json.loads(line.decode('utf-8'))
        except ValueError as exc:
            raise ValueError(f'{locator}: invalid UTF-8 JSON') from exc
        if not isinstance(row, dict) or not wiki_allowed(row):
            raise ValueError(f'{locator}: invalid Wikinews revision, attribution or license')
        if row['attribution'] != '维基新闻及各条目贡献者':
            raise ValueError(f'{locator}: unexpected normalized archive attribution')
        page_id, text, day = row.get('page_id'), row.get('text'), row.get('published_on')
        if type(page_id) is not int or page_id <= 0:
            raise ValueError(f'{locator}: invalid page_id')
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f'{locator}: missing archive text')
        try:
            canonical_day = date.fromisoformat(day).isoformat()
        except (TypeError, ValueError) as exc:
            raise ValueError(f'{locator}: invalid published_on') from exc
        if day != canonical_day:
            raise ValueError(f'{locator}: published_on must be YYYY-MM-DD')
        yield 'archive:zh-wikinews', locator, dict(
            title=row['title'], text=text, code=str(page_id), url=row['url'],
            published_at=day, published_at_precision='day', material='archive_text',
            revision=str(row['revision_id']), use_status=row['text_license'],
            rights_url=row['license_policy_url'], attribution=row['attribution'],
            evidence_basis='fixed_revision_archive')

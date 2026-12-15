"""Third-party Bilibili schedule references from bangumi-data, not episode or popularity history.

The publisher's CONTRIBUTING.md distinguishes an item's premiere from its on-air
site's schedule. Use the site broadcast rule's explicit anchor, or the site's
begin when no rule is given. Never expand a recurrence or copy the item's date.
"""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import re
from threading import Lock


REVISION = '0.3.239'
SOURCE_URL = f'https://unpkg.com/bangumi-data@{REVISION}/dist/data.json'
SHA256 = 'facc594292ce88a4fcd826ad7ad99890deff59d2030c565006a4bd59b4af50e6'
SITES = {'bilibili', 'bilibili_hk_mo_tw', 'bilibili_hk_mo', 'bilibili_tw'}
UTC8 = timezone(timedelta(hours=8))
LAUNCH_DAY = date(2009, 6, 26)  # Older shows can carry pre-platform dates even in site fields.
_by_day = None
_load_lock = Lock()


def fetch(client, day: date) -> list[dict]:
    """Return listings dated on `day` in UTC+8. Download errors aren't empty days."""
    global _by_day
    with _load_lock:
        if _by_day is None:
            response = client.get(SOURCE_URL)
            response.raise_for_status()
            payload = response.content
            if hashlib.sha256(payload).hexdigest() != SHA256:
                raise ValueError(f'bangumi-data {REVISION}: SHA-256 mismatch')
            _by_day = _index(json.loads(payload)['items'])
    return [row.copy() for row in _by_day.get(day, {}).values()]


def _schedule(site):
    rule = site.get('broadcast')
    if rule:
        match = re.fullmatch(r'R/([^/]+)/P[0-9]{1,2}[DM]', rule)
        if not match:
            return None
        stamp, basis, evidence = match[1], 'site_broadcast_anchor', rule
    else:
        stamp = evidence = site.get('begin')
        basis = 'site_begin'
    if not stamp:
        return None
    try:
        instant = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if instant.tzinfo is None:
        return None
    day = instant.astimezone(UTC8).date()
    if day < LAUNCH_DAY:
        return None
    return day, basis, evidence


def _index(items):
    by_day = {}
    for item in items:
        for site in item['sites']:
            name, media_id = site['site'], site.get('id', '')
            if name not in SITES or site.get('url') or not re.fullmatch(r'[0-9]+', media_id):
                continue  # This revision's Bilibili links all use the md{{id}} template.
            schedule = _schedule(site)
            if schedule is None:
                continue
            day, basis, evidence = schedule
            key = f'{name}:md{media_id}'
            day_rows = by_day.setdefault(day, {})
            if key in day_rows:
                continue  # Several chapters can point to the same platform listing.
            titles = item['titleTranslate'].get('zh-Hans') or [item['title']]
            day_rows[key] = dict(
                key=key, title=titles[0], url=f'https://www.bilibili.com/bangumi/media/md{media_id}/',
                date=day.isoformat(), material='platform_schedule_reference', site=name,
                date_basis=basis, date_evidence=evidence, date_timezone='UTC+08:00',
                source_url=SOURCE_URL, revision=REVISION, attribution='bangumi-data',
                license='CC BY 4.0', license_url='https://creativecommons.org/licenses/by/4.0/',
            )
    return by_day

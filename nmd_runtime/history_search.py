"""Search local, verified history-v1 receipts; never fetch or infer coverage."""

from datetime import date
from pathlib import Path
import re

from . import history_download


def _bound(value):
    if value is None or type(value) is date:
        return value
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError('expected YYYY-MM-DD')
    return day


def _dates(folder, start, end):
    if folder.resolve() != folder:
        raise ValueError('history path must not cross links')
    if start and end:
        for ordinal in range(end.toordinal(), start.toordinal() - 1, -1):
            day = date.fromordinal(ordinal).isoformat()
            try:
                (folder / (day + '.json')).lstat()
            except FileNotFoundError:
                continue
            yield day
    else:
        for path in folder.iterdir():
            if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}\.json', path.name):
                continue
            day = path.stem
            if (not start or day >= start.isoformat()) and (not end or day <= end.isoformat()):
                yield day


def _matches(row, groups):
    values = [str(v).casefold() for k, v in row.items()
              if k not in ('date', 'url', 'decision_time') and type(v) in (str, int, float)
              and not str(v).lower().startswith(('http://', 'https://'))]
    return all(any(term in value for term in group for value in values) for group in groups)


def search(root, *, sources=None, start=None, end=None, groups=(), limit=20):
    """Return newest raw records, total matches, verified receipt count and read errors.

    Bounds are inclusive ISO dates. Each group contains alternative literal substrings;
    all groups must match the same record. Missing receipts contribute no coverage.
    """
    root = Path(root).absolute()
    start, end = _bound(start), _bound(end)
    if start and end and start > end:
        raise ValueError('start must not follow end')
    if type(limit) is not int or limit < 0:
        raise ValueError('limit must be a nonnegative integer')
    selected = history_download.SOURCES if sources is None else sources
    if isinstance(selected, str):
        selected = (selected,)
    selected = sorted(set(selected))
    if any(source not in history_download.SOURCES for source in selected):
        raise ValueError('unknown history source')
    groups = tuple((group.casefold(),) if isinstance(group, str) else
                   tuple(term.casefold() for term in group) for group in groups)
    candidates, errors, rows = [], [], []
    for source in selected:
        folder = root / 'data' / 'history-v1' / source
        try:
            candidates.extend((day, source) for day in _dates(folder, start, end))
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append(f'{source}: {exc}')
    days = matched = 0
    for day, source in sorted(candidates, key=lambda item: item[0], reverse=True):
        try:
            doc = history_download.read_day(root, source, day)
            records, scope, url = doc['records'], doc['scope'], doc['url']
            if not isinstance(records, list) or not all(isinstance(r, dict) and r.get('date') == day for r in records):
                raise ValueError('invalid history records')
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            errors.append(f'{source} {day}: {exc}')
            continue
        days += 1
        for record in records:
            if groups and not _matches(record, groups):
                continue
            matched += 1
            if len(rows) < limit:
                rows.append(dict(source=source, date=day, url=record.get('url') or url,
                                 scope=scope, record=record))
    return dict(rows=rows, matched=matched, days=days, errors=errors)

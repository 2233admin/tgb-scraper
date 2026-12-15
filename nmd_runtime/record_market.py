"""Offline records from an explicit local k-atana checkout. No PIT time inference."""
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path
from threading import Timer

DATASETS = ('coinglass_replay', 'macro_global', 'commodities', 'ashare', 'usshare', 'crossmarket')
_REPLAY = Path('crypto/_manifest/coinglass-replay-20261208')
_PINS = (
    ('receipt.json', '177b4b6a7383fbabed9ccd81b7ac909499641720c2661fed48e944c7ead31e5e'),
    ('delta-20261208T1000Z.json', '8f9c66ba6e1d00b0cfd0e8d85fa533f9fa0a270d01469592e1bc54030673c359'),
    ('delta-20261208T1200Z.json', '0131af366c7cff80df2b41194e5f439aa0536c47bae41bc7c4c80e7734e64954'),
)
_CATEGORIES = 'forex bond_futures options futures etf_sz bond other etf_sh etf'.split()


def _local(path):
    path = path.absolute()
    if any(c in path.as_posix() for c in '*?[]') or path.as_posix().startswith('//'):
        raise ValueError('expected literal local path')
    for part in (*reversed(path.parents), path):
        if part.is_symlink() or part.is_junction():
            raise ValueError('linked paths not permitted')
    return path


def _checked(root, name, pin):
    path = _local(root / name)
    with path.open('rb') as source:
        raw = source.read(1024 * 1024 + 1)
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError(f'digest mismatch: {name}')
    return raw


def _replay(root, folder, selector):
    directory = folder / _REPLAY
    previous = None
    for name, pin in _PINS:
        manifest = json.loads(_checked(directory, name, pin))
        if manifest.get('base_sha256') != previous:
            raise ValueError('broken replay chain')
        previous = manifest['sha256']
        if name == 'receipt.json' and selector and selector not in manifest['series']:
            raise ValueError(f'unknown replay series: {selector}')
        changes = manifest.get('revised_anchor_no_advance', {})
        tags = sorted(manifest['series'].keys() | changes.keys()) if not selector else [selector]
        payload = manifest['payload']
        body = json.loads(gzip.decompress(_checked(directory, payload, previous)))
        for tag in tags:
            change = changes.get(tag)
            if not change and tag not in body:
                continue
            relative = directory.relative_to(root)
            origin = (relative / (name if change else payload)).as_posix()
            provenance = dict(origin=origin, receipt=(relative / name).as_posix(), receipt_sha256=pin,
                              payload_sha256=previous, archived_at=manifest['archived_at'],
                              state='unresolved_revision' if change else 'captured',
                              series_metadata=change or manifest['series'][tag])
            for n, row in enumerate([change['returned_anchor']] if change else body[tag]):
                stamp = row.get('time', row.get('timestamp'))
                day = datetime.fromtimestamp(stamp / 1000, UTC).date().isoformat()
                yield f'{tag}:{name}:{n}', day, tag, {**row, **provenance}


def _files(dataset, root, selector):
    if not selector or not re.fullmatch(r'[A-Za-z0-9^=#_-][A-Za-z0-9^=#_.-]{0,99}', selector) or selector.endswith('.'):
        raise ValueError('exact dataset stem or symbol required')
    if dataset == 'ashare':
        if not selector.endswith('_pit'):
            raise ValueError('expected an A-share *_pit dataset stem')
        return [_local(root / 'Ashare/pit' / (selector + '.parquet'))]
    if dataset == 'crossmarket':
        base = root / 'CrossMarket/tdx_ds/lday'
        candidates = [_local(base / category / (selector + '.parquet')) for category in _CATEGORIES]
        files = [path for path in candidates if path.is_file()]
    else:
        market = 'USshare' if dataset == 'usshare' else dataset
        folder = _local(root / market / 'pit/daily_bar_pit/source=yahoo_chart' / ('symbol=' + selector))
        files = sorted(_local(path) for path in folder.glob('part-*.parquet'))
    if not files:
        raise FileNotFoundError(f'no {dataset} input for {selector}')
    return files


def parquet_rows(root, path, columns):
    """Read one domain-selected file, projecting only named columns that exist."""
    path = Path(path)
    if '..' in path.parts or not path.is_absolute() or path.suffix != '.parquet':
        raise ValueError('expected absolute literal parquet file')
    path.relative_to(_local(Path(root)))
    path = _local(path)
    columns = tuple(columns)
    if not columns or not all(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', c) for c in columns):
        raise ValueError('expected literal column names')
    exe = shutil.which('duckdb')
    if not exe:
        raise OSError('market parquet requires the local duckdb CLI on PATH')
    literal = path.as_posix().replace("'", "''")
    projection = '|'.join(columns)
    sql = ("SET autoinstall_known_extensions=false; SET autoload_known_extensions=false; "
           "SET threads=1; SET temp_directory=''; "
           f"SELECT COLUMNS('^({projection})$') FROM read_parquet('{literal}', hive_partitioning=false)")
    args = [exe, '-init', os.devnull, '-batch', '-jsonlines', ':memory:', '-c', sql]
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        deadline = Timer(120, proc.kill)
        deadline.daemon = True
        deadline.start()
        try:
            for n, line in enumerate(iter(lambda: proc.stdout.readline(4 * 1024 * 1024 + 1), b'')):
                if len(line) > 4 * 1024 * 1024:
                    raise ValueError(f'projected parquet row exceeds 4 MiB: {path.name}')
                yield n, json.loads(line)
            if proc.wait():
                raise OSError(f'DuckDB could not read {path.name} within the 120s read budget')
        finally:
            deadline.cancel()
            if proc.poll() is None:
                proc.kill()


def rows(dataset, root, selector=None):
    """Yield (version-specific key, event day, label, source fields + provenance)."""
    if dataset not in DATASETS:
        raise ValueError(f'unknown market dataset: {dataset}')
    text = os.fspath(root)
    if not text or '://' in text or text.replace('\\', '/').startswith('//') or '..' in Path(text).parts:
        raise ValueError('explicit local checkout required')
    root = _local(Path(text))
    folder = _local(root / 'DATA')
    if not folder.is_dir():
        folder = _local(root / 'data')
    if dataset == 'coinglass_replay':
        yield from _replay(root, folder, selector)
        return
    for path in _files(dataset, folder, selector):
        origin = path.relative_to(root).as_posix()
        columns = ('symbol source_symbol source factor factor_group label market event_time available_at '
                   'source_updated_at trade_date date open high low close adjusted_close amount volume '
                   'currency exchange prefix value indicator series unit').split()
        for n, row in parquet_rows(root, path, columns):
            stamp = row.get('trade_date') or row.get('date') or row.get('event_time')
            day = date.fromisoformat(str(stamp)[:10]).isoformat() if stamp else ''
            yield f'{origin}:{n}', day, str(row.get('symbol') or selector), {**row, 'origin': origin}

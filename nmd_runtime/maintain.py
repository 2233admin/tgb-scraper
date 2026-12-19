"""Data maintenance for data/pipeline.sqlite3: status / prune / vacuum.

Usage (from repo root): python -m nmd_runtime.maintain <command> [options]
"""
import argparse
import sqlite3
import time
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parent.parent / 'data/pipeline.sqlite3'


def _size(db_path):
    try:
        return db_path.stat().st_size
    except OSError:
        return 0


def status(db_path):
    db = sqlite3.connect(db_path)
    db.execute('PRAGMA query_only=1')
    try:
        out = {}
        out['size_gb'] = round(_size(db_path) / 1e9, 2)
        out['pipeline_row'] = db.execute('SELECT count(*) FROM pipeline_row').fetchone()[0]
        out['text_store'] = db.execute('SELECT count(*) FROM text_store').fetchone()[0]
        out['rows_per_text'] = round(out['pipeline_row'] / max(out['text_store'], 1), 1)
        out['status_counts'] = dict(db.execute(
            'SELECT status, count(*) FROM pipeline_row GROUP BY status ORDER BY count(*) DESC').fetchall())
        now_us = time.time_ns() // 1000
        out['oldest_rel_posting_days'] = round(
            (now_us - db.execute('SELECT min(observed_us) FROM rel_shingle').fetchone()[0]) / 86400 / 1e6, 1)
        out['newest_rel_posting_days'] = round(
            (now_us - db.execute('SELECT max(observed_us) FROM rel_shingle').fetchone()[0]) / 86400 / 1e6, 1)
        for table in ('rel_shingle', 'rel_code', 'rel_entity', 'rel_obs', 'observation', 'ingest_receipt'):
            out[table] = db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
        return out
    finally:
        db.close()


def prune(db_path, *, days=7, dry_run=False):
    sys_path = Path(__file__).resolve().parent.parent
    import sys
    if str(sys_path) not in sys.path:
        sys.path.insert(0, str(sys_path))
    from nmd_runtime import related

    before_us = time.time_ns() // 1000 - days * 86400 * 1_000_000
    db = sqlite3.connect(db_path, timeout=60)
    try:
        if dry_run:
            counts = {}
            for table in ('rel_obs', 'rel_shingle', 'rel_code', 'rel_entity'):
                counts[table] = db.execute(f'SELECT count(*) FROM {table} WHERE observed_us < ?',
                                           (before_us,)).fetchone()[0]
            return {'dry_run': True, 'before_days': days, 'would_delete': counts}
        deleted = related.prune(db, before_us=before_us)
        return {'dry_run': False, 'before_days': days, 'deleted_postings': deleted}
    finally:
        db.close()


def vacuum(db_path):
    before = _size(db_path)
    db = sqlite3.connect(db_path, timeout=60)
    try:
        db.execute('VACUUM')
    finally:
        db.close()
    after = _size(db_path)
    return {'size_before_gb': round(before / 1e9, 2), 'size_after_gb': round(after / 1e9, 2)}


def main(argv=None):
    ap = argparse.ArgumentParser(prog='nmd_runtime.maintain', description=__doc__)
    ap.add_argument('--db', type=Path, default=DEFAULT_DB, help='database path (default: data/pipeline.sqlite3)')
    sub = ap.add_subparsers(dest='command', required=True)
    sub.add_parser('status', help='table counts, duplication ratio, rel-posting age spread')
    p_prune = sub.add_parser('prune', help='delete rel_* postings older than N days')
    p_prune.add_argument('--days', type=int, default=7)
    p_prune.add_argument('--dry-run', action='store_true')
    sub.add_parser('vacuum', help='rebuild the database file to reclaim space')
    args = ap.parse_args(argv)
    if args.command == 'status':
        result = status(args.db)
    elif args.command == 'prune':
        result = prune(args.db, days=args.days, dry_run=args.dry_run)
    else:
        result = vacuum(args.db)
    print(result)


if __name__ == '__main__':
    main()

"""Replay eval for pull_cn_news gate + source-health policies over production history.

Cases: every history_finishes row (production transcript), chronological per source.
Split: last 8 runs per source = held-out test; earlier runs = train.
Grader: deterministic programmatic simulation of each candidate policy.
Run: python eval_replay.py [db_path]
"""
import json
import sqlite3
import sys
from collections import defaultdict

DB = sys.argv[1] if len(sys.argv) > 1 else r'F:/projects/tgb-scraper/data/news-roll/cn-news-reference.sqlite'
TEST_TAIL = 8


def load():
    con = sqlite3.connect(f'file:{DB}?mode=ro', uri=True)
    rows = con.execute(
        "SELECT checked_at, source, counts_json, outcomes_json FROM history_finishes ORDER BY checked_at, source"
    ).fetchall()
    per_source = defaultdict(list)
    for ts, src, cj, oj in rows:
        c = json.loads(cj)
        o = json.loads(oj)
        per_source[src].append({
            'ts': ts, 'discovered': c.get('discovered', 0), 'verified': c.get('verified', 0),
            'writes': c.get('writes', 0), 'errors': o.get('errors', []),
        })
    return per_source


def gate_old(e):
    return bool(e['errors'] or not (0 < e['discovered'] == e['verified']))


def gate_new(e):
    return e['verified'] == 0


def simulate_health(seq, threshold, skip_runs):
    """Replay the source_health state machine. Returns (alarms, skipped, downs)."""
    streak = 0
    skip = 0
    alarms = skipped = downs = 0
    for e in seq:
        if skip > 0:
            skip -= 1
            skipped += 1
            continue
        if e['verified'] == 0:
            streak += 1
            alarms += 1
            if streak >= threshold:
                downs += 1
                skip = skip_runs
        else:
            streak = 0
    return alarms, skipped, downs


def main():
    per_source = load()
    print('sources:', {s: len(v) for s, v in per_source.items()})
    for name in ('train', 'test'):
        old_fails = new_fails = total = 0
        for src, seq in per_source.items():
            part = seq[:-TEST_TAIL] if name == 'train' else seq[-TEST_TAIL:]
            for e in part:
                total += 1
                old_fails += gate_old(e)
                new_fails += gate_new(e)
        print(f'{name}: runs={total} old_gate_fails={old_fails} new_gate_fails={new_fails}')

    print('\nhealth param scan (train choose, test held-out check):')
    print('threshold skip | train alarms skipped downs | test alarms skipped downs')
    for threshold in (2, 3, 4):
        for skip_runs in (1, 3, 5):
            tr = [simulate_health(seq[:-TEST_TAIL], threshold, skip_runs) for seq in per_source.values()]
            te = [simulate_health(seq[-TEST_TAIL:], threshold, skip_runs) for seq in per_source.values()]
            agg = lambda xs: tuple(sum(x[i] for x in xs) for i in range(3))
            print(f'{threshold} {skip_runs} | {agg(tr)} | {agg(te)}')

    print('\ninjected-fault detection (synthetic 6x zero-verified appended to each source):')
    for threshold in (2, 3, 4):
        delays = []
        for seq in per_source.values():
            base = seq[:-TEST_TAIL]
            faulty = base + [{'verified': 0, 'discovered': 10, 'errors': ['boom']}] * 6
            streak = 0
            delay = None
            for i, e in enumerate(faulty[len(base):], 1):
                streak += 1
                if streak >= threshold:
                    delay = i
                    break
            delays.append(delay)
        print(f'threshold={threshold} runs-to-down per source: {delays}')


if __name__ == '__main__':
    main()

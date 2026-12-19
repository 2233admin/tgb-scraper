# -*- coding: utf-8 -*-
"""数据获取层新鲜度报告（只读）：逐层打印行数与最新时间，人工/调度一眼看缺口。
用法: python acquisition_report.py   （在 tgb-scraper 根目录跑也可，路径都按绝对路径解析）
依赖 pyarrow 读 hot 板块；缺失时该段降级为只报 mtime。"""
import glob, json, os, sqlite3, sys, time
from collections import Counter

TGB = 'F:/projects/tgb-scraper'
WM = 'F:/projects/worldmonitor'
TODAY = time.strftime('%Y-%m-%d')


def stamp(p):
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(os.stat(p).st_mtime)) if os.path.exists(p) else 'MISSING'


def count_lines(p):
    if not os.path.exists(p):
        return 0
    with open(p, encoding='utf-8') as f:
        return sum(1 for line in f if line.strip())


def main():
    print(f'# 数据获取层新鲜度报告 {TODAY}')
    print()
    print('## 1. pull_cn_news 三源索引 (cn-news-reference.sqlite)')
    db = sqlite3.connect(f'{TGB}/data/news-roll/cn-news-reference.sqlite')
    for src, pub, n in db.execute('SELECT source, MAX(published_at), COUNT(*) FROM articles GROUP BY source'):
        print(f'- {src}: {n} 条, 最新发表 {pub}')
    db.close()
    print()
    print('## 2. sina 历史 (cn-news-history.jsonl, 每日 09:00 增量)')
    p = f'{WM}/data/cn-news-history.jsonl'
    dates = Counter()
    with open(p, encoding='utf-8') as f:
        for line in f:
            if line.strip():
                dates[str(json.loads(line).get('time', ''))[:10]] += 1
    print(f'- 共 {sum(dates.values())} 条, 文件 {stamp(p)}, 最新日期 {max(dates) if dates else "-"}')
    print()
    print('## 3. TDX jhzx 索引 (tdx-jhzx/*/index.jsonl, 每日 08:30)')
    total, last = 0, ''
    for p in glob.glob(f'{TGB}/data/news-roll/tdx-jhzx/*/index.jsonl'):
        with open(p, encoding='utf-8') as f:
            for line in f:
                if line.strip():
                    total += 1
                    d = str(json.loads(line).get('edition_date', ''))
                    if d > last:
                        last = d
    print(f'- 共 {total} 条, 最新版次 {last}')
    print()
    print('## 4. hot 板块 (data/hot/*/rows.parquet, 每日 08:00)')
    try:
        import pyarrow.parquet as pq
        have_pa = True
    except ImportError:
        have_pa = False
    for p in sorted(glob.glob(f'{TGB}/data/hot/*/rows.parquet')):
        board = os.path.basename(os.path.dirname(p))
        if have_pa:
            t = pq.read_table(p, columns=['created_at'])
            mx = str(max(t.column('created_at').to_pylist()))[:19] if t.num_rows else '-'
            print(f'- {board}: {t.num_rows} 行, 最新 {mx}, 文件 {stamp(p)}')
        else:
            print(f'- {board}: 文件 {stamp(p)} (无 pyarrow，只报 mtime)')
    print()
    print('## 5. clean-corpus (build_clean_corpus 产物)')
    p = f'{WM}/data/clean-corpus.jsonl'
    print(f'- {count_lines(p)} 行, 文件 {stamp(p)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())

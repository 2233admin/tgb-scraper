# -*- coding: utf-8 -*-
"""M1 数据普查扫描器：扫本地数据源store，输出 catalog.json（资产地图）。

每条资产：id/repo/kind/path/rows（可得时）/fields（首行键，可得时）/
observed_at（文件 mtime）/freshness_days/schedule（已知调度字符串或 null）/note。
可重跑刷新；无 pyarrow 时 hot 板块降级为 mtime+size。
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

ROOT = r'F:/projects'
TGB = os.path.join(ROOT, 'tgb-scraper')
WM = os.path.join(ROOT, 'worldmonitor')
NR = os.path.join(TGB, 'data', 'news-roll')
OUT = os.path.join(NR, 'catalog.json')


def stamp(path):
    st = os.stat(path)
    dt = datetime.fromtimestamp(st.st_mtime, timezone.utc)
    age = (datetime.now(timezone.utc) - dt).total_seconds() / 86400
    return dt.isoformat(timespec='seconds'), round(age, 2), st.st_size


def count_lines(path):
    n = 0
    with open(path, encoding='utf-8', errors='replace') as f:
        for _ in f:
            n += 1
    return n


def first_keys(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            if line.strip():
                return sorted(json.loads(line).keys())
    return []


def asset(aid, repo, kind, path, rows=None, fields=None, schedule=None, note=''):
    rec = {'id': aid, 'repo': repo, 'kind': kind, 'path': path, 'rows': rows,
           'fields': fields, 'schedule': schedule, 'note': note}
    if path and os.path.exists(path):
        obs, age, size = stamp(path)
        rec.update({'observed_at': obs, 'freshness_days': age, 'size_bytes': size})
    else:
        rec.update({'observed_at': None, 'freshness_days': None, 'size_bytes': None})
    return rec


def main():
    assets = []

    # --- tgb-scraper: 语料与标注资产 ---
    cc = os.path.join(WM, 'data', 'clean-corpus.jsonl')
    assets.append(asset('clean-corpus', 'worldmonitor', 'news_fulltext+title_index',
                        cc, count_lines(cc) if os.path.exists(cc) else None,
                        first_keys(cc) if os.path.exists(cc) else None,
                        'sina 每日09:00 增量(cn-news-daily); TDX 每日08:30(tdx-jhzx-daily)'))
    # TDX 标题索引总量
    tdx_root = os.path.join(NR, 'tdx-jhzx')
    tdx_rows, tdx_latest = 0, ''
    if os.path.isdir(tdx_root):
        for d in sorted(os.listdir(tdx_root)):
            p = os.path.join(tdx_root, d, 'index.jsonl')
            if os.path.exists(p):
                tdx_rows += count_lines(p)
                tdx_latest = max(tdx_latest, d)
    assets.append(asset('tdx-jhzx-index', 'tgb-scraper', 'news_title_index', tdx_root,
                        tdx_rows, None, '每日08:30 tdx-jhzx-daily',
                        f'最新版次目录 {tdx_latest}'))
    for name, kind, sched in [
        ('qa-llm', 'qa_generated', None),
        ('news-quality', 'quality_labels', None),
        ('calibration-minimax', 'review_verdicts', None),
        ('calibration-glm53', 'review_verdicts', None),
    ]:
        p = os.path.join(NR, f'{name}.jsonl')
        assets.append(asset(name, 'tgb-scraper', kind, p,
                            count_lines(p) if os.path.exists(p) else None,
                            first_keys(p) if os.path.exists(p) else None, sched,
                            '清洗已暂停(2026-12-19)，断点续跑' if name == 'qa-llm' else ''))
    # pull_cn_news 三源索引库
    sqlite_p = os.path.join(NR, 'cn-news-reference.sqlite')
    pull_info = ''
    if os.path.exists(sqlite_p):
        import sqlite3
        con = sqlite3.connect(sqlite_p)
        tabs = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        parts = []
        for t in tabs:
            try:
                c = con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                parts.append(f'{t}={c}')
            except Exception:
                pass
        con.close()
        pull_info = '; '.join(parts)
    assets.append(asset('pull-cn-news-index', 'tgb-scraper', 'news_index_db', sqlite_p,
                        None, None, '每6小时 pull_cn_news', pull_info))
    # hot 板块
    hot_root = os.path.join(TGB, 'data', 'hot')
    try:
        import pyarrow.parquet as pq
        have_pq = True
    except Exception:
        have_pq = False
    if os.path.isdir(hot_root):
        for d in sorted(os.listdir(hot_root)):
            p = os.path.join(hot_root, d, 'rows.parquet')
            if not os.path.exists(p):
                continue
            rows = None
            if have_pq:
                try:
                    rows = pq.ParquetFile(p).metadata.num_rows
                except Exception:
                    rows = None
            note = '' if have_pq else '无 pyarrow: 仅 mtime/size'
            if d == 'cn-eastmoney-kline':
                note += ' 无调度job(孤儿板块)'
            assets.append(asset(f'hot:{d}', 'tgb-scraper', 'hot_board', p, rows,
                                None, '每日08:00 hot-boards-daily', note))

    # --- worldmonitor: 聚合产物与历史 ---
    for rel, kind in [('public/data/aggregated.json', 'aggregate_snapshot'),
                      ('public/data/tgb-hot.json', 'hot_export'),
                      ('data/cn-news-history.jsonl', 'news_fulltext_history')]:
        p = os.path.join(WM, rel)
        rows = count_lines(p) if p.endswith('.jsonl') and os.path.exists(p) else None
        assets.append(asset(f'wm:{rel}', 'worldmonitor', kind, p, rows,
                            first_keys(p) if p.endswith('.jsonl') and os.path.exists(p) else None,
                            None, 'aggregate_sources.py 手动/调度重跑' if 'aggregated' in rel else ''))
    agg_py = os.path.join(WM, 'scripts', 'aggregate_sources.py')
    sections = []
    if os.path.exists(agg_py):
        src = open(agg_py, encoding='utf-8').read()
        import re
        sections = sorted(set(re.findall(r'def (fetch_\w+)', src)))
    assets.append(asset('wm:aggregate-sections', 'worldmonitor', 'source_registry', agg_py,
                        None, sections, None, f'fetch_* 函数 {len(sections)} 个'))

    # --- tdxcli-rs: 通达信 CLI 能力面 ---
    exe = os.path.join(ROOT, 'tdxcli-rs', 'target', 'release', 'tdx-cli.exe')
    cmds = []
    if os.path.exists(exe):
        try:
            out = subprocess.run([exe, '--help'], capture_output=True, text=True,
                                 timeout=15, encoding='utf-8', errors='replace').stdout
            cmds = [l.strip() for l in out.splitlines() if l.strip()]
        except Exception as e:
            cmds = [f'--help 失败: {e}']
    assets.append(asset('tdxcli-cli', 'tdxcli-rs', 'market_data_interface', exe,
                        None, cmds[:40], None,
                        'tdx-jhzx-daily 调用的就是此 exe 的 news 子命令面'))

    # --- k-atana: 仓库结构（交易系统） ---
    kat = os.path.join(ROOT, 'k-atana')
    kat_entries = sorted(os.listdir(kat))[:30] if os.path.isdir(kat) else []
    assets.append(asset('k-atana-repo', 'k-atana', 'trading_system', kat,
                        None, kat_entries, None,
                        '结构登记；账户/持仓/订单等运行时数据不在本地静态盘点内'))

    # --- RazorMind: 无同名目录，按本地 LLM 端点登记（待用户确认指代） ---
    assets.append(asset('razormind-llm-endpoint', 'RazorMind(口头名)', 'llm_access',
                        'http://127.0.0.1:3425/v1/models', None, None, None,
                        'F:/projects 无 razormind 同名目录(glob 实测 2026-12-19)；'
                        '存在 futureppo/* 与 opencode-go/* 模型，此条按端点登记待确认'))

    catalog = {'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
               'census': 'M1 数据普查 v1（扫描器 build_catalog.py 生成，可重跑刷新）',
               'assets': assets}
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(catalog, f, ensure_ascii=False, indent=1)
    print(f'catalog -> {OUT}')
    print(f'assets={len(assets)}')
    for a in assets:
        print(f"  {a['id']:28s} rows={a['rows']} fresh_days={a['freshness_days']}")
    return 0


if __name__ == '__main__':
    sys.exit(main())

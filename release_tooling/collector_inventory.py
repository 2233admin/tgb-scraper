"""Build the public collector catalog from checkout metadata, never collector imports."""
import argparse
import ast
import json
import re
from pathlib import Path

if __package__:
    from .public_boundary import PRIVATE
else:
    from public_boundary import PRIVATE

ROOT = Path(__file__).resolve().parents[1]
EXTERNAL = 'external-prerequisite'
HELD = 'not-cleared'


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', value):
        raise ValueError('Unsafe catalog identifier')
    return value


def extra_rows(expr, watch):
    """Project only id and kind; the checkout currently uses three id templates."""
    if isinstance(expr, ast.List):
        for node in expr.elts:
            fields = dict(zip((ast.literal_eval(k) for k in node.keys), node.values))
            yield ast.literal_eval(fields['id']), ast.literal_eval(fields['kind'])
        return
    if not isinstance(expr, ast.ListComp):
        raise ValueError('Review new EXTRA expression')
    gen, = expr.generators
    if gen.ifs or gen.is_async:
        raise ValueError('Review new EXTRA filter')
    fields = dict(zip((ast.literal_eval(k) for k in expr.elt.keys), expr.elt.values))
    kind = ast.literal_eval(fields['kind'])
    pattern = ast.unparse(fields['id'])
    if pattern == "f'x-{u.lower()}'" and ast.unparse(gen.iter) == 'X_WATCH':
        yield from (('x-' + u.lower(), kind) for u in watch)
    elif pattern in ('n', "f'oc-{n}'") and isinstance(gen.iter, ast.List):
        for name, _ in ast.literal_eval(gen.iter):
            yield (name if pattern == 'n' else 'oc-' + name), kind
    else:
        raise ValueError('Review new EXTRA id template')


def news_metadata(root):
    extras = {}
    watch = []
    skip = None
    constants_path = root / 'newsroom' / 'news_constants.py'
    source_path = constants_path if constants_path.is_file() else root / 'news.py'
    for stmt in ast.parse(source_path.read_bytes()).body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
        elif isinstance(stmt, ast.AugAssign) and isinstance(stmt.op, ast.Add):
            target = stmt.target
        else:
            continue
        if not isinstance(target, ast.Name):
            continue
        if target.id == 'SKIP':
            skip = ast.literal_eval(stmt.value)
        if target.id == 'X_WATCH':
            watch = ast.literal_eval(stmt.value)
        if target.id == 'EXTRA':
            for key, kind in extra_rows(stmt.value, watch):
                if key in extras:
                    raise ValueError('Duplicate EXTRA id')
                extras[key] = kind
    if not extras or skip is None:
        raise ValueError('Missing news registry')
    return extras, skip


# Reviewed source filenames, not a recursive walk of operator data or scratch trees.
TOOLS = '''news news_and_market_data hot_crawler market_data openalice_feeds openalice_hot_bars
sec_filing sec_archive backfill_cninfo backfill_news_deep backfill_official_2026 gelonghui_backfill
worker run4 scrape browser_fetch cookie_pump xhs_index xhs_search dy_index dy_search social_index
social_backtest hunt expand heat holdings_clean national_team market_links relay_news cctv_news
wikinews_archive cninfo_pdf cninfo_evidence cn_news_history cn_news_status flash_filing flash_followup
flash_source_lookup wait_first_jin10_filing weather_index market_body_cache local_news_search
local_search_archives news_debug news_list_coverage source_maintenance news_decision news_alignment
news_edition news_organization news_temporal news_material finance_history_read finance_rights_queue
training_coverage training_release prepare rotation_report corpus_report verify status gen_sources
balance split find_future label_news purge_empty span pdf_urls sample dead names cursor purge_dead
dedup pdf_text record_freeze requirement_ledger feed_pit acquisition_cache opencli_run'''.split()


def build_inventory(root=ROOT):
    root = Path(root)
    def load(name):
        return json.loads((root/name).read_bytes())

    markets = {}
    for market, groups in load('catalog/classification.json')['markets'].items():
        if market not in ('china', 'global', 'unscoped'):
            raise ValueError('Unknown catalog market')
        for group, keys in groups.items():
            for key in keys:
                markets[group, key] = market
    rows = {}
    def add(group, key, kind, deps, status, market=None):
        if PRIVATE.search(key.encode()) or PRIVATE.search(kind.encode()):
            return
        if (group, key) in rows:
            raise ValueError('Duplicate catalog entry')
        key = identifier(key)
        rows[group, key] = dict(group=group, id=key, name=key.replace('-', ' ').replace('_', ' '),
                                market=market or markets.get((group, key), 'unknown'),
                                adapter_kind=identifier(kind), dependencies=deps, status=status)

    extra, skip = news_metadata(root)
    news = {}
    for source in load('sources.json')['sources']:
        key = source['id']
        if key in news:
            raise ValueError('Duplicate news id')
        news[key] = (source['kind'], source['config'].get('via') == 'opencli')
    news.update({key: (kind, False) for key, kind in extra.items()})
    for key, (kind, via_cli) in news.items():
        dep = ('OpenCLI' if via_cli or kind == 'opencli' else 'browser session' if kind.startswith('cdp_')
               else 'provider access')
        add('news', key, kind, [dep], HELD if kind in skip else EXTERNAL)
    for job in load('crawlers.json')['jobs']:
        add('hot', job['id'], 'opencli', ['OpenCLI', 'provider access'], EXTERNAL)

    tree = ast.parse((root/'history'/'sources.py').read_bytes())
    registry, = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'registry']
    mapping, = [n.value for n in registry.body if isinstance(n, ast.Return)]
    for key in mapping.keys:
        add('history', ast.literal_eval(key), 'dated-reference', ['history runtime', 'provider access'], HELD)

    for package, market in [('data-cn', 'china'), ('data-global', 'global')]:
        src = root/'rust-data'/package/'src'
        if not (src/'main.rs').is_file():
            raise ValueError('Missing Rust collector')
        add('binary', package, 'rust', ['Rust toolchain', 'provider access'], EXTERNAL, market)
        ids = [key for path in src.glob('*/mod.rs') for key in
               re.findall(r'^\s*id:\s*"([^"]+)"', path.read_text(encoding='utf-8'), re.M)]
        if not ids:
            raise ValueError('Missing Rust dataset declarations')
        for key in ids:
            add('rust', key, package, ['Rust toolchain', 'provider access'], EXTERNAL, market)

    names = set(TOOLS)
    for pattern in ('tdx_news_*.py',):
        names.update(p.stem for p in root.glob(pattern))
    names.update('history_'+p.stem for p in (root/'history').glob('*.py') if p.stem != '__init__')
    names.update('jin10_'+p.stem for p in (root/'jin10').glob('*.py') if p.stem != '__init__')
    names.update('backfill_'+p.stem for p in (root/'backfill').glob('*.py') if p.stem != '__init__')
    names.update('hot_'+p.stem for p in (root/'hot').glob('*.py') if p.stem != '__init__')
    for key in sorted(names):
        located = any((directory/(key+'.py')).is_file() for directory in (root, root/'nmd_runtime'))
        if not located and key.startswith('history_'):
            located = (root/'history'/(key[len('history_'):] + '.py')).is_file()
        if not located and key.startswith('jin10_'):
            located = (root/'jin10'/(key[len('jin10_'):] + '.py')).is_file()
        if not located and key.startswith('news_'):
            located = (root/'newsroom'/(key[len('news_'):] + '.py')).is_file()
        if not located and key.startswith('backfill_'):
            located = (root/'backfill'/(key[len('backfill_'):] + '.py')).is_file()
        if not located and key.startswith('hot_'):
            located = (root/'hot'/(key[len('hot_'):] + '.py')).is_file()
        if not located and key.startswith('social_'):
            located = (root/'social'/(key[len('social_'):] + '.py')).is_file()
        if not located and key.startswith(('xhs_', 'dy_')):
            located = (root/'social'/(key + '.py')).is_file()
        if not located and key.startswith('flash_'):
            located = (root/'flash'/(key[len('flash_'):] + '.py')).is_file()
        if not located and key.startswith('sec_'):
            located = (root/'sec'/(key[len('sec_'):] + '.py')).is_file()
        if not located and key.startswith('pdf_'):
            located = (root/'pdfx'/(key[len('pdf_'):] + '.py')).is_file()
        if not located and key.startswith('tdx_news_'):
            located = (root/'tdx'/('resume.py' if key == 'tdx_news_continue' else key[len('tdx_news_'):] + '.py')).is_file()
        if not located and key.startswith('cn_news_'):
            located = (root/'cnnews'/(key[len('cn_news_'):] + '.py')).is_file()
        if not located and key.startswith('cninfo_'):
            located = (root/'cninfo'/(key[len('cninfo_'):] + '.py')).is_file()
        if not located and key.startswith('openalice_'):
            located = (root/'openalice'/(key[len('openalice_'):] + '.py')).is_file()
        if not located and key.startswith('finance_'):
            located = (root/'finance'/(key[len('finance_'):] + '.py')).is_file()
        if not located and key.startswith('training_'):
            located = (root/'training'/(key[len('training_'):] + '.py')).is_file()
        if not located:
            continue
        deps, status, market = ['Python runtime'], HELD, None
        if key.startswith('openalice_'):
            deps, status = ['optional OpenAlice checkout'], EXTERNAL
        elif key in ('sec_filing', 'sec_archive'):
            deps, status, market = ['SEC access identity'], EXTERNAL, 'global'
        elif key == 'gen_sources':
            deps, status = ['Python collector dependencies'], 'ready'
        add('python', key, 'python', deps, status, market)
    feeds = ast.parse((root/'nmd_runtime/openalice_feeds.py').read_bytes())
    blobs, = [stmt.value for stmt in feeds.body if isinstance(stmt, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == 'BLOBS' for t in stmt.targets)]
    for key in blobs.keys:
        add('openalice', ast.literal_eval(key), 'stdio', ['pinned OpenAlice feed', 'Node runtime'], EXTERNAL)
    for path in (root/'opencli-adapters').glob('*/*.js'):
        add('opencli-adapter', path.parent.name+'-'+path.stem, 'javascript', ['OpenCLI'], EXTERNAL)
    for p in (*root.glob('*.ps1'), *(root/'scripts').glob('*.ps1')):
        add('scheduler', p.stem, 'powershell', ['PowerShell', 'local operator configuration'], HELD)
    for key, kind in [('pull_cn_news', 'python'), ('dy_search_kaze', 'javascript')]:
        candidates = ('data/news-roll/pull_cn_news.py',) if kind == 'python' else ('scripts/dy_search_kaze.cjs', 'dy_search_kaze.cjs')
        if any((root/path).is_file() for path in candidates):
            add('standalone', key, kind, ['local operator configuration'], HELD)
    return {'schema_version': 1, 'coverage': [
        'Rows are registrations, adapter implementations or ancillary tools, not distinct providers.',
        'Active root checkout only; legacy mirrors, tests, private schedules, data and vendor trees excluded.',
        'Ready describes source tooling only. External prerequisites are not verified. Not cleared includes skipped and unreviewed code.',
        'Registration does not establish availability, complete history, full text or redistribution rights.'
    ], 'entries': [rows[k] for k in sorted(rows)]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args(argv)
    payload = (json.dumps(build_inventory(), ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    if args.check:
        if not args.output.is_file() or args.output.read_bytes() != payload:
            parser.exit(1, 'Collector catalog missing or stale\n')
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(payload)
    print(args.output)


if __name__ == '__main__':
    main()

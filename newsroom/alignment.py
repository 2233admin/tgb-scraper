"""Read-time alignment of archived evidence, not a canonical event or a vote on truth."""
import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from newsroom.organization import _connect


SENTENCE = re.compile(r'[^。！？；;\n]+[。！？；;]?')
NUMBER = re.compile(r'(?<![\d.,])(?P<num>[-+]?\d+(?:\.\d+)?)\s*(?P<unit>亿元|万元|元|[%％])')
QUALIFIERS = {'拟议': r'拟|计划|提议', '传闻': r'据传|网传|未证实|网络纪要',
              '尚未或否认': r'尚未|未完成|否认|并未', '条件或预计': r'预计|有望|若|假设',
              '承诺': r'承诺', '终止': r'终止|撤回'}
SECTION = re.compile(r'(?m)(?=^[ \t]*(?:◇|(?:市场热点|机会前瞻|大涨分析)\s*·|市场挖掘及传言补充|风险提示[：:]))')
SCALE = {'元': 1, '万元': 10_000, '亿元': 100_000_000, '%': 1, '％': 1}


def _clock(value):
    if not isinstance(value, str):
        raise ValueError('时间必须带时区')
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError('时间必须带时区')
    return dt.astimezone(timezone.utc)


def _qualifiers(text):
    return [label for label, pattern in QUALIFIERS.items() if re.search(pattern, text)]


def _amount(quote, match):
    left = re.split('[，,；;。]', quote[:match.start()])[-1]
    right = re.split('[，,；;。]', quote[match.end():])[0]
    unit = match['unit']
    if unit in ('%', '％'):
        role = '股权比例' if re.match(r'\s*(?:的)?股权', right) else None
    elif '承诺' in quote and re.search(r'净利润(?:总额|合计)?(?:不低于|不少于|至少|达到|为)?\s*$', left):
        role = '承诺净利润'
    elif re.search(r'(?:合计作价|交易对价|交易作价|拟作价|收购价款)(?:合计|为)?\s*$', left) or (
            re.match(r'\s*(?:收购|取得)', right) and re.search(r'拟|出资|以', left)):
        role = '交易对价'
    else:
        role = None
    if not role:
        return None
    value = format(Decimal(match['num']) * SCALE[unit], 'f')
    if '.' in value:
        value = value.rstrip('0').rstrip('.')
    comparison = re.search(r'(不低于|不少于|至少|不超过|最多|约)\s*$', left)
    return role, value, '%' if unit in ('%', '％') else '元', comparison[1] if comparison else None


def _passages(fields, terms):
    def matches(text):
        return all(t in text.casefold() for t in terms)

    anchors = matches(fields.get('title') or '')
    out = []
    for field, text in fields.items():
        if not text or (field == 'text' and text == fields.get('title')):
            continue
        previous = False
        for match in SENTENCE.finditer(text):
            quote = match[0].strip()
            direct = matches(quote)
            linked = previous and re.match(r'(?:标的公司|原股东|本次交易|本次收购)', quote)
            # A headline may supply the subject of a short item. Do not borrow it across a roundup.
            if direct or linked or (anchors and match.start() == 0 and len(text) <= 1000):
                out.append(dict(field=field, quote=quote, qualifiers=_qualifiers(quote)))
            previous = bool(direct or linked or (anchors and match.start() == 0 and len(text) <= 1000))
    return out


def _cached(path, terms, cutoff):
    # Each condition is a bound literal substring; terms cannot introduce SQL patterns.
    clauses = ['(instr(lower(v.title), ?) OR instr(lower(v.text), ?))'] * len(terms)
    sql = '''SELECT v.version_id,v.source,v.article_key,v.title,v.text,v.material,
               o.ordinal,o.observed_at,o.metadata,b.batch_id,b.stage,b.captured_at
             FROM news_article_versions v JOIN news_occurrences o USING(version_id)
             JOIN news_organized_batches b USING(batch_id) WHERE ''' + ' AND '.join(clauses) + '''
             AND b.captured_at <= ? ORDER BY b.captured_at,b.batch_id,o.ordinal'''
    versions = {}
    with _connect(path, 'ro') as db:
        for row in db.execute(sql, [v for t in terms for v in (t,t)] + [cutoff.isoformat(timespec='microseconds')]):
            if row['observed_at'] and _clock(row['observed_at']) > cutoff:
                continue
            vid = row['version_id']
            if vid in versions:
                versions[vid]['sightings'] += 1
                continue
            passages = _passages({k:row[k] for k in ('title','text')}, terms)
            if not passages:
                continue
            meta = json.loads(row['metadata'])
            versions[vid] = {k:row[k] for k in ('source','article_key','version_id','title','material','stage')} | {
                k:meta.get(k) for k in ('url','credit','issuer','published_at','published_at_precision')} | dict(
                available_at=row['captured_at'], sightings=1, passages=passages,
                verification='来源记录，未独立核验', locator=dict(batch_id=row['batch_id'],ordinal=row['ordinal']))
    return versions


def note_sections(raw):
    # A table of contents is evidence about structure, not a second copy of each claim.
    marker = re.search(r'本期速览[ \t]*\r?\n(?=\s*1[.、]\s*)', raw)
    prefix = raw[:marker.start()] if marker else raw
    parent = None
    for block in SECTION.split(prefix):
        block = block.strip()
        if block:
            line = block.splitlines()[0]
            if re.match(r'(?:市场热点|机会前瞻|大涨分析)\s*·|市场挖掘及传言补充', line):
                parent = line
                yield '栏目标题', line, block
            elif line.startswith(('特别提示','风险提示','◇注：')):
                yield '免责声明', line.split('：')[0], block
            else:
                label = re.split(r'[：:\n]', block.lstrip('◇'), maxsplit=1)[0]
                yield '题材摘录', f'{parent} / {label}' if parent else label, block
    if not marker:
        return
    lines = raw[marker.end():].splitlines(keepends=True)
    titles = []
    while lines:
        hit = re.fullmatch(r'\s*\d+[.、]\s*(.+?)\s*', lines[0])
        if not hit:
            break
        titles.append(hit[1]); lines.pop(0)
    label, section = None, []
    for line in lines:
        if line.strip() in titles:
            if section:
                yield '作者观点', label or '未定位章节', ''.join(section).strip()
            label, section = line.strip(), []
        section.append(line)
    if section:
        yield '作者观点', label or '未定位章节', ''.join(section).strip()


def _screen_links(rows):
    """Suggest earlier rows on one screen; never use a suggestion as an identity key."""
    def compact(s):
        return re.sub(r'[^\w]', '', s).replace('10年','十年').replace('已变得','变得')

    def grams(s):
        return {s[i:i+4] for i in range(len(s)-3)}

    result = [[] for _ in rows]
    for i, row in enumerate(rows):
        headline = row['headline']; lead, _, words = headline.partition('：')
        for j in range(i+1, len(rows)):
            other = rows[j]; lead2, _, words2 = other['headline'].partition('：')
            if row['display_time_raw'][:5] < other['display_time_raw'][:5]:
                continue
            reason = None
            if ('REFILE' in ' '.join(row.get('visible_badges', ())).upper()
                    and len(grams(compact(headline)) & grams(compact(other['headline']))) >= 3):
                reason = '重发标记及相同标题片段，原稿待核'
            if (len(lead)>=2 and lead[-2:]==lead2[-2:] and words and words2
                    and len(grams(compact(words)) & grams(compact(words2))) >= 5):
                reason = '讲话人及引语相似，是否同一发言待核'
            if reason:
                result[i].append(dict(other_row_1=j+1, reason=reason))
                result[j].append(dict(other_row_1=i+1, reason=reason))
    return result


def _notes(paths, terms, cutoff):
    versions = {}
    for path in dict.fromkeys(map(Path, paths)):
        note = json.loads(path.read_text(encoding='utf-8-sig'))
        raw = note.get('original')
        input_type = note.get('input_type')
        if input_type not in ('user_paste','screen_transcription') or not isinstance(raw, str):
            raise ValueError(f'{path.name}: 不是带接收回执的粘贴原文')
        digest = hashlib.sha256(raw.encode()).hexdigest()
        if digest != note.get('sha256_utf8'):
            raise ValueError(f'{path.name}: 原文摘要不符')
        at = _clock(note.get('ingested_at') or note.get('chat_received_at'))
        if at > cutoff:
            continue
        if input_type == 'screen_transcription':
            blocks = [('截图标题', r['headline'], r['headline']) for r in note['rows']]
            if raw != '\n'.join(r['display_time_raw']+' '+r['headline'] for r in note['rows']):
                raise ValueError(f'{path.name}: 转录行与原转录不一致')
            links = _screen_links(note['rows'])
        else:
            blocks = note_sections(raw)
        for i, (kind, label, block) in enumerate(blocks):
            passages = _passages({'original':block}, terms)
            if kind == '题材摘录' and ' / ' in label:
                context = label.split(' / ',1)[0].casefold()
                remaining = [t for t in terms if t not in context]
                if len(remaining) < len(terms):
                    passages = _passages({'original':block}, remaining)
            if kind == '作者观点' and all(t in label.casefold() for t in terms):
                passages = [dict(field='original', quote=m[0].strip(), qualifiers=_qualifiers(m[0]))
                            for m in SENTENCE.finditer(block) if m[0].strip()]
            if not passages:
                continue
            sig = json.dumps([input_type,kind,label,block,note.get('publisher'),note.get('original_url')],ensure_ascii=False)
            vid = 'section:'+hashlib.sha256(sig.encode()).hexdigest()
            loc = dict(file=str(path),sha256=digest,section=i)
            if input_type == 'screen_transcription':
                loc.update(image=note['image'], display_time_raw=note['rows'][i]['display_time_raw'],
                           visible_badges=note['rows'][i].get('visible_badges', []), candidate_relations=links[i])
                vid += f':{digest}:{i}'  # A second on-screen line is not an identical observation.
            stamp = at.isoformat(timespec='microseconds')
            occurrence = dict(available_at=stamp,locator=loc)
            if vid in versions:
                v = versions[vid]; v['observations'].append(occurrence); v['sightings'] += 1
                if stamp < v['available_at']:
                    v.update(available_at=stamp,locator=loc)
                continue
            versions[vid] = dict(source=input_type,version_id=vid,article_key=vid,stage='user_input',
                                 title=label,material=kind,url=note.get('original_url'),
                                 credit=note.get('publisher'),issuer=None,published_at=note.get('source_published_at'),
                                 available_at=stamp,sightings=1,passages=passages,observations=[occurrence],
                                 verification='用户提交，未独立核验',locator=loc)
    return versions


def align(path, terms, as_of=None, notes=()):
    terms = list(dict.fromkeys(t.strip().lower() for t in terms))
    if not terms or '' in terms or len(terms)>12:
        raise ValueError('请指定 1 至 12 个非空查询词')
    cutoff = _clock(as_of) if as_of is not None else datetime.now(timezone.utc)
    versions = _cached(path, terms, cutoff) | _notes(notes, terms, cutoff)
    groups = {}
    for v in versions.values():
        for p in v['passages']:
            for match in NUMBER.finditer(p['quote']):
                key = _amount(p['quote'], match)
                if key:
                    role,value,unit,comparison = key
                    evidence = groups.setdefault(key,dict(role=role,value=value,unit=unit,comparison=comparison,evidence=[]))['evidence']
                    evidence.append(dict(version_id=v['version_id'],raw=match[0],**p))
    return dict(rule='literal-evidence/1',terms=terms,as_of=cutoff.isoformat(timespec='microseconds'),
                versions=sorted(versions.values(), key=lambda r:(r['available_at'],r['version_id'])),
                quantities=list(groups.values()))

# -*- coding: utf-8 -*-
"""QA 终验前置工具：skip 桩识别/echo 查重 + 双审 verdict 合并分析。
用法: python finalize_qa.py [qa-llm.jsonl 路径]
只读，不改语料；双审文件缺失时自动降为单腿报告。"""
import json, os, sys
from collections import Counter

BASE = os.path.dirname(os.path.abspath(__file__)) + os.sep
GOLD_MISMATCH = {'qa-llm-5289425', 'qa-llm-5289533', 'qa-llm-5289563'}
GOLD_OK = {'qa-llm-5289538'}  # grok 误杀例，人工判定 consistent


def scan_stubs(path):
    c = Counter()
    seen = set()
    dups, echoes, malformed = [], [], []
    with open(path, encoding='utf-8') as f:
        for line in f:
            r = json.loads(line)
            if str(r.get('skip')).lower() == 'true':
                c['skip'] += 1
                continue
            qid = r.get('qa_id')
            if not qid or not r.get('question_title') or not r.get('answer'):
                c['malformed'] += 1
                malformed.append(r.get('source_id'))
                continue
            c['normal'] += 1
            if qid in seen:
                dups.append(qid)
            seen.add(qid)
            if r['question_title'].strip() == r['answer'].strip():
                echoes.append(qid)
    print(f'stubs: normal={c["normal"]} skip={c["skip"]} malformed={c["malformed"]} '
          f'dup_qa_id={len(dups)} echo={len(echoes)}')
    if malformed:
        print('  malformed source_ids (前5):', malformed[:5])
    if dups:
        print('  dup qa_id (前5):', dups[:5])
    if echoes:
        print('  echo qa_id (前5):', echoes[:5])
    return c


def load_verdicts(fn):
    out = {}
    p = BASE + fn
    if not os.path.exists(p):
        print(f'{fn}: MISSING')
        return out
    with open(p, encoding='utf-8') as f:
        for line in f:
            r = json.loads(line)
            qid = r.get('qa_id') or r.get('id')
            if qid:
                out[qid] = r.get('verdict')
    print(f'{fn}: {len(out)} rows, verdicts={dict(Counter(out.values()))}')
    return out


def merge():
    a = load_verdicts('calibration-minimax.jsonl')
    b = load_verdicts('calibration-glm53.jsonl')
    both = set(a) & set(b)
    if not both:
        print('merge: 双腿无交集（glm53 腿未产出足够行时跳过合并）')
        return a, b
    agree = sum(1 for i in both if a[i] == b[i])
    both_mm = sorted(i for i in both if a[i] == 'mismatch' and b[i] == 'mismatch')
    disagree = sorted(i for i in both if a[i] != b[i])
    print(f'merge: overlap={len(both)} agree={agree/len(both):.1%} '
          f'both_mismatch={len(both_mm)} disagree={len(disagree)}')
    print('  both_mismatch ids:', both_mm[:20])
    print('  disagree ids (前10):', disagree[:10])
    return a, b


def gold_check(a, b):
    for qid in sorted(GOLD_MISMATCH | GOLD_OK):
        print(f'  gold {qid}: minimax={a.get(qid)} glm53={b.get(qid)}')


if __name__ == '__main__':
    path = sys.argv[1] if len(sys.argv) > 1 else BASE + 'qa-llm.jsonl'
    scan_stubs(path)
    a, b = merge()
    print('gold check:')
    gold_check(a, b)

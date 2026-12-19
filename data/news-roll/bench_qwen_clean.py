# -*- coding: utf-8 -*-
"""Qwen4-35B-A3B 清洗竞速: 30 条分层样本(quality high/med/low 各10)分类一致率与延迟."""
import json, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from random import Random

BASE = 'F:/projects/tgb-scraper/data/news-roll/'
URL = 'http://127.0.0.1:3425/v1/chat/completions'
MODEL = 'futureppo/qwen4-35b-a3b'
SYS = '你是新闻数据清洗标注员。只能输出 JSON，不要解释。'
PROMPT = """判断下面新闻文本的质量等级，只输出 JSON：{"label":"high|medium|low","reason":"一句话理由"}

标准：
- high：信息完整，事实明确，有具体事件/数据，适合生成问答。
- medium：信息基本可用，但关键信息缺失或表述模糊。
- low：残缺截断、无关紧要、纯营销广告、无实质信息。

文本：@@TEXT@@"""

def load_sample(n=10):
    labels = {}
    with open(BASE + 'news-quality.jsonl', encoding='utf-8') as f:
        for line in f:
            r = json.loads(line)
            labels[r['source_id']] = r['label']
    by_label = {}
    with open(BASE + 'qa-llm.jsonl', encoding='utf-8') as f:
        for line in f:
            r = json.loads(line)
            lab = labels.get(r['source_id'])
            if lab and r.get('article_maintext') and r.get('qa_id'):
                by_label.setdefault(lab, []).append(r)
    rng = Random(42)
    out = []
    for lab in ('high', 'medium', 'low'):
        pool = by_label.get(lab, [])
        rng.shuffle(pool)
        out += [(lab, r) for r in pool[:n]]
    return out

def chat(text):
    body = {'model': MODEL, 'messages': [
        {'role': 'system', 'content': SYS},
        {'role': 'user', 'content': PROMPT.replace('@@TEXT@@', text[:3000])}],
        'temperature': 0}
    req = urllib.request.Request(URL, data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
                                 headers={'Content-Type': 'application/json'})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=180) as resp:
        d = json.load(resp)
    dt = time.time() - t0
    return d['choices'][0]['message']['content'], dt

def parse(content):
    s, e = content.find('{'), content.rfind('}')
    if s < 0 or e <= s:
        return None
    try:
        return json.loads(content[s:e + 1]).get('label')
    except Exception:
        return None

def run(item):
    gold, r = item
    try:
        content, dt = chat(r['article_maintext'])
        pred = parse(content)
    except Exception as ex:
        return {'qa_id': r['qa_id'], 'gold': gold, 'pred': None, 'sec': None, 'err': repr(ex)[:120]}
    return {'qa_id': r['qa_id'], 'gold': gold, 'pred': pred, 'sec': round(dt, 2),
            'agree': pred == gold}

def main():
    sample = load_sample()
    print('sample', len(sample), flush=True)
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(run, sample))
    wall = time.time() - t0
    with open(BASE + 'bench_qwen_clean_results.jsonl', 'w', encoding='utf-8') as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    ok = [r for r in results if r['pred']]
    agree = sum(1 for r in ok if r.get('agree'))
    secs = sorted(r['sec'] for r in results if r.get('sec'))
    print(f"n={len(results)} parse_ok={len(ok)} agree={agree}/{len(ok)} "
          f"wall={wall:.1f}s avg_sec={(sum(secs)/len(secs)):.2f} p50={secs[len(secs)//2]:.2f}")
    for lab in ('high', 'medium', 'low'):
        sub = [r for r in ok if r['gold'] == lab]
        print(lab, f"{sum(1 for r in sub if r.get('agree'))}/{len(sub)}")
    for r in results:
        if r.get('pred') and not r.get('agree'):
            print('MISS', r['qa_id'], 'gold', r['gold'], 'pred', r['pred'])
        if r.get('err'):
            print('ERR', r['qa_id'], r['err'])

if __name__ == '__main__':
    main()

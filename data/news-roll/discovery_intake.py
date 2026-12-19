# -*- coding: utf-8 -*-
"""M2 主动发现 intake：从 variable_map.json 的 missing/partial 变量生成需求单队列。

需求单字段：variable/status/assets/candidate_source/note/action。
action 枚举：外部key（已有候选源、缺凭证）/ 自取（有公开源可爬）/
自标注（自有资产可生成）/ 登记未知（unobservable 的改登记路径）。
输出 discovery_queue.json；流程：HMC 提变量 → 本脚本出单 → 验证候选源
（可达性/字段/许可证）→ 接入后在资产地图登记或把状态改 observed。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
VMAP = os.path.join(HERE, 'variable_map.json')
OUT = os.path.join(HERE, 'discovery_queue.json')

ACTION_RULES = [
    ('API（需 key', '外部key'),
    ('官网', '自取'),
    ('月报', '自取'),
    ('ais-relay', '自取'),
    ('自标注', '自标注'),
    ('自建', '自标注'),
    ('回测对齐', '自标注'),
    ('文本抽取', '自标注'),
]


def classify(candidate: str) -> str:
    for key, action in ACTION_RULES:
        if key in candidate:
            return action
    return '自取'


def main():
    d = json.load(open(VMAP, encoding='utf-8'))
    queue = []
    for v in d['variables']:
        if v['status'] not in ('missing', 'partial'):
            continue
        cand = v.get('candidate_source', '')
        queue.append({
            'variable': v['variable'],
            'status': v['status'],
            'assets': v.get('assets', []),
            'candidate_source': cand,
            'action': classify(cand),
            'note': v.get('note', ''),
            'state': 'queued',  # queued -> verifying -> registered | unobservable
        })
    out = {'generated_at': d.get('generated_at'), 'queue': queue}
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f'discovery_queue -> {OUT}')
    print(f'queued={len(queue)}')
    for q in queue:
        print(f"  [{q['action']}] {q['variable']} ({q['status']})")
    return 0


if __name__ == '__main__':
    sys.exit(main())

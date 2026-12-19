# -*- coding: utf-8 -*-
"""校准模型竞速：同一批 30 条（3 mismatch + 27 consistent）测各 futappo 模型速度与判定。"""
import json
import os
import time
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(__file__)
ENDPOINT = "http://127.0.0.1:3425/v1/chat/completions"
SYSTEM = "你是严格的JSON生成器。输出裸JSON，禁止任何markdown围栏、解释、前后缀文字。"
PROMPT = """审查下面这条问答对与新闻原文的一致性。
判断 answer 的内容是否被 article_maintext 原文支持（同义改写算支持；原文没有的信息算不支持）。
question 与原文主题不符也判 mismatch。
只输出JSON：{"verdict":"consistent|mismatch|unsure","reason":"一句话"}

问题：{q}
答案：{a}
原文：{text}"""
MODELS = [
    "futureppo/minimax-m3.1-flash",
    "futureppo/glm-5.3-flash",
    "futureppo/grok-4.7-build-fast",
    "futureppo/grok-4.7",
]


def build_items():
    qa = {}
    with open(os.path.join(HERE, "qa-llm.jsonl"), encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("qa_id"):
                qa[d["qa_id"]] = d
    judged = []
    with open(os.path.join(HERE, "calibration.jsonl"), encoding="utf-8") as f:
        for line in f:
            try:
                judged.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    mism = [j for j in judged if j.get("verdict") == "mismatch"]
    cons = [j for j in judged if j.get("verdict") == "consistent"][:27]
    items = []
    for j in mism + cons:
        d = qa.get(j["qa_id"])
        if not d:
            continue
        items.append({"qa_id": j["qa_id"], "gold": j["verdict"],
                      "q": d.get("question_title", ""), "a": d.get("answer", ""),
                      "text": d.get("article_maintext", "")})
    return items, {j["qa_id"] for j in mism}


def call(model, it):
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": PROMPT.replace("{q}", it["q"]).replace("{a}", it["a"]).replace("{text}", it["text"])},
        ],
        "temperature": 0.0,
    }).encode("utf-8")
    req = urllib.request.Request(ENDPOINT, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            txt = json.loads(r.read().decode("utf-8"))["choices"][0]["message"]["content"]
        import re
        m = re.search(r"\{[^{}]*\}", txt, re.S)
        return json.loads(m.group(0)).get("verdict", "parsefail") if m else "parsefail"
    except Exception as e:
        return f"err:{type(e).__name__}"


def race(model, items):
    t0 = time.time()
    verdicts = {}
    for it in items:
        verdicts[it["qa_id"]] = call(model, it)
    el = time.time() - t0
    return model, el, verdicts


def main():
    items, gold_mism = build_items()
    print(f"items={len(items)} gold_mismatch={sorted(gold_mism)}", flush=True)
    with ThreadPoolExecutor(max_workers=len(MODELS)) as ex:
        results = list(ex.map(lambda m: race(m, items), MODELS))
    for model, el, verdicts in results:
        from collections import Counter
        counts = Counter(verdicts.values())
        caught = sorted(q for q in gold_mism if verdicts.get(q) == "mismatch")
        extra = sorted(q for q, v in verdicts.items() if v == "mismatch" and q not in gold_mism)
        print(f"{model} total={el:.0f}s per_item={el/len(items):.2f}s counts={dict(counts)} "
              f"caught={len(caught)}/3 extra_mismatch={len(extra)}", flush=True)
        for q in extra:
            print(f"  extra {q}", flush=True)


if __name__ == "__main__":
    main()

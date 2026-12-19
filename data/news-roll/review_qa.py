# -*- coding: utf-8 -*-
"""二阶段校准：用 futappo 模型逐条审查 qa-llm.jsonl 问答与原文一致性。

读 qa-llm.jsonl（跳过 skip 桩），逐条（批=1）送审查 prompt，输出
calibration.jsonl 追加写：{qa_id, verdict: consistent|mismatch|unsure, reason}。
断点续跑：按已有 qa_id 跳过。单写者；锁同 gen_qa_llm。
用法：python review_qa.py [--limit N] [--start OFFSET]
"""
import argparse
import json
import msvcrt
import os
import re
import sys
import time
import urllib.request
import urllib.error

SRC = os.path.join(os.path.dirname(__file__), "qa-llm.jsonl")
OUT = os.path.join(os.path.dirname(__file__), "calibration.jsonl")
LOCK = os.path.join(os.path.dirname(__file__), "calibration.lock")
ENDPOINT = "http://127.0.0.1:3425/v1/chat/completions"
MODEL = "futureppo/glm-4.7-flash"

SYSTEM = "你是严格的JSON生成器。输出裸JSON，禁止任何markdown围栏、解释、前后缀文字。"

PROMPT = """审查下面这条问答对与新闻原文的一致性。
判断 answer 的内容是否被 article_maintext 原文支持（同义改写算支持；原文没有的信息算不支持）。
question 与原文主题不符也判 mismatch。
只输出JSON：{"verdict":"consistent|mismatch|unsure","reason":"一句话"}

问题：{q}
答案：{a}
原文：{text}"""


def done_ids():
    ids = set()
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                    if d.get("qa_id"):
                        ids.add(d["qa_id"])
                except json.JSONDecodeError:
                    continue
    return ids


def load_qa(done):
    rows = []
    with open(SRC, encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if d.get("skip"):
                continue
            if not d.get("question_title") or not d.get("answer"):
                continue
            if d["qa_id"] in done:
                continue
            rows.append(d)
    return rows


def chat(model, q, a, text, retries=3):
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": PROMPT.replace("{q}", q).replace("{a}", a).replace("{text}", text[:1200])},
        ],
        "temperature": 0,
    }).encode("utf-8")
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(ENDPOINT, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                resp = json.loads(r.read().decode("utf-8"))
            content = resp["choices"][0]["message"]["content"]
            m = re.search(r"\{[^{}]*verdict[^{}]*\}", content, re.S)
            if not m:
                last = ValueError("no json in reply: %r" % content[:120])
                continue
            d = json.loads(m.group(0))
            v = d.get("verdict")
            if v in ("consistent", "mismatch", "unsure"):
                return v, str(d.get("reason", ""))[:200]
            last = ValueError("bad verdict %r" % v)
        except Exception as e:
            last = e
            time.sleep(2 * (i + 1))
    raise last


def main():
    from concurrent.futures import ThreadPoolExecutor, as_completed
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--model", default="futureppo/glm-5.3-flash")
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--workers", type=int, default=16)
    args = ap.parse_args()
    lock_path = args.out.replace(".jsonl", ".lock")
    lock_fh = open(lock_path, "a")
    try:
        msvcrt.locking(lock_fh.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        print("another review_qa instance is running; exit", flush=True)
        sys.exit(3)

    rows = load_qa(done_ids(args.out))
    if args.start:
        rows = rows[args.start:]
    if args.limit:
        rows = rows[:args.limit]
    print("model=%s todo=%d workers=%d" % (args.model, len(rows), args.workers), flush=True)

    ok = err = 0
    verdicts = {"consistent": 0, "mismatch": 0, "unsure": 0}
    t0 = time.time()

    def job(row):
        return row["qa_id"], chat(args.model, row["question_title"], row["answer"], row["article_maintext"])

    with open(args.out, "a", encoding="utf-8") as fo, \
            ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(job, r): r for r in rows}
        done_n = 0
        for fut in as_completed(futs):
            row = futs[fut]
            done_n += 1
            try:
                qa_id, (v, reason) = fut.result()
                fo.write(json.dumps({"qa_id": qa_id, "verdict": v, "reason": reason, "model": args.model},
                                    ensure_ascii=False) + "\n")
                fo.flush()
                verdicts[v] += 1
                ok += 1
            except Exception as e:
                err += 1
                print("ERR %s: %s" % (row["qa_id"], repr(e)), flush=True)
            if done_n % 200 == 0:
                dt = time.time() - t0
                print("progress ok=%d err=%d %s eta=%.0fmin rate=%.2fs/item" % (
                    ok, err, verdicts, dt / done_n * (len(rows) - done_n) / 60, dt / done_n), flush=True)
    print("DONE ok=%d err=%d %s total=%.0fs" % (ok, err, verdicts, time.time() - t0), flush=True)


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""LLM 开放式问答层生成：读 clean-corpus.jsonl，经 magpie 本地端点生成开放式 QA。

断点续跑：输出 qa-llm.jsonl 追加写，重启时按已有 qa_id 跳过已处理语料 id。
用法：python gen_qa_llm.py [--limit N] [--start OFFSET] [--batch N]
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

CORPUS = r"F:\projects\worldmonitor\data\clean-corpus.jsonl"
OUT = os.path.join(os.path.dirname(__file__), "qa-llm.jsonl")
LOCK = os.path.join(os.path.dirname(__file__), "qa-llm.lock")
ENDPOINT = "http://127.0.0.1:3425/v1/chat/completions"
MODEL = "futureppo/glm-4.7-flash"
BATCH = 20

SYSTEM = "你是严格的JSON生成器。输出裸JSON数组，禁止任何markdown围栏、解释、前后缀文字。"

PROMPT = """把下面每条财经新闻改写成一条中文开放式问答对。
规则：
1. q 必须是真正的提问句，以"是什么/多少/哪家/为什么/何时/是否"等疑问词收尾或包含疑问词，绝不允许把原文当问题或答案复读
2. a 只用原文信息作答，一两句话
3. 原文信息不足以构成问答时跳过该条
4. 只输出JSON数组，元素形如 {"id":101,"q":"...","a":"..."} 或 {"id":103,"skip":true}，skip 元素同构

反例（禁止）：q="中国中冶回购908.93万股"（这是原文复读，不是问题）
正例：q="中国中冶12月18日回购了多少股A股股份？" a="788.93万股，回购价区间2.53元-2.54元/股。"

语料：
{corpora}"""


def load_corpus():
    rows = []
    with open(CORPUS, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            text = (d.get("title") or "") + " " + (d.get("body") or "")
            text = text.strip()
            if len(text) < 20:
                continue
            rows.append({"id": d["id"], "text": text[:1500], "time": d.get("time", "")})
    return rows


def done_ids():
    ids = set()
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            for line in f:
                try:
                    ids.add(json.loads(line)["source_id"])
                except Exception:
                    pass
    return ids


def chat(batch):
    corpora = json.dumps([{"id": r["id"], "text": r["text"]} for r in batch], ensure_ascii=False)
    user = PROMPT.replace("{corpora}", corpora)
    req = urllib.request.Request(
        ENDPOINT,
        data=json.dumps({
            "model": MODEL,
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": user},
            ],
            "max_tokens": 4000,
            "temperature": 0.3,
        }).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        j = json.loads(r.read())
    return j["choices"][0]["message"]["content"]


FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.S)


def parse_items(content, batch):
    m = FENCE.search(content)
    raw = m.group(1) if m else content
    start = raw.find("[")
    end = raw.rfind("]")
    if start == -1 or end == -1:
        raise ValueError("no JSON array in response")
    payload = raw[start:end + 1]
    try:
        items = json.loads(payload)
    except json.JSONDecodeError:
        # 模型偶发把键写成带引号的 "\"id\""；把 `"\"key\"":` 形态改成裸键再解析
        fixed = re.sub(r'"\s*(\w+)\s*"\s*:', lambda mm: '"%s":' % mm.group(1), payload)
        items = json.loads(fixed)
    if items and isinstance(items[0], dict):
        keys = items[0].keys()
        if any(k.startswith('"') for k in keys):
            items = [{(k.strip('"') if isinstance(k, str) else k): v for k, v in it.items()} if isinstance(it, dict) else it for it in items]
    by_id = {r["id"]: r for r in batch}
    out = []
    skip_counts = {"badq": 0, "echo": 0}
    for it in items:
        if not isinstance(it, dict):
            continue
        # 模型可能输出带引号键（'"id"'）；统一剥离后重新判键
        norm = {(k.strip('"') if isinstance(k, str) else k): v for k, v in it.items()}
        if "id" not in norm:
            continue
        cid = norm["id"]
        if cid not in by_id:
            continue
        if norm.get("skip"):
            out.append({"source_id": cid, "skip": True})
            continue
        row = by_id[cid]
        q, a = norm.get("q"), norm.get("a")
        if not q or not a or not str(q).strip() or not str(a).strip():
            continue
        q = str(q).strip()
        # 反复读守卫：问题里不能复述超过原文 70% 的内容，且必须是疑问句
        if len(q) < 6 or not any(w in q for w in "？?多少 哪 什么 为何 为什么 如何 是否 几 时 谁 会 吗 影响 意味"):
            skip_counts["badq"] += 1
            continue
        src = row["text"]
        overlap = len(set(q) & set(src)) / max(1, len(set(q)))
        if len(q) > 80 or (len(q) > 20 and overlap > 0.85):
            skip_counts["echo"] += 1
            continue
        out.append({
            "qa_id": "qa-llm-%s" % cid,
            "source_id": cid,
            "split": row.get("split"),
            "question_title": str(q).strip(),
            "answer": str(a).strip(),
            "resolution_criteria": "答案以 article_maintext 原文信息为准；原文未出现的信息不可解析。",
            "article_maintext": row["text"],
            "article_publish_date": (row.get("time") or "")[:10],
            "data_source": "cn-sina-7x24 / tdx-jhzx（本地聚合清洗语料）",
            "resolution_date": (row.get("time") or "")[:10],
            "generator": "open-question/llm",
        })
    return out, skip_counts


def main():
    # singleton lock: 第二个实例直接退出，防止并发追加写撕裂输出（教训来自 news-quality.jsonl 事故）
    lock_fh = open(LOCK, "a")
    try:
        msvcrt.locking(lock_fh.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        print("another gen_qa_llm instance is running; exit", flush=True)
        sys.exit(3)
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="最多处理多少条语料（0=全量）")
    ap.add_argument("--start", type=int, default=0, help="语料顺序偏移，跳过前 N 条")
    ap.add_argument("--batch", type=int, default=BATCH)
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()

    rows = load_corpus()
    done = done_ids()
    todo = [r for r in rows if r["id"] not in done]
    if args.start:
        todo = todo[args.start:]
    if args.limit:
        todo = todo[:args.limit]
    print("corpus=%d done=%d todo=%d" % (len(rows), len(done), len(todo)), flush=True)

    ok = skip = err = 0
    guard_badq = guard_echo = 0
    t0 = time.time()
    import concurrent.futures as cf
    batches = [todo[i:i + args.batch] for i in range(0, len(todo), args.batch)]
    with open(OUT, "a", encoding="utf-8") as fo:
        def run_batch(idx_batch):
            idx, batch = idx_batch
            try:
                content = chat(batch)
                items, sc = parse_items(content, batch)
                return items, sc, idx, None, ""
            except Exception as e:
                return None, None, idx, e, repr(e)

        n_workers = args.workers
        with cf.ThreadPoolExecutor(max_workers=n_workers) as ex:
            for items, sc, idx, ex_err, ex_repr in ex.map(run_batch, enumerate(batches)):
                if ex_err is not None:
                    err += 1
                    if err <= 3:
                        with open(OUT + ".err", "a", encoding="utf-8") as fe:
                            fe.write("=== %s\n\n" % ex_repr)
                    print("BATCH ERR @%d: %s" % (idx * args.batch, ex_repr), flush=True)
                    continue
                for it in items:
                    fo.write(json.dumps(it, ensure_ascii=False) + "\n")
                fo.flush()
                ok += sum(1 for x in items if not x.get("skip"))
                skip += sum(1 for x in items if x.get("skip"))
                guard_badq += sc["badq"]
                guard_echo += sc["echo"]
                if idx % 10 == 0:
                    dt = time.time() - t0
                    done_n = (idx + 1) * args.batch
                    print("progress %d/%d ok=%d skip=%d err=%d badq=%d echo=%d %.1fs/batch eta=%.0fmin" % (
                        done_n, len(todo), ok, skip, err, guard_badq, guard_echo, dt / max(1, idx + 1),
                        dt / max(1, done_n) * (len(todo) - done_n) / 60), flush=True)
    print("DONE ok=%d skip=%d err=%d badq=%d echo=%d total=%.0fs" % (ok, skip, err, guard_badq, guard_echo, time.time() - t0), flush=True)


if __name__ == "__main__":
    main()

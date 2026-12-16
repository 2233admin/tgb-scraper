"""Revalidate a saved public-title batch with original OMP completion texts, offline."""
import argparse
import asyncio
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

import pyarrow as pa

from hot_semantics import LEGACY_PROMPT, PROMPT, clean_batch

# Only the historical capture format has fixed routes.
MODELS = ("glm-5.3-flash", "grok-4.7")


async def replay(inputs: bytes, replies: bytes, *, expected_digest=None):
    digest = sha256(inputs).hexdigest()
    capture = json.loads(replies)
    if capture.get("input_sha256", expected_digest) != digest or expected_digest not in (None, digest):
        raise ValueError("missing or mismatched input digest")
    if capture["prompt"] not in (LEGACY_PROMPT, PROMPT):
        raise ValueError("different cleaning prompt")
    rows = json.loads(inputs)["rows"]
    batch = pa.RecordBatch.from_pylist([
        dict(batch_id=digest, ordinal=i, title=row["title"], text=None)
        for i, row in enumerate(rows)
    ])
    groups = capture["inputs"]
    if not groups or not rows:
        raise ValueError("expected nonempty groups")
    size = len(groups[0])
    if not 1 <= size <= 32 or any(type(i) is not int for group in groups for i in group):
        raise ValueError("invalid group or id")
    titles = [row["title"] for row in rows]
    if any(not isinstance(s, str) or not s.strip() or len(s) > 4000 for s in titles):
        raise ValueError("expected nonempty, bounded titles")
    if len(set(titles)) != len(rows):
        raise ValueError("expected distinct title inputs")
    expected = [list(range(i, min(i + size, len(rows)))) for i in range(0, len(rows), size)]
    if groups != expected:
        raise ValueError("unexpected input ordinals")
    routes = capture["routes"]
    if sorted(routes.values()) != sorted(MODELS):
        raise ValueError("unexpected model routes")
    responses = {}
    requests = set()
    for response in capture["replies"]:
        model = routes[response["role"]]
        index = response["index"]
        request = response["id"]
        if type(index) is not int or not 0 <= index < len(groups):
            raise ValueError("invalid group index")
        if not request or request in requests or (model, index) in responses:
            raise ValueError("duplicate or missing response identity")
        requests.add(request)
        responses[model, index] = response

    splits = {}
    for response in capture.get("splits", []):
        model = routes[response["role"]]
        index = response["index"]
        ids = tuple(response["ids"])
        local = response["local_ids"]
        parent = responses.get((model, index))
        if type(index) is not int or not parent or parent["id"] != response["parent"]:
            raise ValueError("unbound split response")
        group = groups[index]
        mid = (len(group) + 1) // 2
        if (not ids or any(type(i) is not int for i in ids) or type(local) is not bool
                or list(ids) not in (group[:mid], group[mid:])):
            raise ValueError("invalid split identity")
        if not response["id"] or response["id"] in requests or (model, ids, local) in splits:
            raise ValueError("duplicate split response")
        requests.add(response["id"])
        splits[model, ids, local] = response

    source_ids = {text: i for i, text in enumerate(titles)}
    used = {}

    async def complete(model, prompt, items):
        ids = tuple(source_ids[text] for text in items.values())
        index = ids[0] // size
        local = tuple(items) != ids
        if prompt != capture["prompt"] or (local and list(items) != list(range(len(ids)))):
            raise ValueError("input group changed")
        if list(ids) == groups[index] and not local:
            response = responses.get((model, index))
        else:
            response = splits.get((model, ids, local))
        if response is None:
            raise TimeoutError("missing saved response")
        for i in ids:
            used[model, i] = response["id"]
        return response["content"]

    results = await clean_batch(batch, complete=complete, replay_models=MODELS, batch_size=size, rpm=10000,
                                split_invalid=bool(splits), prompt=capture["prompt"])
    counts = Counter()
    retry = {}
    for i, (result, row) in enumerate(zip(results, rows, strict=True)):
        counts[result["reason"] or result["label"]] += 1
        if result["reason"] in ("invalid_reply", "transport_error"):
            index = i // size
            model = result["invalid_models"][-1]
            request_id = responses.get((model, index), {}).get("id")
            retry[index, model] = dict(index=index, model=model, request_id=request_id)
        result.update(source=row["source"], url=row["url"],
                      request_ids={m: used[m, i] for m in MODELS if (m, i) in used})
    return {"summary": {"count": len(results), "input_sha256": digest,
                        "replies_sha256": sha256(replies).hexdigest(), "counts": dict(counts)},
            "retry_groups": list(retry.values()), "rows": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("replies", type=Path)
    parser.add_argument("--input-sha256", help="trusted original digest for a legacy receipt")
    parser.add_argument("--review-only", action="store_true", help="omit labeled rows from details")
    args = parser.parse_args()
    try:
        result = asyncio.run(replay(args.inputs.read_bytes(), args.replies.read_bytes(),
                                    expected_digest=args.input_sha256))
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.exit(1, f"invalid cleaning receipt: {error}\n")
    if args.review_only:
        result["rows"] = [row for row in result["rows"] if row["status"] != "labeled"]
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()

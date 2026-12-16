import asyncio
from hashlib import sha256
import json

import pytest

from hot_semantics import PROMPT
from tools.replay_semantics import MODELS, replay


def sample():
    inputs = json.dumps({"rows": [dict(title="甲公司发布公告", source="s", url="https://example.org")]}).encode()
    content = json.dumps({"items": [dict(id=0, label="disclosure", quote="甲公司")]})
    saved = dict(input_sha256=sha256(inputs).hexdigest(), prompt=PROMPT, inputs=[[0]],
                 routes=dict(zip(["a", "b"], MODELS)),
                 replies=[dict(role=k, index=0, id=k, content=content) for k in ("a", "b")])
    return inputs, saved


def test_replay_uses_only_bound_receipts(monkeypatch):
    monkeypatch.delenv("TGB_CLEAN_API_KEY", raising=False)
    inputs, saved = sample()
    result = asyncio.run(replay(inputs, json.dumps(saved).encode()))
    assert result["summary"]["counts"] == {"disclosure": 1}
    assert result["rows"][0]["request_ids"] == dict(zip(MODELS, ["a", "b"]))
    saved["replies"].pop()
    row, = asyncio.run(replay(inputs, json.dumps(saved).encode()))["rows"]
    assert row["status"] == "pending" and row["label"] is None


def test_swapped_input_and_duplicate_responses_are_rejected():
    inputs, saved = sample()
    with pytest.raises(ValueError, match="digest"):
        asyncio.run(replay(inputs + b" ", json.dumps(saved).encode()))
    saved["replies"].append(saved["replies"][0])
    with pytest.raises(ValueError, match="duplicate"):
        asyncio.run(replay(inputs, json.dumps(saved).encode()))


def test_retry_selects_only_malformed_response_not_label_disagreement():
    inputs, saved = sample()
    saved["replies"][1]["content"] = "{"
    result = asyncio.run(replay(inputs, json.dumps(saved).encode()))
    assert result["retry_groups"] == [{"index": 0, "model": MODELS[1], "request_id": "b"}]
    saved["replies"][1]["content"] = json.dumps([dict(id=0, label="other", quote="甲公司")])
    result = asyncio.run(replay(inputs, json.dumps(saved).encode()))
    assert result["retry_groups"] == []
    assert result["summary"]["counts"] == {"disputed": 1}


def test_only_the_failed_model_retries_and_local_ids_bind_to_original_ordinals():
    inputs = json.dumps({"rows": [dict(title=word, source="wire", url="https://example.org")
                                  for word in "甲乙丙丁"]}).encode()
    _, saved = sample()
    saved.update(input_sha256=sha256(inputs).hexdigest(), inputs=[[0, 1, 2, 3]])

    def response(ids, words):
        return json.dumps([dict(id=i, label="other", quote=w) for i, w in zip(ids, words)])

    saved["replies"][0]["content"] = response([0, 1, 2, 3], "甲乙丙丁")
    saved["replies"][1]["content"] = response([0, 1, 8, 3], "甲乙丙丁")
    saved["splits"] = [dict(index=0, role="b", parent="b", id=key, ids=ids, local_ids=local,
                            content=response(keys, words)) for key, ids, local, keys, words in (
        ("s1", [0, 1], False, [1, 0], "乙甲"), ("s2", [2, 3], False, [8, 3], "丙丁"),
        ("s3", [2, 3], True, [1, 0], "丁丙"))]
    actual = asyncio.run(replay(inputs, json.dumps(saved).encode()))["rows"]
    assert [r["quote"] for r in actual] == list("甲乙丙丁")
    assert [r["request_ids"][MODELS[1]] for r in actual] == ["s1", "s1", "s3", "s3"]
    saved["splits"][0]["parent"] = "wrong"
    with pytest.raises(ValueError, match="unbound"):
        asyncio.run(replay(inputs, json.dumps(saved).encode()))

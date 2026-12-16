import asyncio
import json

import httpx
import pyarrow as pa
import pytest

from hot_semantics import clean_batch


def rows(*texts):
    return pa.RecordBatch.from_pylist([
        dict(batch_id="local-private-id", ordinal=i, text=text, title=None,
             likes=None if i else 0, url="https://invalid.test/private")
        for i, text in enumerate(texts)
    ])


def reply(request, items):
    return httpx.Response(200, json={"model": json.loads(request.content)["model"],
        "choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"items": items})}}]})


def run(batch, handler, **kwargs):
    return asyncio.run(clean_batch(batch, api_key="test-only", rpm=10000,
                                   transport=httpx.MockTransport(handler), **kwargs))


def test_evidence_cannot_rewrite_values_or_expose_identifiers():
    batch = rows("【传闻】甲公司可能扩产", "甲公司公告：计划扩产，不代表已投产。", "广告 | 点击领取福利。", None)
    original = batch.to_pylist()
    calls = []

    def handler(req):
        assert req.url.host == "pool.futureppo.top"
        assert b"local-private-id" not in req.content and b"invalid.test" not in req.content
        data = json.loads(req.content)
        calls.append(data["model"])
        items = json.loads(data["messages"][-1]["content"])["items"]
        assert len(items) == 3 and all(set(item) == {"id", "text"} for item in items)
        return reply(req, [{"id": i, "label": label, "quote": quote} for i, label, quote in
                           [(2, "promotion", "点击领取福利"), (0, "rumor", "可能扩产"), (1, "disclosure", "计划扩产")]])

    out = run(batch, handler)
    assert calls == ["glm-5.3-flash", "grok-4.7"]
    assert batch.to_pylist() == original
    assert [r["ordinal"] for r in out] == [0, 1, 2, 3]
    assert [r["label"] for r in out] == ["rumor", "disclosure", "promotion", None]
    assert out[-1]["status"] == "empty"
    for r in out[:-1]:
        assert original[r["ordinal"]]["text"][r["start"]:r["end"]] == r["quote"]


@pytest.mark.parametrize("change", [dict(label="rumor"), dict(quote="已经投产"), dict(id=9), dict(id=False)])
def test_disagreement_or_invented_evidence_requires_review(change):
    def handler(req):
        item = dict(id=0, label="disclosure", quote="计划扩产")
        if json.loads(req.content)["model"] == "grok-4.7":
            item.update(change)
        return reply(req, [item])

    result, = run(rows("甲公司公告：计划扩产"), handler)
    assert result["status"] == "review" and result["label"] is None


def test_missing_and_failed_remain_distinct():
    def handler(req):
        return httpx.Response(429, headers={"Retry-After": "120"})
    out = run(rows("消息", ""), handler)
    assert [r["status"] for r in out] == ["pending", "empty"]
    assert "429" in out[0]["reason"]


def test_invalid_ids_or_limits_fail_before_network():
    batch = rows("one", "two")
    bad = batch.set_column(1, "ordinal", pa.array([0, 0]))
    with pytest.raises(ValueError):
        run(bad, lambda _: pytest.fail("unexpected request"))
    with pytest.raises(ValueError):
        run(batch, lambda _: pytest.fail("unexpected request"), concurrency=0)


def test_repeated_text_reuses_model_result_not_observation_identity():
    def handler(req):
        payload = json.loads(req.content)
        assert len(json.loads(payload["messages"][1]["content"])["items"]) == 1
        return reply(req, [{"id": 0, "label": "promotion", "quote": "优惠"}])

    out = run(rows("优惠", "优惠", "优惠"), handler)
    assert [(r["ordinal"], r["label"]) for r in out] == [(i, "promotion") for i in range(3)]


def test_duplicate_ids_do_not_attach_evidence_to_a_sibling():
    def handler(req):
        return reply(req, [{"id": 0, "label": "other", "quote": "甲"}] * 2)

    out = run(rows("甲", "乙"), handler)
    assert [r["reason"] for r in out] == ["invalid_reply", "invalid_reply"]


def test_quota_error_stops_unstarted_work():
    calls = []

    def handler(req):
        calls.append(req.url.host)
        return httpx.Response(429)

    out = run(rows("甲", "乙", "丙"), handler, concurrency=1, batch_size=1)
    assert len(calls) == 1
    assert all(r["status"] == "pending" and r["reason"] == "http_429" for r in out)


def test_core_timeout_never_promotes_glm_alone():
    def handler(req):
        if json.loads(req.content)["model"] == "grok-4.7":
            raise httpx.ReadTimeout("no core result")
        return reply(req, [{"id": 0, "label": "disclosure", "quote": "计划"}])

    row, = run(rows("计划"), handler)
    assert (row["status"], row["label"], row["reason"]) == ("pending", None, "transport_error")


def test_pool_overlaps_without_crossing_limit():
    live = peak = 0
    gate = asyncio.Event()

    async def handler(req):
        nonlocal live, peak
        live += 1
        peak = max(live, peak)
        if live == 2:
            gate.set()
        await asyncio.wait_for(gate.wait(), timeout=3)
        item, = json.loads(json.loads(req.content)["messages"][1]["content"])["items"]
        live -= 1
        return reply(req, [dict(id=item["id"], label="other", quote=item["text"])])

    out = run(rows("甲", "乙", "丙", "丁"), handler, concurrency=2, batch_size=1)
    assert peak == 2
    assert [r["quote"] for r in out] == ["甲", "乙", "丙", "丁"]


@pytest.mark.parametrize("tag,note", [("json", ""), ("JSON", "\n说明：以下均为公开材料。"), ("", "")])
def test_fenced_output_preserves_exact_quotes_and_quarantines_bad_names(tag, note):
    def handler(req):
        model = json.loads(req.content)["model"]
        items = [{"id": 1, "label": "disclosure", "quote": "猎奇智能"},
                 {"id": 0, "label": "disclosure", "quote": "公告{修订}"}]
        if model == "glm-5.3-flash":
            items[0]["quote"] = "猎豹智能"
        response = reply(req, items).json()
        msg = response["choices"][0]["message"]
        msg["content"] = f"```{tag}\r\n{msg['content']}\r\n```{note}"
        return httpx.Response(200, json=response)

    first, wrong = run(rows("公告{修订}", "猎奇智能在深交所上市"), handler)
    assert first["status"] == "labeled" and first["quote"] == "公告{修订}"
    assert wrong["reason"] == "invalid_evidence" and wrong["label"] is None
    assert wrong["invalid_models"] == ["glm-5.3-flash"]


@pytest.mark.parametrize("suffix", ["\n```json\n{}\n```", "\n另一个结果：{}", "\n[]"])
def test_ambiguous_model_content_is_rejected(suffix):
    def handler(req):
        data = reply(req, [{"id": 0, "label": "other", "quote": "甲"}]).json()
        msg = data["choices"][0]["message"]
        msg["content"] = "```json\n" + msg["content"] + "\n```" + suffix
        return httpx.Response(200, json=data)

    row, = run(rows("甲"), handler)
    assert row["reason"] == "invalid_reply" and row["label"] is None


def test_host_completion_keeps_dissent_and_duplicate_row_provenance(monkeypatch):
    monkeypatch.delenv("FUTUREPPO_API_KEY", raising=False)

    async def complete(model, prompt, items):
        label = "promotion" if model == "grok-4.7" else "disclosure"
        return json.dumps({"items": [dict(id=i, quote=text, label=label) for i, text in items.items()]})

    out = asyncio.run(clean_batch(rows("公开活动", "公开活动"), complete=complete, rpm=10000))
    assert [r["ordinal"] for r in out] == [0, 1]
    assert all(r["model_labels"] == {"glm-5.3-flash": "disclosure", "grok-4.7": "promotion"}
               and r["reason"] == "disputed" and r["label"] is None for r in out)


@pytest.mark.parametrize("template", ["%s", "以下是结果：\n```json\n%s\n```"])
def test_complete_array_and_one_fenced_result_with_intro(template):
    def handler(req):
        value = reply(req, []).json()
        arr = [{"id": 0, "label": "disclosure", "quote": "新规"}]
        value["choices"][0]["message"]["content"] = template % json.dumps(arr)
        return httpx.Response(200, json=value)
    row, = run(rows("新规发布"), handler)
    assert row["label"] == "disclosure" and row["start"] == 0


def test_wrong_group_id_never_becomes_a_position_match():
    def handler(req):
        return reply(req, [dict(id=0, label="other", quote="甲"), dict(id=202, label="other", quote="乙")])
    out = run(rows("甲", "乙"), handler)
    assert all(r["reason"] == "invalid_reply" and r["label"] is None for r in out)


def test_unknown_rules_and_duplicate_fields_cannot_be_accepted():
    with pytest.raises(ValueError, match="unknown cleaning rule"):
        run(rows("甲"), lambda _: pytest.fail("unexpected request"), prompt="untrusted")

    def handler(req):
        result = reply(req, []).json()
        result["choices"][0]["message"]["content"] = (
            """{"items":[{"id":1,"id":0,"label":"other","quote":"甲"}]}""")
        return httpx.Response(200, json=result)

    row, = run(rows("甲"), handler)
    assert row["reason"] == "invalid_reply" and row["label"] is None


def test_literal_facts_keep_original_spans_and_observations():
    quote = "猎奇智能（301661）公告：2026年12月8日收入-1,200.50万元，同比+5.2%，下调25个基点"
    text = "📢 来源：" + quote + "；预计明年再增10亿元"
    batch = rows(text, text)

    def handler(req):
        return reply(req, [dict(id=0, label="disclosure", quote=quote)])

    a, b = run(batch, handler)
    assert [(f["kind"], f["raw"]) for f in a["facts"]] == [
        ("company", "猎奇智能"), ("code", "301661"), ("date", "2026年12月8日"),
        ("amount", "-1,200.50万元"), ("ratio", "+5.2%"), ("change", "25个基点"),
    ]
    assert [f.get("unit") for f in a["facts"][3:]] == ["万元", "%", "个基点"]
    assert all(text[f["start"]:f["end"]] == f["raw"] for f in a["facts"])
    assert a["ordinal"] != b["ordinal"] and a["facts"] == b["facts"]
    a["facts"][0]["raw"] = "猎豹智能"
    assert b["facts"][0]["raw"] == "猎奇智能"


@pytest.mark.parametrize("text,quote", [
    ("计-150万元", "50万元"), ("计-150万元", "150万元"),
    ("占12.5%", "5%"), ("传闻明天公布，编号301661，2026-02-29", None),
    ("编号1234567，收入12,34万元，下调0.5个百分点", "编号1234567，收入12,34万元"),
    ("2026-01-03 披露", "2026-01-04 披露"), ("", None),
])
def test_no_facts_from_fragments_unverified_or_ambiguous_text(text, quote):
    def handler(req):
        return reply(req, [dict(id=0, label="other", quote=quote or text)])

    assert run(rows(text), handler)[0]["facts"] == []


def test_disputed_facts_never_become_accepted_fields():
    def handler(req):
        label = "rumor" if json.loads(req.content)["model"].startswith("glm") else "other"
        return reply(req, [dict(id=0, label=label, quote="20亿美元")])

    result = run(rows("20亿美元"), handler)[0]
    assert result["reason"] == "disputed" and result["facts"] == []


def test_explicit_codes_and_dates_are_not_resolved_to_an_entity_or_publish_time():
    text = "证券代码：000001，2024-02-29 拟下调0.5个百分点，预计收入1.2亿美元"
    result, = run(rows(text), lambda req: reply(req, [dict(id=0, label="other", quote=text)]))
    assert [(f["kind"], f["raw"]) for f in result["facts"]] == [
        ("code", "000001"), ("date", "2024-02-29"), ("change", "0.5个百分点"), ("amount", "1.2亿美元"),
    ]


def test_keep_currency_scale_and_spacing_without_converting_or_truncating():
    text = "Deal for $134 Million, $1.8T and $150,000；另有 5 万亿美元"
    def handler(req):
        return reply(req, [dict(id=0, label="other", quote=text),
                           dict(id=1, label="other", quote="$134")])

    full, part = run(rows(text, "Fee: $134 Million"), handler)
    assert [(f["raw"], f["number"], f["unit"], f.get("scale")) for f in full["facts"]] == [
        ("$134 Million", "134", "$", "Million"), ("$1.8T", "1.8", "$", "T"),
        ("$150,000", "150,000", "$", None), ("5 万亿美元", "5", "万亿美元", None),
    ]
    assert part["facts"] == []

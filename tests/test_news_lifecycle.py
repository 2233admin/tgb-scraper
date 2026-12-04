"""mark() 状态机的穷举验证：所有 3 符号序列（ok / 空 / 失败），长度 0..7。

性质（大白话）：一直成功的源永不判死；连续 5 轮非成功必判死；
任意一次成功清零；失败计数和空计数分开记。
违背的危害：健康低频源被误杀整轮漏数，或死源占着整轮时间。

范围：只覆盖 news.mark() 纯函数。main 里 dead 6 小时跳过/probe 放行的
时间门控由 test_news_health.py 的集成测试覆盖，不在这里重复。
"""
import itertools

import news

OK = (True, False)
EMPTY = (False, False)
FAIL = (False, True)
SYMBOLS = (OK, EMPTY, FAIL)


def drive(seq):
    h = {}
    for i, (ok, failed) in enumerate(seq):
        news.mark(h, "s", ok, float(i * 3600), failed=failed)
    st = h.get("s", {})
    return st.get("state", "ok"), st.get("empty", 0), st.get("fail", 0)


def trailing_nonok(seq):
    n = 0
    for ok, _ in reversed(seq):
        if ok:
            break
        n += 1
    return n


def test_all_ok_never_dead():
    for length in range(0, 8):
        assert drive([OK] * length) == ("ok", 0, 0)


def test_dead_iff_five_trailing_nonok():
    for length in range(0, 8):
        for seq in itertools.product(SYMBOLS, repeat=length):
            state, empty, fail = drive(seq)
            want_empty = trailing_nonok(seq)
            want_fail = sum(1 for _, f in list(seq)[-want_empty:] if f) if want_empty else 0
            assert empty == want_empty, seq
            assert fail == want_fail, seq
            assert (state == "dead") == (want_empty >= 5), seq
            if want_empty < 5:
                assert state in ("ok", "probe"), seq

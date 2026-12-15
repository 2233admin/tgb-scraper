"""Exhaustively check the distinction between an empty parse and a failed request."""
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


def test_dead_iff_five_trailing_errors():
    for length in range(0, 8):
        for seq in itertools.product(SYMBOLS, repeat=length):
            state, empty, fail = drive(seq)
            want_empty = trailing_nonok(seq)
            want_fail = sum(1 for _ in itertools.takewhile(lambda item: item == FAIL, reversed(seq)))
            assert empty == want_empty, seq
            assert fail == want_fail, seq
            assert (state == "dead") == (want_fail >= 5), seq
            if want_fail < 5:
                assert state in ("ok", "probe"), seq


def test_empty_and_failed_attempts_preserve_last_success():
    h = {}
    news.mark(h, 's', True, 10, written=1, parsed=1)
    news.mark(h, 's', True, 20, written=0, parsed=1)
    assert h['s']['outcome'] == 'unchanged' and h['s']['last_success_at'] == 20
    news.mark(h, 's', False, 30, parsed=0)
    assert h['s']['outcome'] == 'empty' and h['s']['last_success_at'] == 20
    news.mark(h, 's', False, 40, failed=True, reason='HTTP 429', retry_at=60)
    assert h['s']['outcome'] == 'error' and h['s']['retry_at'] == 60
    assert h['s']['last_success_at'] == 20

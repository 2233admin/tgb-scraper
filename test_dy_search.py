import pytest

import dy_search

DAEMON_ERROR = (b'{"ok":false,"error":{"code":"BROWSER_CONNECT","message":'
                b'"Failed to start opencli daemon","exitCode":69}}')


def test_daemon_failure_stops_the_batch_after_one_attempt(monkeypatch):
    calls = []

    class Result:
        returncode = 69
        stdout = b""
        stderr = DAEMON_ERROR

    def fake_run(args, **kwargs):
        calls.append(args)
        kwargs["stderr"].write(DAEMON_ERROR)
        kwargs["stderr"].flush()
        return Result()

    monkeypatch.setattr(dy_search.subprocess, "run", fake_run)
    with pytest.raises(SystemExit) as exc:
        dy_search.main(["股市", "A股"])
    assert "BROWSER_CONNECT" in str(exc.value)
    assert len(calls) == 1


def test_other_failures_still_retry_three_times(monkeypatch):
    calls = []

    class Result:
        returncode = 1
        stdout = b""
        stderr = b'{"ok":false,"error":{"code":"RATE_LIMIT"}}'

    def fake_run(args, **kwargs):
        calls.append(args)
        kwargs["stderr"].write(b'{"ok":false,"error":{"code":"RATE_LIMIT"}}')
        kwargs["stderr"].flush()
        return Result()

    monkeypatch.setattr(dy_search.subprocess, "run", fake_run)
    monkeypatch.setattr(dy_search.time, "sleep", lambda *_: None)
    with pytest.raises(SystemExit) as exc:
        dy_search.main(["股市"])
    assert str(exc.value) == "没有结果"
    assert len(calls) == 3


def test_daemon_failure_is_not_confused_with_a_search_error():
    assert dy_search.daemon_failure("BROWSER_CONNECT") is True
    assert dy_search.daemon_failure("Failed to start opencli daemon") is True
    assert dy_search.daemon_failure("RATE_LIMIT") is False

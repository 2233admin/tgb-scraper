import subprocess

import pytest

import nmd_runtime.opencli_run as opencli_run


@pytest.fixture(autouse=True)
def _reset_cdp_endpoint(monkeypatch):
    monkeypatch.setattr(opencli_run, "_endpoint", None)


def test_bridge_failure_detects_the_daemon_and_extension_errors():
    assert opencli_run.is_bridge_failure(
        '{"code":"BROWSER_CONNECT","message":"Failed to start opencli daemon"}'
    )
    assert opencli_run.is_bridge_failure(
        "attach failed: Cannot access a chrome-extension:// URL of different extension"
    )
    assert not opencli_run.is_bridge_failure('{"code":"COMMAND_EXEC","message":"no results"}')


def test_run_returns_the_first_result_when_the_bridge_works(monkeypatch):
    calls = []

    def fake_invoke(args, timeout, stdout, stderr, env=None):
        calls.append((args, dict(env or {})))
        return subprocess.CompletedProcess(args, 0, b'{"ok":true}', b"")

    monkeypatch.setattr(opencli_run, "_invoke", fake_invoke)
    process = opencli_run.run(["douyin", "hashtag", "hot"])

    assert process.returncode == 0
    assert len(calls) == 1
    assert "OPENCLI_CDP_ENDPOINT" not in calls[0][1]


def test_run_retries_over_cdp_when_the_daemon_cannot_start(monkeypatch):
    calls = []

    def fake_invoke(args, timeout, stdout, stderr, env=None):
        calls.append(dict(env or {}))
        if len(calls) == 1:
            return subprocess.CompletedProcess(
                args, 69, b"", b'{"code":"BROWSER_CONNECT","message":"daemon"}'
            )
        return subprocess.CompletedProcess(args, 0, b'{"ok":true}', b"")

    monkeypatch.setattr(opencli_run, "_invoke", fake_invoke)
    monkeypatch.setattr(opencli_run, "ensure_cdp", lambda: "http://127.0.0.1:1234")

    process = opencli_run.run(["douyin", "hashtag", "hot"])

    assert process.returncode == 0
    assert len(calls) == 2
    assert calls[1]["OPENCLI_CDP_ENDPOINT"] == "http://127.0.0.1:1234"


def test_run_keeps_the_daemon_error_when_no_cdp_endpoint_is_available(monkeypatch):
    calls = []

    def fake_invoke(args, timeout, stdout, stderr, env=None):
        calls.append(dict(env or {}))
        return subprocess.CompletedProcess(
            args, 69, b"", b'{"code":"BROWSER_CONNECT","message":"daemon"}'
        )

    monkeypatch.setattr(opencli_run, "_invoke", fake_invoke)
    monkeypatch.setattr(opencli_run, "ensure_cdp", lambda: None)

    process = opencli_run.run(["douyin", "hashtag", "hot"])

    assert process.returncode == 69
    assert len(calls) == 1


def test_run_reports_the_root_cause_when_the_cdp_retry_also_fails(monkeypatch):
    calls = []

    def fake_invoke(args, timeout, stdout, stderr, env=None):
        calls.append(dict(env or {}))
        if len(calls) == 1:
            return subprocess.CompletedProcess(
                args, 69, b"", b'{"code":"BROWSER_CONNECT","message":"daemon"}'
            )
        return subprocess.CompletedProcess(args, 1, b"", b"login required")

    monkeypatch.setattr(opencli_run, "_invoke", fake_invoke)
    monkeypatch.setattr(opencli_run, "ensure_cdp", lambda: "http://127.0.0.1:1234")

    process = opencli_run.run(["douyin", "search", "股市"])

    assert process.returncode == 69
    assert b"BROWSER_CONNECT" in process.stderr


def test_run_does_not_retry_a_normal_adapter_failure(monkeypatch):
    calls = []

    def fake_invoke(args, timeout, stdout, stderr, env=None):
        calls.append(dict(env or {}))
        return subprocess.CompletedProcess(
            args, 1, b"", b'{"code":"COMMAND_EXEC","message":"no results"}'
        )

    monkeypatch.setattr(opencli_run, "_invoke", fake_invoke)

    process = opencli_run.run(["douyin", "hashtag", "hot"])

    assert process.returncode == 1
    assert len(calls) == 1


def test_cdp_fallback_can_be_switched_off(monkeypatch):
    calls = []

    def fake_invoke(args, timeout, stdout, stderr, env=None):
        calls.append(dict(env or {}))
        return subprocess.CompletedProcess(
            args, 69, b"", b'{"code":"BROWSER_CONNECT","message":"daemon"}'
        )

    monkeypatch.setattr(opencli_run, "_invoke", fake_invoke)
    monkeypatch.setattr(opencli_run, "ensure_cdp", lambda: "http://127.0.0.1:1234")

    process = opencli_run.run(["douyin", "search", "股市"], cdp_fallback=False)

    assert process.returncode == 69
    assert len(calls) == 1


def test_ensure_cdp_reuses_a_reachable_endpoint(monkeypatch):
    monkeypatch.setenv("OPENCLI_CDP_ENDPOINT", "http://127.0.0.1:9355")
    monkeypatch.setattr(opencli_run, "cdp_ready", lambda endpoint: True)

    assert opencli_run.ensure_cdp() == "http://127.0.0.1:9355"


def test_ensure_cdp_starts_a_browser_when_none_is_reachable(monkeypatch):
    monkeypatch.delenv("OPENCLI_CDP_ENDPOINT", raising=False)
    monkeypatch.setattr(opencli_run, "cdp_ready", lambda endpoint: False)
    monkeypatch.setattr(opencli_run, "_spawn_chrome", lambda: "http://127.0.0.1:4321")

    assert opencli_run.ensure_cdp() == "http://127.0.0.1:4321"
    import os

    assert os.environ["OPENCLI_CDP_ENDPOINT"] == "http://127.0.0.1:4321"


def test_registered_cdp_reads_env(monkeypatch):
    monkeypatch.setenv("TGB_BROWSER_CDP", "http://127.0.0.1:9999")
    assert opencli_run.registered_cdp() == "http://127.0.0.1:9999"
    monkeypatch.delenv("TGB_BROWSER_CDP")
    assert opencli_run.registered_cdp() == "http://127.0.0.1:9222"


def test_ensure_cdp_uses_registered_endpoint(monkeypatch):
    monkeypatch.delenv("OPENCLI_CDP_ENDPOINT", raising=False)
    monkeypatch.setenv("TGB_BROWSER_CDP", "http://127.0.0.1:9999")
    monkeypatch.setattr(opencli_run, "_endpoint", None)
    monkeypatch.setattr(opencli_run, "cdp_ready", lambda endpoint: endpoint == "http://127.0.0.1:9999")

    assert opencli_run.ensure_cdp() == "http://127.0.0.1:9999"


def test_ensure_cdp_probes_registered_before_spawning(monkeypatch):
    probed = []
    monkeypatch.delenv("OPENCLI_CDP_ENDPOINT", raising=False)
    monkeypatch.setenv("TGB_BROWSER_CDP", "http://127.0.0.1:9999")
    monkeypatch.setattr(opencli_run, "_endpoint", None)
    monkeypatch.setattr(opencli_run, "cdp_ready", lambda endpoint: probed.append(endpoint) or False)
    monkeypatch.setattr(opencli_run, "_spawn_chrome", lambda: "http://127.0.0.1:4321")

    assert opencli_run.ensure_cdp() == "http://127.0.0.1:4321"
    assert probed[0] == "http://127.0.0.1:9999"

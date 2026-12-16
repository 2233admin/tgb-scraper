import io
import os
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import pytest
from nmd_runtime import api_setup, credentials, provider_sample

ROOT = Path(__file__).resolve().parents[1]


def test_public_signup_then_use_new_key_in_same_menu():
    output = io.StringIO()
    requests = []
    answers = iter(["1", "2", "y", "y"])

    def answer(prompt):
        if "立即测试" in prompt:
            assert "已保存" in output.getvalue()
        return next(answers)

    def secret(prompt):
        assert "https://site.financialmodelingprep.com/register" in output.getvalue()
        return "owned-demo-key"

    def request(host, method, path, headers, *args):
        requests.append((host, path))
        return [{"symbol": "AAPL"}]

    with (
        patch.object(credentials, "terminal", return_value=True),
        patch.object(credentials, "read_saved", return_value=None),
        patch.object(credentials, "write_saved") as store,
        patch("getpass.getpass", side_effect=secret),
        patch("builtins.input", side_effect=answer),
        patch.object(provider_sample, "_request", side_effect=request),
        patch.dict(os.environ, {"OPENALICE_FMP_API_KEY": "other-env-demo"}),
        patch.object(api_setup, "can_save", return_value=True),
        redirect_stdout(output),
    ):
        result = api_setup.configure(ROOT, [])
    store.assert_called_once_with("fmp", "owned-demo-key")
    assert len(requests) == 1 and requests[0][0] == "financialmodelingprep.com"
    assert "apikey=owned-demo-key" in requests[0][1] and "AAPL" in result
    assert "owned-demo-key" not in output.getvalue() + result


@pytest.mark.parametrize("answers", [["1", ""], ["1", "2", ""], ["2"], ["3"]])
def test_skip_and_keyless_never_touch_credentials(answers):
    with (
        patch.object(credentials, "terminal", return_value=True),
        patch.object(credentials, "read_saved", side_effect=AssertionError),
        patch("getpass.getpass", side_effect=AssertionError),
        patch.object(provider_sample, "_request", side_effect=AssertionError),
        patch("builtins.input", side_effect=answers),
    ):
        result = api_setup.configure(ROOT, [])
    if answers == ["2"]:
        assert "SEC_USER_AGENT" in result
    elif answers == ["3"]:
        assert "market refresh us" in result


@pytest.mark.parametrize(
    "args",
    [
        ["set", "jin10"],
        ["test", "tushare-replay"],
        ["test", "fmp", "fake-private-argument"],
    ],
)
def test_private_or_extra_args_rejected_without_disclosing_input(args):
    with (
        patch.object(credentials, "resolve", side_effect=AssertionError),
        patch.object(provider_sample, "sample", side_effect=AssertionError),
        pytest.raises(ValueError) as err,
    ):
        api_setup.configure(ROOT, args)
    assert args[-1] not in str(err.value)

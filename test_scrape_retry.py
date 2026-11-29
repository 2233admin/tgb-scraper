"""The list page survives a dropped connection and reports the real error."""

import httpx
import pytest

import scrape


class FakeLimiter:
    def wait(self):
        return None


class FlakyClient:
    """Fails the first call with a dropped connection, then succeeds."""

    def __init__(self, status=200, body="<html></html>"):
        self.calls = 0
        self.status = status
        self.body = body

    def get(self, url, timeout=20):
        self.calls += 1
        if self.calls == 1:
            raise httpx.ReadError("[SSL: UNEXPECTED_EOF_WHILE_READING]")
        return httpx.Response(self.status, text=self.body, request=httpx.Request("GET", url))


def test_list_codes_retries_once_after_a_dropped_connection():
    client = FlakyClient(body='<a href="/a/ABC123/">x</a>')
    codes = scrape.list_codes("jinghua", 499, client, FakeLimiter(), strict=True)
    assert codes == ["ABC123"]
    assert client.calls == 2


def test_list_codes_reports_the_first_error_when_the_fallback_is_missing():
    class AlwaysFails:
        def __init__(self):
            self.calls = 0

        def get(self, url, timeout=20):
            self.calls += 1
            raise httpx.ReadError("[SSL: UNEXPECTED_EOF_WHILE_READING]")

    client = AlwaysFails()
    with pytest.raises(httpx.ReadError):
        scrape.list_codes("jinghua", 499, client, FakeLimiter(), strict=True)
    assert client.calls == 3  # the first form twice, the fallback once before it raises


def test_list_codes_still_raises_a_404_without_a_prior_error():
    client = FlakyClient(status=404, body="")
    with pytest.raises(httpx.HTTPStatusError):
        scrape.list_codes("jinghua", 499, client, FakeLimiter(), strict=True)

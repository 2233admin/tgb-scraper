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


@pytest.mark.parametrize("strict", [False, True])
def test_direct_404_preserves_the_pagination_mode(strict):
    def reply(request):
        assert request.url.path == "/jinghua/499-0"
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        if strict:
            with pytest.raises(httpx.HTTPStatusError) as error:
                scrape.list_codes("jinghua", 499, client, FakeLimiter(), strict=True)
            assert error.value.response.status_code == 404
        else:
            assert scrape.list_codes("jinghua", 499, client, FakeLimiter()) == []


@pytest.mark.parametrize("fallback_status", [200, 404, None])
def test_alternate_pagination_keeps_the_first_error_if_it_cannot_read_the_page(
    fallback_status, monkeypatch,
):
    monkeypatch.setattr(scrape.time, "sleep", lambda _: None)
    paths = iter(["/jinghua/499-0", "/jinghua/499-0", "/jinghua/499/0"])
    first_error = httpx.ReadError("first listing request failed")

    def reply(request):
        assert request.url.path == next(paths)
        if request.url.path.endswith("-0"):
            raise first_error
        if fallback_status is None:
            raise httpx.ConnectError("alternate listing request failed")
        return httpx.Response(fallback_status, text='<a href="/a/ABC123/">x</a>')

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        if fallback_status == 200:
            assert scrape.list_codes("jinghua", 499, client, FakeLimiter(), strict=True) == ["ABC123"]
        else:
            with pytest.raises(httpx.ReadError) as error:
                scrape.list_codes("jinghua", 499, client, FakeLimiter(), strict=True)
            assert error.value is first_error
    assert next(paths, None) is None

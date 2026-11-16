"""Unit tests for HTTP transport abstractions and the curl-cffi implementation."""

import asyncio
from dataclasses import dataclass, field
from typing import Any, cast

import pytest
from curl_cffi.requests import AsyncSession

from tests.mocks.http_transport import MockHttpTransport
from xbox_manager.infrastructure.microsoft.transport import (
    DEFAULT_CHROME_USER_AGENT,
    CaseInsensitiveDict,
    CurlCffiTransport,
    HttpResponseDTO,
    HttpTransportProtocol,
)


@dataclass(slots=True)
class _FakeCurlResponse:
    status_code: int
    headers: dict[str, str] = field(default_factory=dict)
    text: str = ""
    cookies: dict[str, str] = field(default_factory=dict)
    url: str = ""


class _FakeAsyncSession:
    def __init__(self, response: _FakeCurlResponse) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []
        self.closed = False

    async def request(self, method: str, url: str, **kwargs: Any) -> _FakeCurlResponse:
        self.calls.append({"method": method, "url": url, **kwargs})
        return self.response

    async def close(self) -> None:
        self.closed = True


@pytest.mark.unit
class TestHttpResponseDTO:
    """Verify response defaults and field assignment."""

    def test_defaults_are_empty(self) -> None:
        response = HttpResponseDTO(status_code=200)

        assert response.headers == {}
        assert response.text == ""
        assert response.cookies == {}
        assert response.url == ""

    def test_stores_all_response_fields(self) -> None:
        response = HttpResponseDTO(
            status_code=302,
            headers={"Location": "https://login.live.com/"},
            text="body",
            cookies={".ASPXAUTH": "value"},
            url="https://login.live.com/post",
        )

        assert response.status_code == 302
        assert response.headers["Location"] == "https://login.live.com/"
        assert response.text == "body"
        assert response.cookies[".ASPXAUTH"] == "value"
        assert response.url == "https://login.live.com/post"


@pytest.mark.unit
class TestHttpTransportProtocol:
    """Verify both transports structurally satisfy the transport port."""

    def test_mock_transport_satisfies_protocol(self) -> None:
        assert isinstance(MockHttpTransport(), HttpTransportProtocol)

    def test_curl_transport_satisfies_protocol(self) -> None:
        transport = CurlCffiTransport()

        try:
            assert isinstance(transport, HttpTransportProtocol)
        finally:
            asyncio.run(transport.close())


@pytest.mark.unit
class TestMockHttpTransport:
    """Verify queued responses are returned in order and requests are recorded."""

    def test_returns_queued_responses_in_order(self) -> None:
        first = HttpResponseDTO(status_code=200, text="one")
        second = HttpResponseDTO(status_code=201, text="two")
        transport = MockHttpTransport([first, second])

        assert asyncio.run(transport.request("GET", "https://example.test/a")) is first
        assert asyncio.run(transport.request("GET", "https://example.test/b")) is second

    def test_records_request_arguments(self) -> None:
        transport = MockHttpTransport([HttpResponseDTO(status_code=200)])

        asyncio.run(
            transport.request(
                "POST",
                "https://login.live.com/post",
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                data="login=user",
                cookies={"MSPRequ": "abc"},
                follow_redirects=True,
                timeout=5.0,
            )
        )

        assert transport.requests == [
            {
                "method": "POST",
                "url": "https://login.live.com/post",
                "headers": {"Content-Type": "application/x-www-form-urlencoded"},
                "data": "login=user",
                "cookies": {"MSPRequ": "abc"},
                "follow_redirects": True,
                "timeout": 5.0,
            }
        ]

    def test_records_defaults_when_no_optional_arguments_are_supplied(self) -> None:
        transport = MockHttpTransport([HttpResponseDTO(status_code=200)])

        asyncio.run(transport.request("GET", "https://example.test/"))

        assert transport.requests[0]["headers"] == {}
        assert transport.requests[0]["cookies"] == {}
        assert transport.requests[0]["data"] is None
        assert transport.requests[0]["follow_redirects"] is False
        assert transport.requests[0]["timeout"] == 30.0

    def test_starts_with_empty_response_queue(self) -> None:
        transport = MockHttpTransport()

        assert list(transport.responses) == []
        assert transport.requests == []

    def test_raises_when_queue_is_exhausted(self) -> None:
        transport = MockHttpTransport()

        with pytest.raises(RuntimeError, match="no queued response"):
            asyncio.run(transport.request("GET", "https://example.test/"))


@pytest.mark.unit
class TestCurlCffiTransport:
    """Verify curl-cffi responses are mapped onto the transport DTO."""

    def test_defaults_to_chrome_impersonation(self) -> None:
        transport = CurlCffiTransport()

        try:
            assert transport.impersonate == "chrome131"
        finally:
            asyncio.run(transport.close())

    def test_accepts_custom_impersonation_profile(self) -> None:
        transport = CurlCffiTransport(impersonate="chrome124")

        try:
            assert transport.impersonate == "chrome124"
        finally:
            asyncio.run(transport.close())

    def test_close_is_safe_without_an_active_session(self) -> None:
        transport = CurlCffiTransport()

        asyncio.run(transport.close())
        asyncio.run(transport.close())

        assert transport._session is None

    def test_rebinds_session_after_the_event_loop_changes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        created: list[_FakeAsyncSession] = []

        def build_session(*_args: Any, **_kwargs: Any) -> _FakeAsyncSession:
            session = _FakeAsyncSession(_FakeCurlResponse(status_code=200))
            created.append(session)
            return session

        monkeypatch.setattr(
            "xbox_manager.infrastructure.microsoft.transport.AsyncSession", build_session
        )
        transport = CurlCffiTransport()

        asyncio.run(transport.request("GET", "https://example.test/one"))
        asyncio.run(transport.request("GET", "https://example.test/two"))

        assert len(created) == 2
        assert created[0] is not created[1]
        asyncio.run(transport.close())
        assert created[1].closed is True

    def test_maps_response_onto_dto(self) -> None:
        fake_response = _FakeCurlResponse(
            status_code=302,
            headers={"Location": "https://login.live.com/"},
            text="<html></html>",
            cookies={".ASPXAUTH": "aspx", "MSPAuth": "auth"},
            url="https://login.live.com/post",
        )
        fake_session = _FakeAsyncSession(fake_response)
        transport = CurlCffiTransport()
        transport._session = cast(AsyncSession[Any], fake_session)

        try:
            result = asyncio.run(transport.request("get", "https://login.live.com/post"))
        finally:
            asyncio.run(transport.close())

        assert result == HttpResponseDTO(
            status_code=302,
            headers={"Location": "https://login.live.com/"},
            text="<html></html>",
            cookies={".ASPXAUTH": "aspx", "MSPAuth": "auth"},
            url="https://login.live.com/post",
        )
        assert fake_session.closed is True

    def test_uppercases_method_and_forwards_arguments(self) -> None:
        fake_session = _FakeAsyncSession(_FakeCurlResponse(status_code=200))
        transport = CurlCffiTransport()
        transport._session = cast(AsyncSession[Any], fake_session)

        try:
            asyncio.run(
                transport.request(
                    "post",
                    "https://login.live.com/post",
                    headers={"Referer": "https://login.live.com/"},
                    data="login=user",
                    cookies={"MSPRequ": "abc"},
                    follow_redirects=True,
                    timeout=7.5,
                )
            )
        finally:
            asyncio.run(transport.close())

        call = fake_session.calls[0]
        assert call["method"] == "POST"
        assert call["url"] == "https://login.live.com/post"
        assert call["headers"] == {
            "Referer": "https://login.live.com/",
            "User-Agent": DEFAULT_CHROME_USER_AGENT,
            "Cookie": "MSPRequ=abc",
        }
        assert call["data"] == "login=user"
        assert "cookies" not in call
        assert call["allow_redirects"] is True
        assert call["timeout"] == 7.5

    def test_cookies_are_serialized_into_a_request_header(self) -> None:
        fake_session = _FakeAsyncSession(_FakeCurlResponse(status_code=200))
        transport = CurlCffiTransport()
        transport._session = cast(AsyncSession[Any], fake_session)

        try:
            asyncio.run(
                transport.request(
                    "GET",
                    "https://login.live.com/",
                    cookies={"MSPRequ": "abc", "MSPAuth": "def"},
                )
            )
        finally:
            asyncio.run(transport.close())

        call = fake_session.calls[0]
        assert call["headers"]["Cookie"] == "MSPRequ=abc; MSPAuth=def"
        assert "cookies" not in call

    def test_close_sync_releases_the_cached_session(self) -> None:
        fake_session = _FakeAsyncSession(_FakeCurlResponse(status_code=200))
        transport = CurlCffiTransport()
        transport._session = cast(AsyncSession[Any], fake_session)

        transport.close_sync()

        assert transport._session is None
        assert transport._session_loop is None
        assert fake_session.closed is True


@pytest.mark.unit
class TestCaseInsensitiveDict:
    """Verify RFC 9110 compliant header lookups across key casing."""

    def test_lookup_is_case_insensitive(self) -> None:
        headers = CaseInsensitiveDict({"Location": "https://login.live.com/"})

        assert headers["location"] == "https://login.live.com/"
        assert headers["Location"] == "https://login.live.com/"
        assert headers["LOCATION"] == "https://login.live.com/"
        assert headers.get("LoCaTiOn") == "https://login.live.com/"

    def test_membership_operator_is_case_insensitive(self) -> None:
        headers = CaseInsensitiveDict({"Retry-After": "45"})

        assert "retry-after" in headers
        assert "Retry-After" in headers
        assert "RETRY-AFTER" in headers
        assert "location" not in headers
        assert "X-Bogus" not in headers

    def test_get_returns_default_for_missing_key(self) -> None:
        headers = CaseInsensitiveDict({"Location": "https://login.live.com/"})

        assert headers.get("X-Missing") is None
        assert headers.get("X-Missing", "fallback") == "fallback"

    def test_len_counts_unique_case_insensitive_keys(self) -> None:
        headers = CaseInsensitiveDict()

        headers["Location"] = "first"
        headers["LOCATION"] = "second"

        assert len(headers) == 1
        assert headers["location"] == "second"

    def test_keys_values_and_items_are_exposed(self) -> None:
        headers = CaseInsensitiveDict({"Location": "https://login.live.com/", "Retry-After": "45"})

        assert set(headers.keys()) == {"Location", "Retry-After"}
        assert set(headers.values()) == {"https://login.live.com/", "45"}
        assert set(headers.items()) == {
            ("Location", "https://login.live.com/"),
            ("Retry-After", "45"),
        }
        assert dict(headers) == {
            "Location": "https://login.live.com/",
            "Retry-After": "45",
        }

    def test_copy_preserves_values_but_not_shared_state(self) -> None:
        headers = CaseInsensitiveDict({"Location": "https://login.live.com/"})

        copied = headers.copy()
        copied["Retry-After"] = "45"

        assert isinstance(copied, CaseInsensitiveDict)
        assert copied["LOCATION"] == "https://login.live.com/"
        assert copied["retry-after"] == "45"
        assert "Retry-After" not in headers
        assert len(headers) == 1

    def test_missing_key_raises_key_error(self) -> None:
        headers = CaseInsensitiveDict()

        with pytest.raises(KeyError):
            headers["location"]


@pytest.mark.unit
class TestCaseInsensitiveResponseHeaders:
    """Verify response DTO headers behave case-insensitively regardless of source casing."""

    def test_headers_are_case_insensitive_dict(self) -> None:
        response = HttpResponseDTO(status_code=302, headers={"Location": "https://login.live.com/"})

        assert isinstance(response.headers, CaseInsensitiveDict)
        assert response.headers["location"] == "https://login.live.com/"
        assert response.headers["Location"] == "https://login.live.com/"
        assert response.headers.get("LOCATION") == "https://login.live.com/"

    def test_mixed_case_construction_still_resolves_lowercase_lookup(self) -> None:
        response = HttpResponseDTO(
            status_code=429,
            headers={"Retry-After": "45", "LOCATION": "https://login.live.com/"},
        )

        assert response.headers["retry-after"] == "45"
        assert response.headers["location"] == "https://login.live.com/"
        assert response.get_header("RETRY-AFTER") == "45"
        assert response.get_header("Location") == "https://login.live.com/"

    def test_get_header_falls_back_when_absent(self) -> None:
        response = HttpResponseDTO(status_code=200, headers={"Content-Type": "text/html"})

        assert response.get_header("Location", "fallback") == "fallback"
        assert response.get_header("Location") is None

    def test_mock_transport_lowercases_response_headers(self) -> None:
        transport = MockHttpTransport(
            [
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": "https://login.live.com/", "Retry-After": "45"},
                )
            ]
        )

        response = asyncio.run(transport.request("GET", "https://login.live.com/"))

        assert list(response.headers) == ["location", "retry-after"]
        assert response.headers["Location"] == "https://login.live.com/"
        assert response.headers["LOCATION"] == "https://login.live.com/"
        assert response.headers["Retry-After"] == "45"
        assert response.headers.get("location") == "https://login.live.com/"

    def test_mock_transport_normalizes_headers_for_every_queued_response(self) -> None:
        transport = MockHttpTransport(
            [
                HttpResponseDTO(status_code=302, headers={"LOCATION": "https://one.test/"}),
                HttpResponseDTO(status_code=429, headers={"Retry-After": "30"}),
            ]
        )

        first = asyncio.run(transport.request("GET", "https://one.test/"))
        second = asyncio.run(transport.request("GET", "https://two.test/"))

        assert dict(first.headers) == {"location": "https://one.test/"}
        assert dict(second.headers) == {"retry-after": "30"}

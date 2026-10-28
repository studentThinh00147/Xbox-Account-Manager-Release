"""Unit tests for the Microsoft login, web auth, and silent delegation flow."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from typing import Any
from urllib.parse import parse_qs

import pytest

from tests.mocks.http_transport import MockHttpTransport
from xbox_manager.core.exceptions import (
    AccessDeniedError,
    AccountRestrictedError,
    AuthenticationError,
    BalanceApiUnavailableError,
    RateLimitedError,
    StepUpRequiredError,
    TokenExpiredError,
    UntrustedRedirectError,
)
from xbox_manager.infrastructure.microsoft.auth_flow import (
    LOGIN_URL,
    MicrosoftAuthFlow,
)
from xbox_manager.infrastructure.microsoft.cooldown import HostCooldownTracker
from xbox_manager.infrastructure.microsoft.jitter import JitterPolicy, JitterStage
from xbox_manager.infrastructure.microsoft.transport import (
    HttpResponseDTO,
)

PPFT_TOKEN = "PPFT!Token&Value"
URL_POST = "https://login.live.com/ppsecure/post.srf?client_id=000000004C12AE6F"
REDIRECT_URI = "https://login.live.com/oauth20_desktop.srf"


class RecordingJitter(JitterPolicy):
    def __init__(self) -> None:
        super().__init__(enabled=False)
        self.applied: list[JitterStage] = []

    async def apply_jitter(self, stage: JitterStage) -> float:
        self.applied.append(stage)
        return await super().apply_jitter(stage)


def _login_page(server_data: dict[str, Any]) -> str:
    return f"<html><script>var ServerData = {json.dumps(server_data)};</script></html>"


def _login_response(
    cookies: dict[str, str] | None = None,
    status_code: int = 200,
    server_data: dict[str, Any] | None = None,
) -> HttpResponseDTO:
    data = (
        server_data
        if server_data is not None
        else {
            "sFTTag": f'<input type="hidden" name="PPFT" value="{PPFT_TOKEN}" />',
            "urlPost": URL_POST,
        }
    )
    return HttpResponseDTO(
        status_code=status_code,
        headers={},
        text=_login_page(data),
        cookies=cookies or {},
        url=LOGIN_URL,
    )


def _flow(responses: list[HttpResponseDTO]) -> tuple[MicrosoftAuthFlow, MockHttpTransport]:
    transport = MockHttpTransport(responses)
    return MicrosoftAuthFlow(transport, RecordingJitter()), transport


@pytest.mark.unit
class TestInitializeLoginSession:
    """Verify step 1 extracts PPFT, urlPost, and base cookies."""

    def test_returns_ppft_url_post_and_cookies(self) -> None:
        flow, transport = _flow([_login_response(cookies={"MSPRequ": "requ", "uaid": "uaid-1"})])

        ppft, url_post, cookies = asyncio.run(flow.initialize_login_session())

        assert ppft == PPFT_TOKEN
        assert url_post == URL_POST
        assert cookies == {"MSPRequ": "requ", "uaid": "uaid-1"}
        assert transport.requests[0]["method"] == "GET"
        assert transport.requests[0]["url"] == LOGIN_URL

    def test_raises_authentication_error_when_page_has_no_server_data(self) -> None:
        flow, _transport = _flow(
            [HttpResponseDTO(status_code=200, text="<html>blocked</html>", url=LOGIN_URL)]
        )

        with pytest.raises(AuthenticationError, match="khởi tạo phiên"):
            asyncio.run(flow.initialize_login_session())

    def test_raises_authentication_error_when_ppft_is_missing(self) -> None:
        flow, _transport = _flow(
            [_login_response(server_data={"sFTTag": "<input />", "urlPost": URL_POST})]
        )

        with pytest.raises(AuthenticationError, match="khởi tạo phiên"):
            asyncio.run(flow.initialize_login_session())

    def test_raises_rate_limited_with_retry_after_seconds(self) -> None:
        flow, _transport = _flow(
            [HttpResponseDTO(status_code=429, headers={"Retry-After": "45"}, url=LOGIN_URL)]
        )

        with pytest.raises(RateLimitedError) as error:
            asyncio.run(flow.initialize_login_session())

        assert error.value.retry_after_seconds == 45

    def test_raises_rate_limited_without_numeric_retry_after(self) -> None:
        flow, _transport = _flow(
            [HttpResponseDTO(status_code=429, headers={"Retry-After": "later"}, url=LOGIN_URL)]
        )

        with pytest.raises(RateLimitedError) as error:
            asyncio.run(flow.initialize_login_session())

        assert error.value.retry_after_seconds is None

    def test_raises_rate_limited_without_retry_after_header(self) -> None:
        flow, _transport = _flow([HttpResponseDTO(status_code=429, url=LOGIN_URL)])

        with pytest.raises(RateLimitedError) as error:
            asyncio.run(flow.initialize_login_session())

        assert error.value.retry_after_seconds is None

    def test_parses_http_date_retry_after(self) -> None:
        retry_at = datetime.now(UTC) + timedelta(seconds=45)
        retry_header = format_datetime(retry_at, usegmt=True)
        flow, _transport = _flow(
            [HttpResponseDTO(status_code=429, headers={"Retry-After": retry_header}, url=LOGIN_URL)]
        )

        with pytest.raises(RateLimitedError) as error:
            asyncio.run(flow.initialize_login_session())

        assert error.value.retry_after_seconds is not None
        assert 40 <= error.value.retry_after_seconds <= 46

    def test_forbidden_status_raises_access_denied_and_activates_cooldown(self) -> None:
        tracker = HostCooldownTracker(default_cooldown_seconds=120)
        flow = MicrosoftAuthFlow(
            MockHttpTransport([HttpResponseDTO(status_code=403, url=LOGIN_URL)]),
            RecordingJitter(),
            tracker,
        )

        with pytest.raises(AccessDeniedError, match="từ chối"):
            asyncio.run(flow.initialize_login_session())

        assert tracker.is_blocked(LOGIN_URL) is True
        assert tracker.status_code(LOGIN_URL) == 403

    def test_rate_limit_cooldown_blocks_next_request(self) -> None:
        transport = MockHttpTransport(
            [HttpResponseDTO(status_code=429, headers={"Retry-After": "30"}, url=LOGIN_URL)]
        )
        tracker = HostCooldownTracker()
        flow = MicrosoftAuthFlow(transport, RecordingJitter(), tracker)

        with pytest.raises(RateLimitedError):
            asyncio.run(flow.initialize_login_session())
        with pytest.raises(RateLimitedError) as error:
            asyncio.run(flow.initialize_login_session())

        assert len(transport.requests) == 1
        assert error.value.retry_after_seconds is not None
        assert error.value.retry_after_seconds > 0

    def test_raises_balance_api_unavailable_on_server_error(self) -> None:
        flow, _transport = _flow([HttpResponseDTO(status_code=503, url=LOGIN_URL)])

        with pytest.raises(BalanceApiUnavailableError, match="không phản hồi"):
            asyncio.run(flow.initialize_login_session())


@pytest.mark.unit
class TestAuthenticateCredentials:
    """Verify step 2 response handling for every Microsoft outcome."""

    def test_happy_path_merges_session_cookies(self) -> None:
        flow, transport = _flow(
            [
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": f"{REDIRECT_URI}#access_token=token"},
                    cookies={".ASPXAUTH": "aspx", "MSPAuth": "auth", "MSPOK": "ok"},
                    url=URL_POST,
                )
            ]
        )

        cookies = asyncio.run(
            flow.authenticate_credentials(
                "gamer@outlook.com",
                "Secret!234",
                PPFT_TOKEN,
                URL_POST,
                {"MSPRequ": "requ"},
            )
        )

        assert cookies == {
            "MSPRequ": "requ",
            ".ASPXAUTH": "aspx",
            "MSPAuth": "auth",
            "MSPOK": "ok",
        }
        request = transport.requests[0]
        assert request["method"] == "POST"
        assert request["url"] == URL_POST
        assert request["cookies"] == {"MSPRequ": "requ"}
        assert request["headers"] == {
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": LOGIN_URL,
        }
        payload = parse_qs(str(request["data"]))
        assert payload["login"] == ["gamer@outlook.com"]
        assert payload["loginfmt"] == ["gamer@outlook.com"]
        assert payload["passwd"] == ["Secret!234"]
        assert payload["PPFT"] == [PPFT_TOKEN]

    def test_uses_response_url_when_location_header_is_absent(self) -> None:
        flow, _transport = _flow(
            [
                HttpResponseDTO(
                    status_code=302,
                    cookies={".ASPXAUTH": "aspx"},
                    url=f"{REDIRECT_URI}#access_token=token",
                )
            ]
        )

        cookies = asyncio.run(
            flow.authenticate_credentials("a@b.com", "p", PPFT_TOKEN, URL_POST, {})
        )

        assert cookies == {".ASPXAUTH": "aspx"}

    @pytest.mark.parametrize(
        "destination",
        [
            "https://login.live.com/identity/confirm?ru=1",
            "https://login.live.com/ABUSE?ru=1",
        ],
    )
    def test_redirect_to_identity_confirmation_is_restricted(self, destination: str) -> None:
        flow, _transport = _flow(
            [HttpResponseDTO(status_code=302, headers={"Location": destination}, url=URL_POST)]
        )

        with pytest.raises(AccountRestrictedError, match="bị khóa"):
            asyncio.run(flow.authenticate_credentials("a@b.com", "p", PPFT_TOKEN, URL_POST, {}))

    def test_wrong_password_raises_authentication_error(self) -> None:
        flow, _transport = _flow(
            [
                _login_response(
                    server_data={
                        "fHasError": True,
                        "sErrTxt": "The password you entered is incorrect.",
                    }
                )
            ]
        )

        with pytest.raises(AuthenticationError, match="Sai tên đăng nhập hoặc mật khẩu"):
            asyncio.run(flow.authenticate_credentials("a@b.com", "wrong", PPFT_TOKEN, URL_POST, {}))

    @pytest.mark.parametrize(
        "error_text",
        [
            "Your account has been locked.",
            "This account is suspended.",
            "Your account is temporarily blocked.",
        ],
    )
    def test_locked_account_message_is_restricted(self, error_text: str) -> None:
        flow, _transport = _flow(
            [_login_response(server_data={"fHasError": True, "sErrTxt": error_text})]
        )

        with pytest.raises(AccountRestrictedError, match="bị khóa"):
            asyncio.run(flow.authenticate_credentials("a@b.com", "p", PPFT_TOKEN, URL_POST, {}))

    @pytest.mark.parametrize("marker", ["urlArkoseEnforcement", "oCaptchaInfo"])
    def test_captcha_challenge_raises_step_up_required(self, marker: str) -> None:
        flow, _transport = _flow(
            [
                HttpResponseDTO(
                    status_code=200,
                    text=f"<html><script>{marker}</script></html>",
                    url=URL_POST,
                )
            ]
        )

        with pytest.raises(StepUpRequiredError, match="CAPTCHA"):
            asyncio.run(flow.authenticate_credentials("a@b.com", "p", PPFT_TOKEN, URL_POST, {}))

    def test_fmhf_continuation_follows_return_url_and_collects_cookies(self) -> None:
        fmhf_page = (
            "<html><form id='fmHF' action='/ppsecure/post.srf?wa=wsignin1.0'>"
            "<input type='hidden' name='ipt' value='IPT-1' />"
            "<input type='hidden' name='pprid' value='PPRID-1' />"
            "<input type='hidden' name='uaid' value='UAID-1' />"
            "</form></html>"
        )
        return_url = "https://account.microsoft.com/auth/complete-silent-delegate-auth"
        flow, transport = _flow(
            [
                HttpResponseDTO(status_code=200, text=fmhf_page, url=URL_POST),
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": return_url},
                    cookies={"WLSSC": "wls"},
                    url="https://login.live.com/ppsecure/post.srf?wa=wsignin1.0",
                ),
                HttpResponseDTO(status_code=200, cookies={"MSPOK": "mspok"}, url=return_url),
            ]
        )
        jitter = flow.jitter

        cookies = asyncio.run(
            flow.authenticate_credentials("a@b.com", "p", PPFT_TOKEN, URL_POST, {"MSPRequ": "requ"})
        )

        assert cookies == {"MSPRequ": "requ", "WLSSC": "wls", "MSPOK": "mspok"}
        continuation = transport.requests[1]
        assert continuation["method"] == "POST"
        assert continuation["url"] == ("https://login.live.com/ppsecure/post.srf?wa=wsignin1.0")
        assert parse_qs(str(continuation["data"])) == {
            "ipt": ["IPT-1"],
            "pprid": ["PPRID-1"],
            "uaid": ["UAID-1"],
        }
        assert transport.requests[2]["method"] == "GET"
        assert transport.requests[2]["url"] == return_url
        assert isinstance(jitter, RecordingJitter)
        assert jitter.applied == [JitterStage.FORM_FILL, JitterStage.NAVIGATION]

    def test_fmhf_continuation_resolves_relative_redirect(self) -> None:
        fmhf_page = (
            "<form id='fmHF' action='/ppsecure/post.srf'>"
            "<input name='ipt' value='1'>"
            "<input name='pprid' value='2'>"
            "<input name='uaid' value='3'>"
            "</form>"
        )
        flow, transport = _flow(
            [
                HttpResponseDTO(status_code=200, text=fmhf_page, url=URL_POST),
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": "/auth/complete"},
                    url="https://login.live.com/ppsecure/post.srf",
                ),
                HttpResponseDTO(status_code=200, url="https://login.live.com/auth/complete"),
            ]
        )

        asyncio.run(flow.authenticate_credentials("a@b.com", "p", PPFT_TOKEN, URL_POST, {}))

        assert transport.requests[2]["url"] == "https://login.live.com/auth/complete"

    def test_fmhf_continuation_without_redirect_returns_cookies(self) -> None:
        fmhf_page = (
            "<form id='fmHF' action='/ppsecure/post.srf'>"
            "<input name='ipt' value='1'>"
            "<input name='pprid' value='2'>"
            "<input name='uaid' value='3'>"
            "</form>"
        )
        flow, transport = _flow(
            [
                HttpResponseDTO(status_code=200, text=fmhf_page, url=URL_POST),
                HttpResponseDTO(status_code=200, cookies={"WLSSC": "wls"}),
            ]
        )

        cookies = asyncio.run(
            flow.authenticate_credentials("a@b.com", "p", PPFT_TOKEN, URL_POST, {})
        )

        assert cookies == {"WLSSC": "wls"}
        assert len(transport.requests) == 2

    def test_fmhf_continuation_rate_limited(self) -> None:
        fmhf_page = (
            "<form id='fmHF' action='/ppsecure/post.srf'>"
            "<input name='ipt' value='1'>"
            "<input name='pprid' value='2'>"
            "<input name='uaid' value='3'>"
            "</form>"
        )
        flow, _transport = _flow(
            [
                HttpResponseDTO(status_code=200, text=fmhf_page, url=URL_POST),
                HttpResponseDTO(status_code=429, headers={"Retry-After": "9"}, url=URL_POST),
            ]
        )

        with pytest.raises(RateLimitedError) as error:
            asyncio.run(flow.authenticate_credentials("a@b.com", "p", PPFT_TOKEN, URL_POST, {}))

        assert error.value.retry_after_seconds == 9

    def test_fmhf_continuation_redirect_failure_is_mapped(self) -> None:
        fmhf_page = (
            "<form id='fmHF' action='/ppsecure/post.srf'>"
            "<input name='ipt' value='1'>"
            "<input name='pprid' value='2'>"
            "<input name='uaid' value='3'>"
            "</form>"
        )
        flow, _transport = _flow(
            [
                HttpResponseDTO(status_code=200, text=fmhf_page, url=URL_POST),
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": "https://account.microsoft.com/done"},
                    url=URL_POST,
                ),
                HttpResponseDTO(status_code=502, url="https://account.microsoft.com/done"),
            ]
        )

        with pytest.raises(BalanceApiUnavailableError):
            asyncio.run(flow.authenticate_credentials("a@b.com", "p", PPFT_TOKEN, URL_POST, {}))

    @pytest.mark.parametrize(
        "destination",
        [
            "https://evil.example/steal",
            "//evil.example/steal",
            "http://account.microsoft.com/done",
            "https://login.live.com@evil.example/steal",
            "https://login.live.com:8443/done",
        ],
    )
    def test_fmhf_continuation_rejects_untrusted_redirect(self, destination: str) -> None:
        fmhf_page = (
            "<form id='fmHF' action='/ppsecure/post.srf'>"
            "<input name='ipt' value='1'>"
            "<input name='pprid' value='2'>"
            "<input name='uaid' value='3'>"
            "</form>"
        )
        flow, transport = _flow(
            [
                HttpResponseDTO(status_code=200, text=fmhf_page, url=URL_POST),
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": destination},
                    cookies={"WLSSC": "wls"},
                    url="https://login.live.com/ppsecure/post.srf",
                ),
            ]
        )

        with pytest.raises(UntrustedRedirectError):
            asyncio.run(
                flow.authenticate_credentials(
                    "a@b.com", "p", PPFT_TOKEN, URL_POST, {"MSPRequ": "requ"}
                )
            )

        assert len(transport.requests) == 2
        assert all("evil.example" not in request["url"] for request in transport.requests)

    def test_incomplete_fmhf_form_raises_authentication_error(self) -> None:
        fmhf_page = (
            "<form id='fmHF' action='/ppsecure/post.srf'><input name='ipt' value='1'></form>"
        )
        flow, _transport = _flow([HttpResponseDTO(status_code=200, text=fmhf_page, url=URL_POST)])

        with pytest.raises(AuthenticationError, match="tiếp tục phiên"):
            asyncio.run(flow.authenticate_credentials("a@b.com", "p", PPFT_TOKEN, URL_POST, {}))

    def test_unrecognized_response_raises_authentication_error(self) -> None:
        flow, _transport = _flow(
            [HttpResponseDTO(status_code=200, text="<html>unknown</html>", url=URL_POST)]
        )

        with pytest.raises(AuthenticationError, match="không hoàn tất"):
            asyncio.run(flow.authenticate_credentials("a@b.com", "p", PPFT_TOKEN, URL_POST, {}))

    def test_server_error_raises_balance_api_unavailable(self) -> None:
        flow, _transport = _flow([HttpResponseDTO(status_code=500, url=URL_POST)])

        with pytest.raises(BalanceApiUnavailableError):
            asyncio.run(flow.authenticate_credentials("a@b.com", "p", PPFT_TOKEN, URL_POST, {}))


@pytest.mark.unit
class TestAcquirePifdToken:
    """Verify step 3 silent delegation token extraction and failure mapping."""

    @staticmethod
    def _delegate_response(token: str = "PIFD.token", expires_in: str = "86400") -> HttpResponseDTO:
        location = (
            "https://account.microsoft.com/auth/complete-silent-delegate-auth"
            f"#access_token={token}&token_type=bearer&expires_in={expires_in}"
        )
        return HttpResponseDTO(status_code=302, headers={"Location": location})

    def test_returns_token_and_lifetime(self) -> None:
        flow, transport = _flow([self._delegate_response()])

        token, lifetime = asyncio.run(flow.acquire_pifd_token({"MSPAuth": "auth"}))

        assert token == "PIFD.token"
        assert lifetime == 86400
        url = transport.requests[0]["url"]
        assert "client_id=000000000004773A" in url
        assert "prompt=none" in url
        assert "response_type=token" in url
        assert transport.requests[0]["cookies"] == {"MSPAuth": "auth"}

    def test_defaults_to_24_hours_when_expiry_is_absent(self) -> None:
        location = (
            "https://account.microsoft.com/auth/complete-silent-delegate-auth"
            "#access_token=PIFD.token&token_type=bearer"
        )
        flow, _transport = _flow([HttpResponseDTO(status_code=302, headers={"Location": location})])

        token, lifetime = asyncio.run(flow.acquire_pifd_token({}))

        assert token == "PIFD.token"
        assert lifetime == 86400

    def test_uses_response_url_when_location_header_is_absent(self) -> None:
        flow, _transport = _flow(
            [
                HttpResponseDTO(
                    status_code=302,
                    url=(
                        "https://account.microsoft.com/auth/complete-silent-delegate-auth"
                        "#access_token=PIFD.from-url&expires_in=3600"
                    ),
                )
            ]
        )

        token, lifetime = asyncio.run(flow.acquire_pifd_token({}))

        assert token == "PIFD.from-url"
        assert lifetime == 3600

    def test_invalid_expiry_raises_authentication_error(self) -> None:
        flow, _transport = _flow([self._delegate_response(expires_in="soon")])

        with pytest.raises(AuthenticationError, match="thời hạn token"):
            asyncio.run(flow.acquire_pifd_token({}))

    def test_redirect_to_login_page_raises_token_expired(self) -> None:
        flow, _transport = _flow(
            [
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": "https://login.live.com/login.srf?wa=wsignin1.0"},
                )
            ]
        )

        with pytest.raises(TokenExpiredError, match="hết hạn"):
            asyncio.run(flow.acquire_pifd_token({}))

    def test_unauthorized_status_raises_token_expired(self) -> None:
        flow, _transport = _flow([HttpResponseDTO(status_code=401)])

        with pytest.raises(TokenExpiredError, match="hết hạn"):
            asyncio.run(flow.acquire_pifd_token({}))

    def test_forbidden_status_raises_access_denied(self) -> None:
        flow, _transport = _flow([HttpResponseDTO(status_code=403)])

        with pytest.raises(AccessDeniedError, match="từ chối"):
            asyncio.run(flow.acquire_pifd_token({}))

    def test_identity_confirmation_raises_restricted(self) -> None:
        flow, _transport = _flow(
            [
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": "https://login.live.com/identity/confirm?ru=1"},
                )
            ]
        )

        with pytest.raises(AccountRestrictedError, match="bị khóa"):
            asyncio.run(flow.acquire_pifd_token({}))

    def test_arkose_redirect_raises_step_up_required(self) -> None:
        flow, _transport = _flow(
            [
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": "https://login.live.com/arkose/challenge"},
                )
            ]
        )

        with pytest.raises(StepUpRequiredError, match="CAPTCHA"):
            asyncio.run(flow.acquire_pifd_token({}))

    def test_captcha_marker_in_body_raises_step_up_required(self) -> None:
        flow, _transport = _flow(
            [HttpResponseDTO(status_code=200, text="<html>CAPTCHA required</html>")]
        )

        with pytest.raises(StepUpRequiredError, match="CAPTCHA"):
            asyncio.run(flow.acquire_pifd_token({}))

    def test_unknown_redirect_raises_authentication_error(self) -> None:
        flow, _transport = _flow(
            [
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": "https://login.live.com/unexpected"},
                )
            ]
        )

        with pytest.raises(AuthenticationError, match="cấp token"):
            asyncio.run(flow.acquire_pifd_token({}))

    def test_rate_limited_delegation(self) -> None:
        flow, _transport = _flow([HttpResponseDTO(status_code=429, headers={"Retry-After": "120"})])

        with pytest.raises(RateLimitedError) as error:
            asyncio.run(flow.acquire_pifd_token({}))

        assert error.value.retry_after_seconds == 120

    def test_server_error_raises_balance_api_unavailable(self) -> None:
        flow, _transport = _flow([HttpResponseDTO(status_code=504)])

        with pytest.raises(BalanceApiUnavailableError):
            asyncio.run(flow.acquire_pifd_token({}))


@pytest.mark.unit
class TestExchangeAmcJwt:
    """Verify the manually followed AMC redirect chain never leaks cookies."""

    def test_valid_microsoft_redirect_returns_jwt(self) -> None:
        flow, transport = _flow(
            [
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": "https://login.live.com/auth/complete"},
                    cookies={"AMCSecAuthJWT": "amc-token"},
                    url="https://account.microsoft.com/",
                )
            ]
        )

        token, cookies = asyncio.run(flow.exchange_amc_jwt({"MSPAuth": "auth"}))

        assert token == "amc-token"
        assert cookies["AMCSecAuthJWT"] == "amc-token"
        assert transport.requests[0]["url"] == "https://account.microsoft.com/"

    def test_follows_allowed_redirect_before_collecting_jwt(self) -> None:
        flow, transport = _flow(
            [
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": "https://login.live.com/auth/complete"},
                    url="https://account.microsoft.com/",
                ),
                HttpResponseDTO(
                    status_code=200,
                    cookies={"AMCSecAuthJWT": "amc-token"},
                    url="https://login.live.com/auth/complete",
                ),
            ]
        )

        token, _cookies = asyncio.run(flow.exchange_amc_jwt({"MSPAuth": "auth"}))

        assert token == "amc-token"
        assert transport.requests[1]["url"] == "https://login.live.com/auth/complete"

    @pytest.mark.parametrize(
        "destination",
        [
            "https://evil.example/steal",
            "//evil.example/steal",
            "http://account.microsoft.com/done",
            "https://account.microsoft.com@evil.example/steal",
            "https://account.microsoft.com:8443/done",
        ],
    )
    def test_rejects_untrusted_redirect_without_forwarding_cookies(self, destination: str) -> None:
        flow, transport = _flow(
            [
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": destination},
                    url="https://account.microsoft.com/",
                )
            ]
        )

        with pytest.raises(UntrustedRedirectError):
            asyncio.run(flow.exchange_amc_jwt({"MSPAuth": "secret"}))

        assert len(transport.requests) == 1
        assert transport.requests[0]["cookies"] == {"MSPAuth": "secret"}

    def test_activates_cooldown_on_rate_limit(self) -> None:
        tracker = HostCooldownTracker()
        flow = MicrosoftAuthFlow(
            MockHttpTransport(
                [HttpResponseDTO(status_code=429, url="https://account.microsoft.com/")]
            ),
            RecordingJitter(),
            tracker,
        )

        with pytest.raises(RateLimitedError):
            asyncio.run(flow.exchange_amc_jwt({}))

        assert tracker.is_blocked("https://account.microsoft.com/") is True

    def test_activates_cooldown_on_access_denied(self) -> None:
        tracker = HostCooldownTracker()
        flow = MicrosoftAuthFlow(
            MockHttpTransport(
                [HttpResponseDTO(status_code=403, url="https://account.microsoft.com/")]
            ),
            RecordingJitter(),
            tracker,
        )

        with pytest.raises(AccessDeniedError):
            asyncio.run(flow.exchange_amc_jwt({}))

        assert tracker.is_blocked("https://account.microsoft.com/") is True


@pytest.mark.unit
class TestAuthFlowConstruction:
    """Verify default jitter wiring."""

    def test_defaults_to_enabled_jitter_policy(self) -> None:
        flow = MicrosoftAuthFlow(MockHttpTransport())

        assert isinstance(flow.jitter, JitterPolicy)
        assert flow.jitter.enabled is True

"""Integration tests for the Microsoft balance adapter and its 3-tier lifecycle."""

import asyncio
import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tests.mocks.http_transport import MockHttpTransport
from xbox_manager.core.entities import Account
from xbox_manager.core.exceptions import (
    AccessDeniedError,
    AccountRestrictedError,
    AuthenticationError,
    BalanceApiUnavailableError,
    InvalidBalancePayloadError,
    RateLimitedError,
    TokenExpiredError,
)
from xbox_manager.core.protocols import SecretStoreProtocol, SessionHarvesterProtocol
from xbox_manager.core.value_objects import AuthState, BalanceSource
from xbox_manager.infrastructure.microsoft.balance_adapter import (
    ADDRESS_URL,
    BALANCE_URL,
    TRANSACTIONS_URL,
    MicrosoftBalanceAdapter,
)
from xbox_manager.infrastructure.microsoft.cooldown import HostCooldownTracker
from xbox_manager.infrastructure.microsoft.jitter import JitterPolicy, JitterStage
from xbox_manager.infrastructure.microsoft.session import MicrosoftSessionData
from xbox_manager.infrastructure.microsoft.transport import HttpResponseDTO
from xbox_manager.infrastructure.security.dpapi_store import DevFallbackSecretStore

LOGIN_URL = "https://login.live.com/oauth20_authorize.srf"
URL_POST = "https://login.live.com/ppsecure/post.srf?client_id=000000004C12AE6F"
PASSWORD = "Secret!234"
HARVESTED_COOKIES = {
    ".ASPXAUTH": "harvested-aspx",
    "WLSSC": "harvested-wls",
    "MSPAuth": "harvested-auth",
}


class MockHarvester:
    """Session harvester double recording credential hand-offs."""

    def __init__(self, cookies: dict[str, str] | None = None) -> None:
        self.cookies = cookies if cookies is not None else dict(HARVESTED_COOKIES)
        self.calls: list[tuple[str, str]] = []
        self.close_count = 0

    async def harvest_session(self, identifier: str, password: str) -> dict[str, str]:
        """Record the credentials and return the configured cookie jar."""
        self.calls.append((identifier, password))
        return dict(self.cookies)

    async def close(self) -> None:
        """Track explicit resource cleanup."""
        self.close_count += 1


class RecordingJitter(JitterPolicy):
    def __init__(self) -> None:
        super().__init__(enabled=False)
        self.applied: list[JitterStage] = []

    async def apply_jitter(self, stage: JitterStage) -> float:
        self.applied.append(stage)
        return await super().apply_jitter(stage)


class BrokenDecryptSecretStore:
    def encrypt(self, plaintext: bytes) -> bytes:
        return plaintext

    def decrypt(self, ciphertext: bytes) -> bytes:
        raise UnicodeDecodeError("utf-8", ciphertext, 0, 1, "invalid start byte")

    def is_available(self) -> bool:
        return True


def _login_page_html() -> str:
    server_data = {
        "sFTTag": '<input type="hidden" name="PPFT" value="PPFT-1" />',
        "urlPost": URL_POST,
    }
    return f"<html><script>var ServerData = {json.dumps(server_data)};</script></html>"


def _login_page() -> HttpResponseDTO:
    return HttpResponseDTO(
        status_code=200,
        text=_login_page_html(),
        cookies={"MSPRequ": "requ", "uaid": "uaid-1"},
        url=LOGIN_URL,
    )


def _authenticated_page() -> HttpResponseDTO:
    return HttpResponseDTO(
        status_code=302,
        headers={"Location": "https://login.live.com/oauth20_desktop.srf#access_token=a"},
        cookies={".ASPXAUTH": "aspx", "MSPAuth": "auth", "WLSSC": "wls"},
        url=URL_POST,
    )


def _delegate(token: str = "PIFD.new", expires_in: int = 86400) -> HttpResponseDTO:
    location = (
        "https://account.microsoft.com/auth/complete-silent-delegate-auth"
        f"#access_token={token}&token_type=bearer&expires_in={expires_in}"
    )
    return HttpResponseDTO(status_code=302, headers={"Location": location})


def _json(payload: Any, status_code: int = 200) -> HttpResponseDTO:
    return HttpResponseDTO(status_code=status_code, text=json.dumps(payload))


def _instrument(balance: Any, currency: Any = "USD") -> dict[str, Any]:
    return {
        "paymentMethod": {"paymentMethodType": "stored_value"},
        "details": {"balance": balance, "currency": currency},
    }


def _stored_session_blob(
    store: SecretStoreProtocol,
    token: str = "PIFD.cached",
    expires_in: int = 3600,
    cookies: dict[str, str] | None = None,
    country_code: str | None = None,
) -> bytes:
    session = MicrosoftSessionData(
        cookies=cookies if cookies is not None else {"MSPAuth": "auth"},
        pifd_token=token,
        pifd_expires_at=(datetime.now(UTC) + timedelta(seconds=expires_in)).isoformat(),
        country_code=country_code,
    )
    return store.encrypt(session.serialize())


def _adapter(
    store: SecretStoreProtocol,
    responses: list[HttpResponseDTO],
    jitter: JitterPolicy | None = None,
    harvester: SessionHarvesterProtocol | None = None,
    cooldown_tracker: HostCooldownTracker | None = None,
    auto_enrich_profile: bool = False,
) -> tuple[MicrosoftBalanceAdapter, MockHttpTransport]:
    transport = MockHttpTransport([*responses, _json([])])
    return (
        MicrosoftBalanceAdapter(
            store,
            transport,
            jitter or RecordingJitter(),
            harvester=harvester,
            cooldown_tracker=cooldown_tracker,
            auto_enrich_profile=auto_enrich_profile,
        ),
        transport,
    )


def _password(store: SecretStoreProtocol) -> bytes:
    return store.encrypt(PASSWORD.encode("utf-8"))


def _read_stored_session(store: SecretStoreProtocol, account: Account) -> MicrosoftSessionData:
    assert account.encrypted_secret_blob is not None
    return MicrosoftSessionData.deserialize(store.decrypt(account.encrypted_secret_blob))


@pytest.mark.integration
class TestFastPathLifecycle:
    """Verify tier 1 reuses a cached PIFD token within a single request."""

    def test_cached_token_skips_login_and_delegation(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="cached@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        adapter, transport = _adapter(mock_secret_store, [_json([_instrument("12.75", "usd")])])

        result = asyncio.run(adapter.fetch_balance(account))

        assert result == (12.75, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API)
        assert len(transport.requests) == 2
        assert transport.requests[0]["url"] == BALANCE_URL
        assert transport.requests[0]["headers"]["Authorization"] == "MSADELEGATE1.0=PIFD.cached"
        assert account.auth_state is AuthState.AUTHENTICATED

    def test_fast_path_persists_refreshed_session_blob(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="cached@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store, country_code="US"),
        )
        adapter, _transport = _adapter(mock_secret_store, [_json([_instrument("5.00")])])

        asyncio.run(adapter.fetch_balance(account))

        stored = _read_stored_session(mock_secret_store, account)
        assert stored.pifd_token == "PIFD.cached"
        assert stored.country_code == "US"

    def test_empty_wallet_preserves_none_balance_and_reads_country(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="empty@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        jitter = RecordingJitter()
        adapter, transport = _adapter(
            mock_secret_store,
            [_json([]), _json([{"country": "tr"}])],
            jitter,
        )

        amount, currency, source = asyncio.run(adapter.fetch_balance(account))

        assert amount is None
        assert amount != 0.0
        assert currency is None
        assert source is BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API
        assert transport.requests[1]["url"] == ADDRESS_URL
        assert transport.requests[1]["headers"]["Authorization"] == "MSADELEGATE1.0=PIFD.cached"
        stored = _read_stored_session(mock_secret_store, account)
        assert stored.country_code == "TR"
        assert jitter.applied == [JitterStage.API_DISPATCH, JitterStage.FALLBACK]

    def test_country_lookup_skipped_when_balance_exists(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="rich@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store, country_code="VN"),
        )
        adapter, transport = _adapter(mock_secret_store, [_json([_instrument("9.99")])])

        asyncio.run(adapter.fetch_balance(account))

        assert len(transport.requests) == 1
        stored = _read_stored_session(mock_secret_store, account)
        assert stored.country_code == "VN"

    def test_unauthorized_status_triggers_silent_renewal(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="revoked@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [
                HttpResponseDTO(status_code=401),
                _delegate("PIFD.renewed"),
                _json([_instrument("3.50", "EUR")]),
            ],
        )

        result = asyncio.run(adapter.fetch_balance(account))

        assert result == (3.5, "EUR", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API)
        assert len(transport.requests) == 4
        stored = _read_stored_session(mock_secret_store, account)
        assert stored.pifd_token == "PIFD.renewed"

    def test_revoked_token_and_expired_cookies_trigger_full_login(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="revoked-session@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
            encrypted_password_blob=_password(mock_secret_store),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [
                HttpResponseDTO(status_code=401),
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": "https://login.live.com/login.srf?wa=wsignin1.0"},
                ),
                _login_page(),
                _authenticated_page(),
                _delegate("PIFD.after-relogin"),
                _json([_instrument("4.25", "CAD")]),
            ],
        )

        result = asyncio.run(adapter.fetch_balance(account))

        assert result == (4.25, "CAD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API)
        assert len(transport.requests) == 7
        assert _read_stored_session(mock_secret_store, account).pifd_token == "PIFD.after-relogin"


@pytest.mark.integration
class TestSilentDelegationLifecycle:
    """Verify tier 2 renews the PIFD token from still valid session cookies."""

    def test_expired_token_uses_cookies_to_renew(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="silent@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store, expires_in=-60),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [_delegate("PIFD.silent"), _json([_instrument("7.25")])],
        )

        result = asyncio.run(adapter.fetch_balance(account))

        assert result == (7.25, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API)
        assert len(transport.requests) == 3
        assert transport.requests[0]["cookies"] == {"MSPAuth": "auth"}
        stored = _read_stored_session(mock_secret_store, account)
        assert stored.pifd_token == "PIFD.silent"
        assert stored.pifd_expires_at is not None

    def test_expired_token_and_dead_cookies_fall_back_to_full_login(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="dead@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store, expires_in=-60),
            encrypted_password_blob=_password(mock_secret_store),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": "https://login.live.com/login.srf?wa=wsignin1.0"},
                ),
                _login_page(),
                _authenticated_page(),
                _delegate("PIFD.relogin"),
                _json([_instrument("1.00", "GBP")]),
            ],
        )

        result = asyncio.run(adapter.fetch_balance(account))

        assert result == (1.0, "GBP", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API)
        assert len(transport.requests) == 6
        stored = _read_stored_session(mock_secret_store, account)
        assert stored.pifd_token == "PIFD.relogin"
        assert stored.cookies == {
            "MSPRequ": "requ",
            "uaid": "uaid-1",
            ".ASPXAUTH": "aspx",
            "MSPAuth": "auth",
            "WLSSC": "wls",
        }


@pytest.mark.integration
class TestFullLoginLifecycle:
    """Verify tier 3 decrypts the stored password and rebuilds the session."""

    def test_new_account_runs_full_login_and_persists_session(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="fresh@outlook.com",
            encrypted_password_blob=_password(mock_secret_store),
        )
        jitter = RecordingJitter()
        adapter, transport = _adapter(
            mock_secret_store,
            [
                _login_page(),
                _authenticated_page(),
                _delegate("PIFD.fresh"),
                _json([_instrument("25.50", "usd")]),
            ],
            jitter,
        )

        result = asyncio.run(adapter.fetch_balance(account))

        assert result == (25.5, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API)
        assert account.auth_state is AuthState.AUTHENTICATED
        assert jitter.applied == [
            JitterStage.FORM_FILL,
            JitterStage.NAVIGATION,
            JitterStage.API_DISPATCH,
            JitterStage.FALLBACK,
        ]
        assert len(transport.requests) == 5
        assert transport.requests[1]["method"] == "POST"
        assert transport.requests[2]["url"].startswith(
            "https://login.live.com/oauth20_authorize.srf?client_id=000000000004773A"
        )
        assert transport.requests[3]["headers"]["Authorization"] == "MSADELEGATE1.0=PIFD.fresh"
        stored = _read_stored_session(mock_secret_store, account)
        assert stored.pifd_token == "PIFD.fresh"
        assert stored.cookies["MSPAuth"] == "auth"

    def test_account_without_stored_password_raises_authentication_error(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(identifier="nopass@outlook.com")
        adapter, transport = _adapter(mock_secret_store, [])

        with pytest.raises(AuthenticationError, match="không có mật khẩu"):
            asyncio.run(adapter.fetch_balance(account))

        assert transport.requests == []

    def test_undecryptable_password_raises_authentication_error(self) -> None:
        account = Account(
            identifier="broken@outlook.com",
            encrypted_password_blob=b"ciphertext",
        )
        adapter, _transport = _adapter(BrokenDecryptSecretStore(), [])

        with pytest.raises(AuthenticationError, match="giải mã thông tin đăng nhập"):
            asyncio.run(adapter.fetch_balance(account))

    def test_invalid_session_blob_raises_authentication_error(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="corrupt@outlook.com",
            encrypted_secret_blob=mock_secret_store.encrypt(b"not-json"),
            encrypted_password_blob=_password(mock_secret_store),
        )
        adapter, _transport = _adapter(mock_secret_store, [])

        with pytest.raises(AuthenticationError, match="phiên Microsoft không hợp lệ"):
            asyncio.run(adapter.fetch_balance(account))

    def test_session_with_invalid_cookie_shape_raises_authentication_error(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="badshape@outlook.com",
            encrypted_secret_blob=mock_secret_store.encrypt(b'{"cookies": {"a": 1}}'),
            encrypted_password_blob=_password(mock_secret_store),
        )
        adapter, _transport = _adapter(mock_secret_store, [])

        with pytest.raises(AuthenticationError, match="phiên Microsoft không hợp lệ"):
            asyncio.run(adapter.fetch_balance(account))


@pytest.mark.integration
class TestBalancePayloadParsing:
    def test_funded_account_reads_country_and_display_name(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="funded@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [
                _json([_instrument("10.00", "USD")]),
                _json([{"country": "us", "recipientName": "Player One"}]),
            ],
        )

        amount, currency, _source = asyncio.run(adapter.fetch_balance(account))

        assert amount == 10.0
        assert currency == "USD"
        assert account.country == "US"
        assert account.display_name == "Player One"
        assert transport.requests[-1]["url"] == ADDRESS_URL

    def test_pre_check_skips_country_lookup_when_account_has_country(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="already_cached@outlook.com",
            country="US",
            display_name="Cached Gamer",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        adapter, transport = _adapter(mock_secret_store, [_json([_instrument("12.50", "USD")])])

        amount, currency, _ = asyncio.run(adapter.fetch_balance(account))

        assert amount == 12.50
        assert currency == "USD"
        assert len(transport.requests) == 1
        assert transport.requests[0]["url"] == BALANCE_URL
        assert account.country == "US"
        assert account.display_name == "Cached Gamer"

    def test_jwt_country_skips_billing_address_lookup(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        jwt_token = (
            "eyJhbGciOiJSUzI1NiJ9."
            + base64.urlsafe_b64encode(json.dumps({"ctry": "JP", "name": "Tokyo Gamer"}).encode())
            .decode()
            .rstrip("=")
            + ".signature"
        )
        account = Account(
            identifier="jwtcountry@outlook.com",
            encrypted_secret_blob=_stored_session_blob(
                mock_secret_store, cookies={"AMCSecAuthJWT": jwt_token, "MSPAuth": "auth"}
            ),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [_json([_instrument("2500", "JPY")])],
        )

        amount, currency, _ = asyncio.run(adapter.fetch_balance(account))

        assert amount == 2500.0
        assert currency == "JPY"
        assert account.country == "JP"
        assert account.display_name == "Tokyo Gamer"
        assert len(transport.requests) == 1
        assert transport.requests[0]["url"] == BALANCE_URL

    def test_address_api_called_at_most_once_when_country_none(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="nocountry@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [
                _json([_instrument("15.00", "USD")]),
                _json([]),
                _json([_instrument("15.00", "USD")]),
            ],
        )

        amount, _currency, _ = asyncio.run(adapter.fetch_balance(account))
        assert amount == 15.0
        assert account.country is None
        assert len(transport.requests) == 2
        assert transport.requests[0]["url"] == BALANCE_URL
        assert transport.requests[1]["url"] == ADDRESS_URL

        amount2, _currency2, _ = asyncio.run(adapter.fetch_balance(account))
        assert amount2 == 15.0
        assert account.country is None
        assert len(transport.requests) == 3
        assert transport.requests[2]["url"] == BALANCE_URL

    def test_adapter_close_delegates_to_transport(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        adapter, transport = _adapter(mock_secret_store, [])
        assert transport.closed is False
        asyncio.run(adapter.close())
        assert transport.closed is True

    def test_address_error_does_not_fail_balance_fetch(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="resilient@outlook.com",
            country="TR",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        adapter, _transport = _adapter(
            mock_secret_store,
            [
                _json([_instrument("8.00", "TRY")]),
                HttpResponseDTO(status_code=500, text="Server error"),
            ],
        )

        amount, currency, _ = asyncio.run(adapter.fetch_balance(account))

        assert amount == 8.00
        assert currency == "TRY"
        assert account.country == "TR"

    """Verify stored value extraction and error mapping for step 4."""

    @pytest.mark.parametrize(
        ("payload", "expected"),
        [
            ([_instrument("10.5", "usd")], (10.5, "USD")),
            ([_instrument("0", "VND")], (0.0, "VND")),
            ([_instrument("4.2", None)], (4.2, None)),
            (
                [
                    {"paymentMethod": {"paymentMethodType": "credit_card"}, "details": {}},
                    "not-a-dict",
                    _instrument("8.8", "chf"),
                ],
                (8.8, "CHF"),
            ),
            ([{"paymentMethod": {"paymentMethodType": "credit_card"}}], None),
        ],
    )
    def test_extracts_stored_value_instrument(
        self,
        mock_secret_store: DevFallbackSecretStore,
        payload: list[Any],
        expected: tuple[float, str | None] | None,
    ) -> None:
        account = Account(
            identifier="parse@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        responses = [_json(payload)]
        if expected is None:
            responses.append(_json([{"country": "vn"}]))
        adapter, _transport = _adapter(mock_secret_store, responses)

        amount, currency, _source = asyncio.run(adapter.fetch_balance(account))

        if expected is None:
            assert amount is None
            assert currency is None
        else:
            assert (amount, currency) == expected

    @pytest.mark.parametrize(
        "response",
        [
            HttpResponseDTO(status_code=429, headers={"Retry-After": "30"}),
            HttpResponseDTO(status_code=429, headers={"Retry-After": "soon"}),
            HttpResponseDTO(status_code=429),
            HttpResponseDTO(status_code=500),
            HttpResponseDTO(status_code=503),
            HttpResponseDTO(status_code=403),
            HttpResponseDTO(status_code=200, text="not-json"),
            _json({"not": "a list"}),
            _json([{"paymentMethod": {"paymentMethodType": "stored_value"}, "details": {}}]),
            _json([_instrument("not-a-number")]),
            _json([_instrument(None)]),
        ],
    )
    def test_invalid_balance_response_is_mapped(
        self,
        mock_secret_store: DevFallbackSecretStore,
        response: HttpResponseDTO,
    ) -> None:
        account = Account(
            identifier="errors@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        adapter, _transport = _adapter(mock_secret_store, [response])

        if response.status_code == 429:
            with pytest.raises(RateLimitedError) as error:
                asyncio.run(adapter.fetch_balance(account))
            expected_retry = 30 if response.headers.get("Retry-After") == "30" else None
            assert error.value.retry_after_seconds == expected_retry
        elif response.status_code in (500, 503):
            with pytest.raises(BalanceApiUnavailableError):
                asyncio.run(adapter.fetch_balance(account))
        elif response.status_code == 403:
            with pytest.raises(AccessDeniedError, match="từ chối"):
                asyncio.run(adapter.fetch_balance(account))
        else:
            with pytest.raises(InvalidBalancePayloadError, match="phân tích dữ liệu"):
                asyncio.run(adapter.fetch_balance(account))

    def test_read_balance_requires_pifd_token(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        adapter, _transport = _adapter(mock_secret_store, [])

        with pytest.raises(AuthenticationError, match="Thiếu token"):
            asyncio.run(adapter._read_balance(MicrosoftSessionData()))

    def test_read_country_without_token_returns_none(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        adapter, _transport = _adapter(mock_secret_store, [])

        assert asyncio.run(adapter._read_country(MicrosoftSessionData())) is None

    @pytest.mark.parametrize(
        "address_payload",
        [
            {"country": "US"},
            [None, "text", {"country": ""}, {"country": 42}, {}],
        ],
    )
    def test_address_payload_without_usable_country_returns_none(
        self,
        mock_secret_store: DevFallbackSecretStore,
        address_payload: Any,
    ) -> None:
        session = MicrosoftSessionData(pifd_token="PIFD.token")
        adapter, _transport = _adapter(mock_secret_store, [_json(address_payload)])

        assert asyncio.run(adapter._read_country(session)) is None

    def test_expired_cached_token_without_cookies_requires_password(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        session = MicrosoftSessionData(
            pifd_token="PIFD.expired",
            pifd_expires_at=(datetime.now(UTC) - timedelta(hours=1)).isoformat(),
        )
        account = Account(
            identifier="nocookie@outlook.com",
            encrypted_secret_blob=mock_secret_store.encrypt(session.serialize()),
        )
        adapter, _transport = _adapter(mock_secret_store, [])

        with pytest.raises(AuthenticationError, match="không có mật khẩu"):
            asyncio.run(adapter.fetch_balance(account))

    def test_token_expired_error_is_propagated_when_renewal_fails(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="expired@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        adapter, _transport = _adapter(
            mock_secret_store,
            [
                HttpResponseDTO(status_code=401),
                HttpResponseDTO(status_code=401),
            ],
        )

        with pytest.raises(TokenExpiredError, match="hết hạn"):
            asyncio.run(adapter.fetch_balance(account))

    def test_fetch_order_history_returns_parsed_orders(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        order_payload = {
            "pageSize": 100,
            "hasMoreRecords": False,
            "orders": [
                {
                    "orderId": "order-123",
                    "orderedDate": "2026-09-29T11:37:42.0182515+00:00",
                    "description": "500 Robux",
                    "amount": 4.99,
                    "currency": "USD",
                    "orderState": "Purchased",
                    "transactionStatus": 0,
                    "orderLineItems": [
                        {
                            "orderLineItemId": "item-123",
                            "productType": "Consumable",
                            "description": "500 Robux:Roblox - Windows",
                            "productId": "9PH0VHQ4CNFF",
                            "quantity": 1,
                            "currency": "USD",
                            "totalAmount": 4.99,
                            "tax": 0.0,
                        }
                    ],
                }
            ],
        }
        account = Account(
            identifier="orders@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        adapter, _transport = _adapter(mock_secret_store, [_json(order_payload)])

        orders = asyncio.run(adapter.fetch_order_history(account))
        assert len(orders) == 1
        assert orders[0].order_id == "order-123"
        assert orders[0].amount == 4.99
        assert orders[0].currency == "USD"
        assert len(orders[0].line_items) == 1
        assert orders[0].line_items[0].robux_amount == 500

    def test_fetch_order_history_follows_continuation_token(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        def make_order(order_id: str, ordered_date: str) -> dict[str, Any]:
            return {
                "orderId": order_id,
                "orderedDate": ordered_date,
                "description": "500 Robux",
                "amount": 4.99,
                "currency": "USD",
                "orderState": "Purchased",
                "orderLineItems": [],
            }

        first_page = {
            "hasMoreRecords": True,
            "continuationToken": "page-2",
            "orders": [make_order("order-old", "2026-09-29T11:37:42+00:00")],
        }
        second_page = {
            "hasMoreRecords": False,
            "orders": [make_order("order-new", "2026-09-30T11:37:42+00:00")],
        }
        account = Account(
            identifier="orders@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        adapter, transport = _adapter(mock_secret_store, [_json(first_page), _json(second_page)])

        orders = asyncio.run(adapter.fetch_order_history(account))

        assert [order.order_id for order in orders] == ["order-new", "order-old"]
        assert len(transport.requests) == 2
        assert transport.requests[0]["url"] == TRANSACTIONS_URL
        assert "continuationToken=page-2" in transport.requests[1]["url"]


@pytest.mark.integration
class TestHarvesterIntegrationLifecycle:
    """Verify the adapter delegates session acquisition to the harvester."""

    def test_account_without_session_harvests_then_acquires_token_and_balance(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="harvest@outlook.com",
            encrypted_password_blob=_password(mock_secret_store),
        )
        harvester = MockHarvester()
        adapter, transport = _adapter(
            mock_secret_store,
            [_delegate("PIFD.harvested"), _json([_instrument("18.40", "usd")])],
            harvester=harvester,
        )

        result = asyncio.run(adapter.fetch_balance(account))

        assert result == (18.4, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API)
        assert harvester.calls == [("harvest@outlook.com", PASSWORD)]
        assert len(transport.requests) == 3
        assert transport.requests[0]["url"].startswith(
            "https://login.live.com/oauth20_authorize.srf?client_id=000000000004773A"
        )
        assert transport.requests[0]["cookies"] == HARVESTED_COOKIES
        assert transport.requests[1]["url"] == BALANCE_URL
        assert transport.requests[1]["headers"]["Authorization"] == "MSADELEGATE1.0=PIFD.harvested"
        assert account.auth_state is AuthState.AUTHENTICATED
        stored = _read_stored_session(mock_secret_store, account)
        assert stored.cookies == HARVESTED_COOKIES
        assert stored.pifd_token == "PIFD.harvested"

    def test_expired_token_and_cookies_reharvest_before_balance(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="stale@outlook.com",
            encrypted_secret_blob=_stored_session_blob(
                mock_secret_store,
                expires_in=-60,
                cookies={"MSPAuth": "stale-auth"},
            ),
            encrypted_password_blob=_password(mock_secret_store),
        )
        harvester = MockHarvester()
        adapter, transport = _adapter(
            mock_secret_store,
            [
                HttpResponseDTO(
                    status_code=302,
                    headers={"Location": "https://login.live.com/login.srf?wa=wsignin1.0"},
                ),
                _delegate("PIFD.reharvested"),
                _json([_instrument("2.10", "eur")]),
            ],
            harvester=harvester,
        )

        result = asyncio.run(adapter.fetch_balance(account))

        assert result == (2.1, "EUR", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API)
        assert harvester.calls == [("stale@outlook.com", PASSWORD)]
        assert transport.requests[0]["cookies"] == {"MSPAuth": "stale-auth"}
        assert transport.requests[1]["cookies"] == HARVESTED_COOKIES
        stored = _read_stored_session(mock_secret_store, account)
        assert stored.cookies == HARVESTED_COOKIES
        assert stored.pifd_token == "PIFD.reharvested"

    def test_cached_token_skips_harvester(self, mock_secret_store: DevFallbackSecretStore) -> None:
        account = Account(
            identifier="fast@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
            encrypted_password_blob=_password(mock_secret_store),
        )
        harvester = MockHarvester()
        adapter, transport = _adapter(
            mock_secret_store,
            [_json([_instrument("6.00")])],
            harvester=harvester,
        )

        result = asyncio.run(adapter.fetch_balance(account))

        assert result == (6.0, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API)
        assert harvester.calls == []
        assert len(transport.requests) == 2

    def test_harvester_failure_propagates_and_skips_token_exchange(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="restricted@outlook.com",
            encrypted_password_blob=_password(mock_secret_store),
        )

        class FailingHarvester(MockHarvester):
            async def harvest_session(self, identifier: str, password: str) -> dict[str, str]:
                self.calls.append((identifier, password))
                raise AccountRestrictedError("Tài khoản bị khóa hoặc cần xác minh danh tính.")

        harvester = FailingHarvester()
        adapter, transport = _adapter(
            mock_secret_store,
            [],
            harvester=harvester,
        )

        with pytest.raises(AccountRestrictedError, match="xác minh danh tính"):
            asyncio.run(adapter.fetch_balance(account))

        assert harvester.calls == [("restricted@outlook.com", PASSWORD)]
        assert transport.requests == []
        assert account.encrypted_secret_blob is None


@pytest.mark.integration
class TestHostCooldownAndChallengeHandling:
    """Verify 403/429 outcomes stop retries and propagate host cooldowns."""

    def test_forbidden_balance_stops_flow_and_activates_cooldown(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        tracker = HostCooldownTracker()
        account = Account(
            identifier="denied@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
            encrypted_password_blob=_password(mock_secret_store),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [HttpResponseDTO(status_code=403)],
            cooldown_tracker=tracker,
        )

        with pytest.raises(AccessDeniedError, match="từ chối"):
            asyncio.run(adapter.fetch_balance(account))

        assert len(transport.requests) == 1
        assert tracker.is_blocked(BALANCE_URL) is True
        assert tracker.status_code(BALANCE_URL) == 403

    def test_rate_limited_balance_cooldown_blocks_follow_up(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        tracker = HostCooldownTracker()
        account = Account(
            identifier="throttled@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [HttpResponseDTO(status_code=429, headers={"Retry-After": "30"})],
            cooldown_tracker=tracker,
        )

        with pytest.raises(RateLimitedError):
            asyncio.run(adapter.fetch_balance(account))
        with pytest.raises(RateLimitedError) as error:
            asyncio.run(adapter.fetch_balance(account))

        assert len(transport.requests) == 1
        assert error.value.retry_after_seconds is not None
        assert error.value.retry_after_seconds > 0

    @pytest.mark.parametrize("status_code", [403, 429])
    def test_profile_enrichment_failure_keeps_balance_and_activates_cooldown(
        self, mock_secret_store: DevFallbackSecretStore, status_code: int
    ) -> None:
        tracker = HostCooldownTracker()
        account = Account(
            identifier="profile-denied@outlook.com",
            encrypted_secret_blob=_stored_session_blob(mock_secret_store),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [
                _json([_instrument("8.00", "USD")]),
                HttpResponseDTO(status_code=status_code),
            ],
            cooldown_tracker=tracker,
        )

        amount, currency, _source = asyncio.run(adapter.fetch_balance(account))

        assert amount == 8.0
        assert currency == "USD"
        assert len(transport.requests) == 2
        assert tracker.is_blocked(ADDRESS_URL) is True
        assert tracker.status_code(ADDRESS_URL) == status_code

    def test_forbidden_token_acquisition_does_not_trigger_full_login(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        tracker = HostCooldownTracker()
        account = Account(
            identifier="token-denied@outlook.com",
            encrypted_secret_blob=_stored_session_blob(
                mock_secret_store, expires_in=-60, cookies={"MSPAuth": "auth"}
            ),
            encrypted_password_blob=_password(mock_secret_store),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [HttpResponseDTO(status_code=403)],
            cooldown_tracker=tracker,
        )

        with pytest.raises(AccessDeniedError):
            asyncio.run(adapter.fetch_balance(account))

        assert len(transport.requests) == 1
        assert tracker.is_blocked("https://login.live.com") is True

    def test_forbidden_profile_exchange_activates_cooldown(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        tracker = HostCooldownTracker()
        account = Account(identifier="amc-denied@outlook.com")
        session = MicrosoftSessionData(cookies={"MSPAuth": "auth"})
        adapter, transport = _adapter(
            mock_secret_store,
            [HttpResponseDTO(status_code=403, url="https://account.microsoft.com/")],
            cooldown_tracker=tracker,
        )

        with pytest.raises(AccessDeniedError):
            asyncio.run(adapter.enrich_profile(account, session))

        assert len(transport.requests) == 1
        assert tracker.is_blocked("https://account.microsoft.com/") is True


def _make_test_jwt(payload: dict[str, Any]) -> str:
    header_bytes = b'{"alg":"RS256","typ":"JWT"}'
    payload_bytes = json.dumps(payload).encode("utf-8")
    h = base64.urlsafe_b64encode(header_bytes).rstrip(b"=").decode("ascii")
    p = base64.urlsafe_b64encode(payload_bytes).rstrip(b"=").decode("ascii")
    return f"{h}.{p}.fake_sig"


@pytest.mark.integration
class TestJwtProfileExtractionLifecycle:
    """Verify offline extraction of profile attributes from AMCSecAuthJWT cookie."""

    def test_stored_session_with_jwt_populates_display_name_and_country_without_address_api(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        jwt_token = _make_test_jwt(
            {
                "name": "Laraine Ladd",
                "preferred_username": "laraineladd75650@outlook.com",
                "ctry": "US",
            }
        )
        account = Account(
            identifier="laraineladd75650@outlook.com",
            encrypted_secret_blob=_stored_session_blob(
                mock_secret_store,
                cookies={"AMCSecAuthJWT": jwt_token, "MSPAuth": "auth"},
            ),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [_json([_instrument("15.00", "USD")])],
        )

        amount, currency, source = asyncio.run(adapter.fetch_balance(account))

        assert amount == 15.0
        assert currency == "USD"
        assert source == BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API
        assert account.display_name == "Laraine Ladd"
        assert account.country == "US"
        assert len(transport.requests) == 1
        assert transport.requests[0]["url"] == BALANCE_URL
        stored = _read_stored_session(mock_secret_store, account)
        assert stored.country_code == "US"

    def test_pre_existing_account_profile_not_overwritten_by_jwt(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        jwt_token = _make_test_jwt(
            {
                "name": "JWT Name",
                "ctry": "US",
            }
        )
        account = Account(
            identifier="existing@outlook.com",
            display_name="Custom Gamer",
            country="GB",
            encrypted_secret_blob=_stored_session_blob(
                mock_secret_store,
                cookies={"AMCSecAuthJWT": jwt_token, "MSPAuth": "auth"},
                country_code="GB",
            ),
        )
        adapter, _transport = _adapter(
            mock_secret_store,
            [_json([_instrument("5.00", "GBP")])],
        )

        asyncio.run(adapter.fetch_balance(account))

        assert account.display_name == "Custom Gamer"
        assert account.country == "GB"

    def test_harvested_session_with_jwt_populates_profile_immediately(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        jwt_token = _make_test_jwt(
            {
                "name": "Harvested Gamer",
                "preferred_username": "fresh@outlook.com",
                "ctry": "CA",
            }
        )
        harvested_with_jwt = dict(HARVESTED_COOKIES)
        harvested_with_jwt["AMCSecAuthJWT"] = jwt_token

        account = Account(
            identifier="fresh@outlook.com",
            encrypted_password_blob=_password(mock_secret_store),
        )
        harvester = MockHarvester(cookies=harvested_with_jwt)
        adapter, transport = _adapter(
            mock_secret_store,
            [_delegate("PIFD.harvested"), _json([_instrument("25.00", "CAD")])],
            harvester=harvester,
        )

        amount, currency, _ = asyncio.run(adapter.fetch_balance(account))

        assert amount == 25.0
        assert currency == "CAD"
        assert account.display_name == "Harvested Gamer"
        assert account.country == "CA"
        stored = _read_stored_session(mock_secret_store, account)
        assert stored.country_code == "CA"
        assert len(transport.requests) == 2
        assert transport.requests[1]["url"] == BALANCE_URL

    def test_malformed_jwt_in_session_does_not_break_balance_lookup(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        account = Account(
            identifier="badjwt@outlook.com",
            encrypted_secret_blob=_stored_session_blob(
                mock_secret_store,
                cookies={"AMCSecAuthJWT": "corrupted.jwt.value", "MSPAuth": "auth"},
            ),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [
                _json([_instrument("8.50", "USD")]),
                _json([{"country": "VN"}]),
            ],
        )

        amount, currency, _ = asyncio.run(adapter.fetch_balance(account))

        assert amount == 8.5
        assert currency == "USD"
        assert account.country == "VN"
        assert len(transport.requests) == 2
        assert transport.requests[1]["url"] == ADDRESS_URL

    def test_auto_enrich_profile_fetches_amc_jwt_and_populates_display_name(
        self, mock_secret_store: DevFallbackSecretStore
    ) -> None:
        jwt_token = _make_test_jwt(
            {
                "name": "Auto Enriched Gamer",
                "preferred_username": "autoenrich@outlook.com",
                "ctry": "US",
            }
        )
        account = Account(
            identifier="autoenrich@outlook.com",
            encrypted_secret_blob=_stored_session_blob(
                mock_secret_store,
                cookies={"MSPAuth": "auth"},
            ),
        )
        adapter, transport = _adapter(
            mock_secret_store,
            [
                _json([_instrument("12.00", "USD")]),
                _json([{"country": "US"}]),
                HttpResponseDTO(
                    status_code=302,
                    cookies={"AMCSecAuthJWT": jwt_token},
                    url="https://account.microsoft.com/",
                ),
            ],
            auto_enrich_profile=True,
        )

        amount, currency, _ = asyncio.run(adapter.fetch_balance(account))

        assert amount == 12.0
        assert currency == "USD"
        assert account.display_name == "Auto Enriched Gamer"
        assert account.country == "US"
        assert len(transport.requests) == 3

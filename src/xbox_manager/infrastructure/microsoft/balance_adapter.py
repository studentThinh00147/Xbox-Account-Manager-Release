"""BalanceSourceProtocol implementation for Microsoft stored value accounts."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from xbox_manager.core.entities import Account
from xbox_manager.core.exceptions import (
    AuthenticationError,
    BalanceApiUnavailableError,
    InvalidBalancePayloadError,
    RateLimitedError,
    TokenExpiredError,
)
from xbox_manager.core.protocols import (
    BalanceSourceProtocol,
    SecretStoreProtocol,
    SessionHarvesterProtocol,
)
from xbox_manager.core.value_objects import AuthState, BalanceSource
from xbox_manager.infrastructure.microsoft.auth_flow import MicrosoftAuthFlow
from xbox_manager.infrastructure.microsoft.jitter import JitterPolicy, JitterStage
from xbox_manager.infrastructure.microsoft.session import MicrosoftSessionData
from xbox_manager.infrastructure.microsoft.transport import HttpTransportProtocol

BALANCE_URL = "https://paymentinstruments.mp.microsoft.com/v6.0/users/me/paymentInstrumentsEx?status=active,removed&language=en-GB"
ADDRESS_URL = "https://paymentinstruments.mp.microsoft.com/v6.0/users/me/addresses"


class MicrosoftBalanceAdapter(BalanceSourceProtocol):
    def __init__(
        self,
        secret_store: SecretStoreProtocol,
        transport: HttpTransportProtocol,
        jitter: JitterPolicy | None = None,
        harvester: SessionHarvesterProtocol | None = None,
    ) -> None:
        self.secret_store = secret_store
        self.transport = transport
        self.jitter = jitter or JitterPolicy()
        self.auth_flow = MicrosoftAuthFlow(transport, self.jitter)
        self.harvester = harvester

    def _load_session(self, account: Account) -> MicrosoftSessionData:
        if account.encrypted_secret_blob is None:
            return MicrosoftSessionData()
        try:
            return MicrosoftSessionData.deserialize(
                self.secret_store.decrypt(account.encrypted_secret_blob)
            )
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise AuthenticationError("Dữ liệu phiên Microsoft không hợp lệ.") from error

    def _store_session(self, account: Account, session: MicrosoftSessionData) -> None:
        account.encrypted_secret_blob = self.secret_store.encrypt(session.serialize())
        account.auth_state = AuthState.AUTHENTICATED

    async def _request_json(self, url: str, token: str) -> Any:
        if token.startswith(("Bearer ", "MSADELEGATE1.0=")):
            auth_header = token
        elif token.startswith("eyJ"):
            auth_header = f"Bearer {token}"
        else:
            auth_header = f"MSADELEGATE1.0={token}"
        headers = {
            "Authorization": auth_header,
            "Origin": "https://account.microsoft.com",
            "Referer": "https://account.microsoft.com/",
            "Accept": "application/json",
        }
        response = await self.transport.request("GET", url, headers=headers)
        if response.status_code == 401:
            raise TokenExpiredError("Token thanh toán Microsoft đã hết hạn.")
        if response.status_code == 429:
            value = response.get_header("Retry-After")
            try:
                retry_after = int(value) if value else None
            except ValueError:
                retry_after = None
            raise RateLimitedError("Bị giới hạn tần suất yêu cầu.", retry_after_seconds=retry_after)
        if response.status_code >= 500:
            raise BalanceApiUnavailableError("Máy chủ Microsoft không phản hồi.")
        if response.status_code < 200 or response.status_code >= 300:
            raise AuthenticationError("Microsoft từ chối yêu cầu số dư.")
        try:
            return json.loads(response.text)
        except json.JSONDecodeError as error:
            raise InvalidBalancePayloadError("Không thể phân tích dữ liệu số dư.") from error

    async def _read_balance(self, session: MicrosoftSessionData) -> tuple[float | None, str | None]:
        if session.pifd_token is None:
            raise AuthenticationError("Thiếu token thanh toán Microsoft.")
        payload = await self._request_json(BALANCE_URL, session.pifd_token)
        if not isinstance(payload, list):
            raise InvalidBalancePayloadError("Không thể phân tích dữ liệu số dư.")
        for instrument in payload:
            if not isinstance(instrument, dict):
                continue
            payment_method = instrument.get("paymentMethod")
            details = instrument.get("details")
            if (
                not isinstance(payment_method, dict)
                or payment_method.get("paymentMethodType") != "stored_value"
            ):
                continue
            if not isinstance(details, dict) or "balance" not in details:
                raise InvalidBalancePayloadError("Không thể phân tích dữ liệu số dư.")
            try:
                amount = float(details["balance"])
            except (TypeError, ValueError) as error:
                raise InvalidBalancePayloadError("Không thể phân tích dữ liệu số dư.") from error
            currency = details.get("currency")
            return amount, str(currency).upper() if currency is not None else None
        return None, None

    async def _read_country(self, session: MicrosoftSessionData) -> str | None:
        if session.pifd_token is None:
            return None
        await self.jitter.apply_jitter(JitterStage.FALLBACK)
        payload = await self._request_json(ADDRESS_URL, session.pifd_token)
        if not isinstance(payload, list):
            return None
        for address in payload:
            if isinstance(address, dict):
                country = address.get("country")
                if isinstance(country, str) and country:
                    return country.upper()
        return None

    async def _acquire_token(self, session: MicrosoftSessionData) -> None:
        token, lifetime = await self.auth_flow.acquire_pifd_token(session.cookies)
        session.pifd_token = token
        session.pifd_expires_at = (datetime.now(UTC) + timedelta(seconds=lifetime)).isoformat()

    async def _full_login(self, account: Account, session: MicrosoftSessionData) -> None:
        if account.encrypted_password_blob is None:
            raise AuthenticationError(
                "Phiên Microsoft đã hết hạn và tài khoản không có mật khẩu lưu trữ."
            )
        try:
            password = self.secret_store.decrypt(account.encrypted_password_blob).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as error:
            raise AuthenticationError("Không thể giải mã thông tin đăng nhập Microsoft.") from error
        if self.harvester is not None:
            session.cookies = await self.harvester.harvest_session(account.identifier, password)
        else:
            ppft, url_post, cookies = await self.auth_flow.initialize_login_session()
            session.cookies = await self.auth_flow.authenticate_credentials(
                account.identifier, password, ppft, url_post, cookies
            )
        await self.jitter.apply_jitter(JitterStage.NAVIGATION)
        await self._acquire_token(session)

    async def fetch_balance(
        self, account: Account
    ) -> tuple[float | None, str | None, BalanceSource]:
        session = self._load_session(account)
        if not session.token_is_valid():
            if session.has_authenticated_cookies():
                try:
                    await self._acquire_token(session)
                except TokenExpiredError:
                    await self._full_login(account, session)
            else:
                await self._full_login(account, session)
        await self.jitter.apply_jitter(JitterStage.API_DISPATCH)
        try:
            amount, currency = await self._read_balance(session)
        except TokenExpiredError:
            try:
                await self._acquire_token(session)
            except TokenExpiredError:
                if account.encrypted_password_blob is None:
                    raise
                await self._full_login(account, session)
            amount, currency = await self._read_balance(session)
        if amount is None:
            session.country_code = await self._read_country(session)
        self._store_session(account, session)
        return amount, currency, BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API

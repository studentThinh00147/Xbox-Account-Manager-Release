"""BalanceSourceProtocol implementation for Microsoft stored value accounts."""

import asyncio
import json
import math
import weakref
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from xbox_manager.core.dto import OrderTransactionDTO
from xbox_manager.core.entities import Account
from xbox_manager.core.exceptions import (
    AccessDeniedError,
    AuthenticationError,
    BalanceApiUnavailableError,
    InvalidBalancePayloadError,
    RateLimitedError,
    TokenExpiredError,
)
from xbox_manager.core.protocols import (
    BalanceSourceProtocol,
    MailOtpProviderProtocol,
    MailRepositoryProtocol,
    OrderHistorySourceProtocol,
    SecretStoreProtocol,
    SessionHarvesterProtocol,
)
from xbox_manager.core.value_objects import AuthState, BalanceSource
from xbox_manager.infrastructure.mail.imap_otp_provider import ImapOtpProvider
from xbox_manager.infrastructure.microsoft.auth_flow import MicrosoftAuthFlow
from xbox_manager.infrastructure.microsoft.cooldown import HostCooldownTracker, parse_retry_after
from xbox_manager.infrastructure.microsoft.jitter import JitterPolicy, JitterStage
from xbox_manager.infrastructure.microsoft.order_parser import (
    parse_payment_transactions_result,
)
from xbox_manager.infrastructure.microsoft.profile_parser import extract_profile_from_jwt
from xbox_manager.infrastructure.microsoft.session import MicrosoftSessionData
from xbox_manager.infrastructure.microsoft.transport import HttpTransportProtocol

BALANCE_URL = "https://paymentinstruments.mp.microsoft.com/v6.0/users/me/paymentInstrumentsEx?status=active,removed&language=en-GB"
ADDRESS_URL = "https://paymentinstruments.mp.microsoft.com/v6.0/users/me/addresses"
TRANSACTIONS_URL = "https://paymentinstruments.mp.microsoft.com/v6.0/users/me/paymentTransactions"


@dataclass(slots=True)
class FlowAudit:
    fast_path_auth: bool = False
    jwt_profile_extracted: bool = False
    jwt_name: str | None = None
    jwt_country: str | None = None
    fallback_address_called: bool = False
    fallback_address_reason: str = "Not needed"
    balance_api_called: bool = False
    balance_amount: float | None = None
    balance_currency: str | None = None


class MicrosoftBalanceAdapter(BalanceSourceProtocol, OrderHistorySourceProtocol):
    def __init__(
        self,
        secret_store: SecretStoreProtocol,
        transport: HttpTransportProtocol,
        jitter: JitterPolicy | None = None,
        harvester: SessionHarvesterProtocol | None = None,
        cooldown_tracker: HostCooldownTracker | None = None,
        slow_concurrency: int = 5,
        auto_enrich_profile: bool = False,
        mail_repository: MailRepositoryProtocol | None = None,
    ) -> None:
        self.secret_store = secret_store
        self.transport = transport
        self.jitter = jitter or JitterPolicy()
        self.cooldown_tracker = cooldown_tracker or HostCooldownTracker()
        self.auth_flow = MicrosoftAuthFlow(transport, self.jitter, self.cooldown_tracker)
        self.harvester = harvester
        self.mail_repository = mail_repository
        self.otp_provider: MailOtpProviderProtocol | None = (
            ImapOtpProvider(repository=mail_repository, secret_store=secret_store)
            if mail_repository is not None
            else None
        )
        self._slow_concurrency = max(1, slow_concurrency)
        self._slow_semaphores: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Semaphore
        ] = weakref.WeakKeyDictionary()
        self.auto_enrich_profile = auto_enrich_profile
        self.flow_audit: FlowAudit = FlowAudit()

    @property
    def _slow_semaphore(self) -> asyncio.Semaphore:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is None:
            return asyncio.Semaphore(self._slow_concurrency)
        sem = self._slow_semaphores.get(loop)
        if sem is None:
            sem = asyncio.Semaphore(self._slow_concurrency)
            self._slow_semaphores[loop] = sem
        return sem

    def _load_session(self, account: Account) -> MicrosoftSessionData:
        if account.encrypted_secret_blob is None:
            return MicrosoftSessionData()
        try:
            session = MicrosoftSessionData.deserialize(
                self.secret_store.decrypt(account.encrypted_secret_blob)
            )
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise AuthenticationError("Dữ liệu phiên Microsoft không hợp lệ.") from error
        self._apply_profile_from_jwt(account, session)
        return session

    def _apply_profile_from_jwt(self, account: Account, session: MicrosoftSessionData) -> None:
        jwt_token = session.cookies.get("AMCSecAuthJWT")
        if not jwt_token:
            return
        profile = extract_profile_from_jwt(jwt_token)
        if profile is None:
            return
        self.flow_audit.jwt_profile_extracted = True
        self.flow_audit.jwt_name = profile.name
        self.flow_audit.jwt_country = profile.country
        if account.display_name is None and profile.name:
            account.display_name = profile.name
        if account.country is None and profile.country:
            account.country = profile.country
        if session.country_code is None and profile.country:
            session.country_code = profile.country
        if profile.country:
            session.country_checked = True

    def _store_session(self, account: Account, session: MicrosoftSessionData) -> None:
        account.encrypted_secret_blob = self.secret_store.encrypt(session.serialize())
        account.auth_state = AuthState.AUTHENTICATED

    @staticmethod
    def _require_pifd_token(session: MicrosoftSessionData) -> str:
        token = session.pifd_token
        if token is None:
            raise AuthenticationError("Thiếu token thanh toán Microsoft.")
        return token

    async def enrich_profile(self, account: Account, session: MicrosoftSessionData) -> bool:
        if account.display_name is not None and account.country is not None:
            return False
        if not session.has_authenticated_cookies():
            return False
        jwt_token, updated_cookies = await self.auth_flow.exchange_amc_jwt(session.cookies)
        if jwt_token:
            session.cookies = updated_cookies
            self._apply_profile_from_jwt(account, session)
            return True
        return False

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
        self.cooldown_tracker.ensure_available(url)
        response = await self.transport.request("GET", url, headers=headers)
        if response.status_code == 401:
            raise TokenExpiredError("Token thanh toán Microsoft đã hết hạn.")
        if response.status_code == 429:
            retry_header = response.get_header("Retry-After")
            self.cooldown_tracker.activate(url, retry_after=retry_header, status_code=429)
            retry_after = parse_retry_after(retry_header)
            raise RateLimitedError(
                "Bị giới hạn tần suất yêu cầu.",
                retry_after_seconds=math.ceil(retry_after) if retry_after is not None else None,
            )
        if response.status_code == 403:
            retry_header = response.get_header("Retry-After")
            self.cooldown_tracker.activate(url, retry_after=retry_header, status_code=403)
            retry_after = parse_retry_after(retry_header)
            raise AccessDeniedError(
                "Microsoft từ chối quyền truy cập yêu cầu số dư.",
                retry_after_seconds=math.ceil(retry_after) if retry_after is not None else None,
            )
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
        self.flow_audit.balance_api_called = True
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
            currency_str = str(currency).upper() if currency is not None else None
            self.flow_audit.balance_amount = amount
            self.flow_audit.balance_currency = currency_str
            return amount, currency_str
        self.flow_audit.balance_amount = None
        self.flow_audit.balance_currency = None
        return None, None

    async def _read_country(
        self, session: MicrosoftSessionData, account: Account | None = None
    ) -> str | None:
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
                    country_code = country.strip().upper()
                    if len(country_code) == 2 and country_code.isalpha():
                        if account is not None and account.display_name is None:
                            account.display_name = self._display_name_from_address(address)
                        return country_code
                if account is not None and account.display_name is None:
                    account.display_name = self._display_name_from_address(address)
        return None

    @staticmethod
    def _display_name_from_address(address: dict[str, Any]) -> str | None:
        for field in ("recipientName", "name"):
            value = address.get(field)
            if isinstance(value, str) and value.strip():
                return value.strip()
        first_name = address.get("firstName")
        last_name = address.get("lastName")
        name = " ".join(
            part.strip()
            for part in (first_name, last_name)
            if isinstance(part, str) and part.strip()
        )
        return name or None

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
        async with self._slow_semaphore:
            await self._perform_full_login(account, session, password)
        await self.jitter.apply_jitter(JitterStage.NAVIGATION)
        await self._acquire_token(session)
        self._apply_profile_from_jwt(account, session)

    async def _perform_full_login(
        self, account: Account, session: MicrosoftSessionData, password: str
    ) -> None:
        if self.harvester is not None:
            if self.mail_repository is not None and account.id is not None:
                credential = self.mail_repository.get_credential(account.id)
                if credential is not None:
                    session.cookies = await self.harvester.harvest_session(
                        account.identifier,
                        password,
                        recovery_email=credential.mailbox_address,
                        otp_credential=credential,
                        otp_provider=self.otp_provider,
                    )
                    return
            session.cookies = await self.harvester.harvest_session(account.identifier, password)
            return
        ppft, url_post, cookies = await self.auth_flow.initialize_login_session()
        session.cookies = await self.auth_flow.authenticate_credentials(
            account.identifier, password, ppft, url_post, cookies
        )

    async def fetch_balance(
        self, account: Account
    ) -> tuple[float | None, str | None, BalanceSource]:
        session = self._load_session(account)
        if session.token_is_valid():
            self.flow_audit.fast_path_auth = True
        else:
            self.flow_audit.fast_path_auth = False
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
            session.pifd_token = None
            session.pifd_expires_at = None
            try:
                await self._acquire_token(session)
            except TokenExpiredError:
                if account.encrypted_password_blob is None:
                    raise
                await self._full_login(account, session)
            amount, currency = await self._read_balance(session)
        self._apply_profile_from_jwt(account, session)
        if session.country_code is None and account.country is not None:
            session.country_code = account.country
        if account.country is None and session.country_code is not None:
            account.country = session.country_code
        if session.country_code is not None:
            session.country_checked = True
            self.flow_audit.fallback_address_called = False
            self.flow_audit.fallback_address_reason = "Country already known"
        elif session.country_checked:
            self.flow_audit.fallback_address_called = False
            self.flow_audit.fallback_address_reason = "Country already checked"
        else:
            session.country_checked = True
            self.flow_audit.fallback_address_called = True
            self.flow_audit.fallback_address_reason = "Country missing from JWT and session"
            try:
                fetched_country = await self._read_country(session, account)
                if fetched_country is not None:
                    session.country_code = fetched_country
                    account.country = fetched_country
            except (RateLimitedError, AccessDeniedError):
                pass
            except Exception:
                pass
        if session.country_code is not None:
            account.country = session.country_code
        if (
            self.auto_enrich_profile
            and account.display_name is None
            and session.has_authenticated_cookies()
        ):
            try:
                await self.enrich_profile(account, session)
            except (RateLimitedError, AccessDeniedError):
                pass
            except Exception:
                pass
        self._store_session(account, session)
        return amount, currency, BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API

    @staticmethod
    def _transactions_url(continuation_token: str | None) -> str:
        if not continuation_token:
            return TRANSACTIONS_URL
        query = urlencode({"continuationToken": continuation_token})
        return f"{TRANSACTIONS_URL}?{query}"

    async def _fetch_all_transactions(self, token: str) -> list[OrderTransactionDTO]:
        collected: dict[str, OrderTransactionDTO] = {}
        seen_tokens: set[str] = set()
        continuation_token: str | None = None
        while True:
            payload = await self._request_json(self._transactions_url(continuation_token), token)
            page = parse_payment_transactions_result(payload)
            for order in page.orders:
                collected.setdefault(order.order_id, order)
            next_token = page.continuation_token
            if not page.has_more or next_token is None or next_token in seen_tokens:
                break
            seen_tokens.add(next_token)
            continuation_token = next_token
        orders = list(collected.values())
        orders.sort(key=lambda order: order.ordered_date, reverse=True)
        return orders

    async def fetch_order_history(self, account: Account) -> list[OrderTransactionDTO]:
        session = self._load_session(account)
        if not session.token_is_valid():
            if session.has_authenticated_cookies():
                try:
                    await self._acquire_token(session)
                except TokenExpiredError:
                    await self._full_login(account, session)
            else:
                await self._full_login(account, session)
        token = self._require_pifd_token(session)
        await self.jitter.apply_jitter(JitterStage.API_DISPATCH)
        try:
            orders = await self._fetch_all_transactions(token)
        except TokenExpiredError:
            session.pifd_token = None
            session.pifd_expires_at = None
            try:
                await self._acquire_token(session)
            except TokenExpiredError:
                if account.encrypted_password_blob is None:
                    raise
                await self._full_login(account, session)
            refreshed_token = self._require_pifd_token(session)
            orders = await self._fetch_all_transactions(refreshed_token)
        self._store_session(account, session)
        return orders

    async def close_session(self) -> None:
        """Close only the browser session while keeping the HTTP transport reusable."""
        if self.harvester is not None:
            await self.harvester.close()

    async def close(self) -> None:
        try:
            await self.transport.close()
        finally:
            if self.harvester is not None:
                await self.harvester.close()

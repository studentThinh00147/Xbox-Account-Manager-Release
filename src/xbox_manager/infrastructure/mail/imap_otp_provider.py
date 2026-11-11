"""IMAP-based implementation of MailOtpProviderProtocol."""

import asyncio
import contextlib
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from xbox_manager.core.dto import MailAccountCredential, MailServerConfig
from xbox_manager.core.exceptions import (
    MailAuthError,
    MailServerError,
    OtpTimeoutError,
)
from xbox_manager.core.protocols import MailRepositoryProtocol, SecretStoreProtocol
from xbox_manager.infrastructure.mail.imap_client import (
    ImapClient,
    ImapClientProtocol,
    utc_today,
)
from xbox_manager.infrastructure.mail.otp_parser import (
    MAX_MESSAGE_BYTES,
    MICROSOFT_SENDER_DOMAIN,
    decode_email,
    extract_otp_from_message,
    is_allowed_sender,
    is_date_within_window,
    parse_message_date,
)

DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_POLL_INTERVAL_SECONDS = 0.75
MAX_CONCURRENCY_PER_HOST = 5
MAX_CANDIDATES_PER_POLL = 20
DATE_GRACE_SECONDS = 30.0

ClientFactory = Callable[[str, int, float], ImapClientProtocol]


def _default_client_factory(host: str, port: int, timeout: float) -> ImapClient:
    return ImapClient(host=host, port=port, timeout=timeout)


class ImapOtpProvider:
    """Poll a mailbox through IMAP SSL and return the freshest valid OTP."""

    def __init__(
        self,
        repository: MailRepositoryProtocol | None = None,
        secret_store: SecretStoreProtocol | None = None,
        client_factory: ClientFactory = _default_client_factory,
        max_concurrency: int = MAX_CONCURRENCY_PER_HOST,
        poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
        max_candidates: int = MAX_CANDIDATES_PER_POLL,
    ) -> None:
        if max_concurrency <= 0:
            raise ValueError("max_concurrency must be positive.")
        if poll_interval <= 0:
            raise ValueError("poll_interval must be positive.")
        if max_candidates <= 0:
            raise ValueError("max_candidates must be positive.")
        self._repository = repository
        self._secret_store = secret_store
        self._client_factory = client_factory
        self._max_concurrency = max_concurrency
        self._poll_interval = poll_interval
        self._max_candidates = max_candidates
        self._semaphores: dict[str, asyncio.Semaphore] = {}

    async def fetch_otp(
        self,
        credential: MailAccountCredential,
        requested_at: datetime,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> str | None:
        if timeout_seconds <= 0:
            return None
        requested_utc = _as_utc(requested_at)
        config = self._resolve_server_config(credential.mailbox_address)
        if not config.enabled:
            raise MailServerError("Mail server configuration is disabled for this domain.")
        if not config.use_ssl or config.port != 993:
            raise MailServerError("Only IMAP SSL on port 993 is supported.")
        password = self._resolve_password(credential)
        try:
            async with asyncio.timeout(timeout_seconds):
                async with self._semaphore_for(config):
                    return await self._poll(
                        config=config,
                        mailbox_address=credential.mailbox_address,
                        password=password,
                        requested_at=requested_utc,
                    )
        except TimeoutError:
            return None

    async def fetch_otp_or_raise(
        self,
        credential: MailAccountCredential,
        requested_at: datetime,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> str:
        otp = await self.fetch_otp(credential, requested_at, timeout_seconds)
        if otp is None:
            raise OtpTimeoutError(
                "No verification email containing a valid OTP arrived before the deadline."
            )
        return otp

    async def close(self) -> None:
        self._semaphores.clear()

    def _semaphore_for(self, config: MailServerConfig) -> asyncio.Semaphore:
        key = f"{config.mail_host}:{config.port}"
        semaphore = self._semaphores.get(key)
        if semaphore is None:
            semaphore = asyncio.Semaphore(self._max_concurrency)
            self._semaphores[key] = semaphore
        return semaphore

    def _resolve_server_config(self, mailbox_address: str) -> MailServerConfig:
        if self._repository is not None:
            return self._repository.resolve_server_config(mailbox_address)
        domain = mailbox_address.rpartition("@")[2].strip().lower()
        if not domain:
            raise MailServerError("Mailbox address does not contain a valid domain.")
        return MailServerConfig(domain=domain, mail_host=f"mail.{domain}")

    def _resolve_password(self, credential: MailAccountCredential) -> str:
        if credential.password:
            return credential.password
        if credential.encrypted_mail_password_blob is None or self._secret_store is None:
            raise MailAuthError("Mailbox password is not configured.")
        try:
            return self._secret_store.decrypt(credential.encrypted_mail_password_blob).decode(
                "utf-8"
            )
        except UnicodeDecodeError as exc:
            raise MailAuthError("Mailbox password could not be decoded.") from exc

    async def _poll(
        self,
        config: MailServerConfig,
        mailbox_address: str,
        password: str,
        requested_at: datetime,
    ) -> str | None:
        client = self._client_factory(config.mail_host, config.port, _command_timeout())
        try:
            await client.connect()
            await client.login(mailbox_address, password)
            await client.select_readonly()
            since = utc_today(requested_at - timedelta(seconds=DATE_GRACE_SECONDS))
            while True:
                uids = await client.search_uids(MICROSOFT_SENDER_DOMAIN, since)
                otp = await self._extract_from_uids(client, uids, requested_at)
                if otp is not None:
                    return otp
                await asyncio.sleep(self._poll_interval)
        finally:
            with contextlib.suppress(Exception):
                await client.logout()

    async def _extract_from_uids(
        self,
        client: ImapClientProtocol,
        uids: list[str],
        requested_at: datetime,
    ) -> str | None:
        ordered_uids = sorted((uid for uid in uids if uid.isdigit()), key=int, reverse=True)
        for uid in ordered_uids[: self._max_candidates]:
            raw = await client.fetch_raw(uid)
            if not raw or len(raw) > MAX_MESSAGE_BYTES:
                continue
            try:
                message = decode_email(raw)
            except (ValueError, TypeError):
                continue
            if not is_allowed_sender(str(message.get("From", ""))):
                continue
            message_date = parse_message_date(str(message.get("Date", "")))
            if not is_date_within_window(message_date, requested_at):
                continue
            otp = extract_otp_from_message(message)
            if otp is not None:
                return otp
        return None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _command_timeout() -> float:
    return 10.0

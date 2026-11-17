"""IMAP-based implementation of MailOtpProviderProtocol."""

import asyncio
import contextlib
import logging
import random
import weakref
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

DEFAULT_TIMEOUT_SECONDS = 50.0
QUEUE_WAIT_TIMEOUT_SECONDS = 60.0
DEFAULT_POLL_INTERVAL_SECONDS = 0.75
DEFAULT_INITIAL_DELAY_SECONDS = 2.5
DEFAULT_MIN_POLL_JITTER_SECONDS = 1.2
DEFAULT_MAX_POLL_JITTER_SECONDS = 2.0
GOLDEN_WINDOW_SECONDS = 18.0
GOLDEN_POLL_INTERVAL_SECONDS = 1.5
GOLDEN_JITTER_SECONDS = 0.3
TAIL_POLL_INTERVAL_SECONDS = 3.0
TAIL_JITTER_SECONDS = 0.5
MIN_POLL_DELAY_SECONDS = 0.8
MAX_CONCURRENCY_PER_HOST = 5
MAX_CANDIDATES_PER_POLL = 20
DATE_GRACE_SECONDS = 30.0

ClientFactory = Callable[[str, int, float], ImapClientProtocol]

logger = logging.getLogger("xbox_manager.mail_otp")


def _default_client_factory(host: str, port: int, timeout: float) -> ImapClient:
    return ImapClient(host=host, port=port, timeout=timeout, verify_ssl=False)


class ImapOtpProvider:
    """Poll a mailbox through IMAP SSL and return the freshest valid OTP."""

    def __init__(
        self,
        repository: MailRepositoryProtocol | None = None,
        secret_store: SecretStoreProtocol | None = None,
        client_factory: ClientFactory = _default_client_factory,
        max_concurrency: int = MAX_CONCURRENCY_PER_HOST,
        poll_interval: float | None = None,
        max_candidates: int = MAX_CANDIDATES_PER_POLL,
        initial_delay: float = DEFAULT_INITIAL_DELAY_SECONDS,
        queue_wait_timeout: float = QUEUE_WAIT_TIMEOUT_SECONDS,
    ) -> None:
        if max_concurrency <= 0:
            raise ValueError("max_concurrency must be positive.")
        if poll_interval is not None and poll_interval <= 0:
            raise ValueError("poll_interval must be positive.")
        if max_candidates <= 0:
            raise ValueError("max_candidates must be positive.")
        if initial_delay < 0:
            raise ValueError("initial_delay must be non-negative.")
        if queue_wait_timeout <= 0:
            raise ValueError("queue_wait_timeout must be positive.")
        self._repository = repository
        self._secret_store = secret_store
        self._client_factory = client_factory
        self._max_concurrency = max_concurrency
        self._poll_interval = poll_interval
        self._max_candidates = max_candidates
        self._initial_delay = initial_delay
        self._queue_wait_timeout = queue_wait_timeout
        self._semaphores: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[str, asyncio.Semaphore]
        ] = weakref.WeakKeyDictionary()
        self._fallback_semaphores: dict[str, asyncio.Semaphore] = {}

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
        if not config.use_ssl:
            raise MailServerError("Only IMAP SSL connections are supported.")
        password = self._resolve_password(credential)

        # Queue admission and polling share two independent deadlines.  Waiting
        # for a host slot can never consume the OTP execution budget, and a
        # saturated host fails fast instead of hanging the whole worker.
        semaphore = self._semaphore_for(config)
        try:
            await asyncio.wait_for(semaphore.acquire(), timeout=self._queue_wait_timeout)
        except TimeoutError:
            logger.warning(
                "IMAP host %s is saturated; OTP queue wait exceeded %.1fs.",
                config.mail_host,
                self._queue_wait_timeout,
            )
            return None

        try:
            async with asyncio.timeout(timeout_seconds):
                return await self._poll(
                    config=config,
                    mailbox_address=credential.mailbox_address,
                    password=password,
                    requested_at=requested_utc,
                    timeout_seconds=timeout_seconds,
                )
        except TimeoutError:
            return None
        finally:
            semaphore.release()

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
        self._fallback_semaphores.clear()

    def _semaphore_for(self, config: MailServerConfig) -> asyncio.Semaphore:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        key = f"{config.mail_host}:{config.port}"
        registry: dict[str, asyncio.Semaphore]
        if loop is None:
            registry = self._fallback_semaphores
        else:
            registry = self._semaphores.get(loop) or {}
            self._semaphores[loop] = registry
        semaphore = registry.get(key)
        if semaphore is None:
            semaphore = asyncio.Semaphore(self._max_concurrency)
            registry[key] = semaphore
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
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> str | None:
        client = self._client_factory(config.mail_host, config.port, _command_timeout())
        try:
            await client.connect()
            await client.login(mailbox_address, password)
            await client.select_readonly()

            # Phase 1: initial silence. SMTP delivery is never instant, so
            # querying during the first seconds only stresses the mail server.
            if self._initial_delay > 0 and timeout_seconds > self._initial_delay:
                await asyncio.sleep(self._initial_delay)

            since = utc_today(requested_at - timedelta(seconds=DATE_GRACE_SECONDS))
            start_time = asyncio.get_running_loop().time()
            while True:
                uids = await client.search_uids(MICROSOFT_SENDER_DOMAIN, since)
                otp = await self._extract_from_uids(client, uids, requested_at)
                if otp is not None:
                    return otp
                elapsed = asyncio.get_running_loop().time() - start_time
                delay = self._poll_delay(elapsed)
                await asyncio.sleep(delay)
        finally:
            with contextlib.suppress(Exception):
                await client.logout()

    def _poll_delay(self, elapsed_seconds: float) -> float:
        """Return the next poll delay for the current adaptive polling phase."""
        if self._poll_interval is not None:
            return self._poll_interval
        if elapsed_seconds < GOLDEN_WINDOW_SECONDS:
            # Phase 2: golden window (90% of OTP emails arrive here).
            delay = GOLDEN_POLL_INTERVAL_SECONDS + random.uniform(
                -GOLDEN_JITTER_SECONDS, GOLDEN_JITTER_SECONDS
            )
        else:
            # Phase 3: tail backoff to relieve the mail host and avoid Fail2ban.
            delay = TAIL_POLL_INTERVAL_SECONDS + random.uniform(
                -TAIL_JITTER_SECONDS, TAIL_JITTER_SECONDS
            )
        return max(MIN_POLL_DELAY_SECONDS, delay)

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

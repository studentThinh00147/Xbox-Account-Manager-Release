"""Unit tests for the IMAP OTP provider against fake IMAP servers."""

import asyncio
import contextlib
import time
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest

from xbox_manager.core.dto import MailAccountCredential, MailServerConfig
from xbox_manager.core.exceptions import (
    MailAuthError,
    MailServerError,
    OtpTimeoutError,
)
from xbox_manager.core.protocols import MailOtpProviderProtocol
from xbox_manager.infrastructure.mail import imap_otp_provider
from xbox_manager.infrastructure.mail.imap_otp_provider import (
    GOLDEN_POLL_INTERVAL_SECONDS,
    GOLDEN_WINDOW_SECONDS,
    MIN_POLL_DELAY_SECONDS,
    TAIL_POLL_INTERVAL_SECONDS,
    ImapOtpProvider,
)
from xbox_manager.infrastructure.mail.otp_parser import MICROSOFT_SENDER_DOMAIN
from xbox_manager.infrastructure.security.dpapi_store import DevFallbackSecretStore


def _raw_email(
    body: str,
    *,
    sender: str = f"Microsoft <accountprotection@{MICROSOFT_SENDER_DOMAIN}>",
    date_value: str | None = None,
) -> bytes:
    date_header = date_value if date_value is not None else format_datetime(datetime.now(UTC))
    return (
        f"From: {sender}\r\n"
        "To: mailbox@example.com\r\n"
        "Subject: Microsoft account security code\r\n"
        f"Date: {date_header}\r\n"
        "MIME-Version: 1.0\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "Content-Transfer-Encoding: 8bit\r\n"
        "\r\n"
        f"{body}"
    ).encode()


class FakeImapClient:
    def __init__(
        self,
        host: str,
        port: int,
        timeout: float,
        messages: dict[str, bytes] | None = None,
        calls: list[tuple[str, str]] | None = None,
        search_delay: float = 0.0,
        login_error: Exception | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.messages = messages or {}
        self.calls = calls if calls is not None else []
        self.search_delay = search_delay
        self.login_error = login_error
        self.login_username: str | None = None
        self.login_password: str | None = None

    async def connect(self) -> None:
        self.calls.append(("connect", f"{self.host}:{self.port}"))

    async def login(self, username: str, password: str) -> None:
        self.calls.append(("login", username))
        self.login_username = username
        self.login_password = password
        if self.login_error is not None:
            raise self.login_error

    async def select_readonly(self, mailbox: str = "INBOX") -> None:
        self.calls.append(("select", mailbox))

    async def search_uids(self, sender: str, _since: object) -> list[str]:
        self.calls.append(("search", sender))
        if self.search_delay > 0:
            await asyncio.sleep(self.search_delay)
        return list(self.messages)

    async def fetch_raw(self, uid: str) -> bytes:
        self.calls.append(("fetch", uid))
        return self.messages.get(uid, b"")

    async def logout(self) -> None:
        self.calls.append(("logout", ""))


class ClientFactorySpy:
    def __init__(
        self,
        messages: dict[str, bytes] | None = None,
        search_delay: float = 0.0,
        login_error: Exception | None = None,
    ) -> None:
        self.messages = messages or {}
        self.search_delay = search_delay
        self.login_error = login_error
        self.created: list[FakeImapClient] = []

    def __call__(self, host: str, port: int, timeout: float) -> FakeImapClient:
        client = FakeImapClient(
            host,
            port,
            timeout,
            messages=self.messages,
            search_delay=self.search_delay,
            login_error=self.login_error,
        )
        self.created.append(client)
        return client


class FakeMailRepository:
    def __init__(self, config: MailServerConfig) -> None:
        self.config = config
        self.requested_mailboxes: list[str] = []

    def resolve_server_config(self, mailbox_address: str) -> MailServerConfig:
        self.requested_mailboxes.append(mailbox_address)
        return self.config


def _credential(password: str = "MailboxPass123") -> MailAccountCredential:
    return MailAccountCredential(
        account_id=1,
        mailbox_address="mailbox@example.test",
        password=password,
    )


@pytest.mark.unit
class TestImapOtpProviderSuccess:
    def test_returns_fresh_otp_and_cleans_up(self) -> None:
        factory = ClientFactorySpy({"42": _raw_email("Your verification code is 123456")})
        provider = ImapOtpProvider(client_factory=factory)
        provider_credential = _credential()

        otp = asyncio.run(
            provider.fetch_otp(
                provider_credential,
                datetime.now(UTC),
                timeout_seconds=1.0,
            )
        )

        assert otp == "123456"
        client = factory.created[0]
        assert client.host == "mail.example.test"
        assert client.port == 993
        assert client.login_username == "mailbox@example.test"
        assert client.login_password == "MailboxPass123"
        assert client.calls[0][0] == "connect"
        assert client.calls[1][0] == "login"
        assert client.calls[2] == ("select", "INBOX")
        assert client.calls[3][0] == "search"
        assert client.calls[4] == ("fetch", "42")
        assert client.calls[-1][0] == "logout"

    def test_decrypts_mailbox_password_from_secret_store(self) -> None:
        store = DevFallbackSecretStore()
        encrypted = store.encrypt(b"MailboxPass123")
        credential = MailAccountCredential(
            account_id=1,
            mailbox_address="mailbox@example.test",
            encrypted_mail_password_blob=encrypted,
        )
        factory = ClientFactorySpy({"42": _raw_email("Your verification code is 654321")})
        provider = ImapOtpProvider(secret_store=store, client_factory=factory)

        otp = asyncio.run(provider.fetch_otp(credential, datetime.now(UTC), 1.0))

        assert otp == "654321"
        assert factory.created[0].login_password == "MailboxPass123"
        assert "MailboxPass123" not in repr(credential)

    def test_uses_repository_server_config(self) -> None:
        config = MailServerConfig(domain="example.test", mail_host="imap.example.test")
        repository = FakeMailRepository(config)
        factory = ClientFactorySpy({"42": _raw_email("Your verification code is 111222")})
        provider = ImapOtpProvider(repository=repository, client_factory=factory)

        result = asyncio.run(provider.fetch_otp(_credential(), datetime.now(UTC), 1.0))

        assert result == "111222"
        assert repository.requested_mailboxes == ["mailbox@example.test"]
        assert factory.created[0].host == "imap.example.test"

    def test_provider_satisfies_runtime_protocol(self) -> None:
        provider = ImapOtpProvider(client_factory=ClientFactorySpy())
        assert isinstance(provider, MailOtpProviderProtocol)


@pytest.mark.unit
class TestImapOtpProviderFiltering:
    def test_old_email_is_rejected(self) -> None:
        now = datetime.now(UTC)
        factory = ClientFactorySpy(
            {
                "42": _raw_email(
                    "Your verification code is 123456",
                    date_value=format_datetime(now - timedelta(minutes=5)),
                )
            }
        )
        provider = ImapOtpProvider(client_factory=factory)

        result = asyncio.run(provider.fetch_otp(_credential(), now, timeout_seconds=0.05))

        assert result is None

    def test_wrong_sender_is_rejected(self) -> None:
        now = datetime.now(UTC)
        factory = ClientFactorySpy(
            {
                "42": _raw_email(
                    "Your verification code is 123456",
                    sender="Attacker <accountprotection@evil.example>",
                )
            }
        )
        provider = ImapOtpProvider(client_factory=factory)

        result = asyncio.run(provider.fetch_otp(_credential(), now, timeout_seconds=0.05))

        assert result is None

    def test_invalid_credentials_are_not_retried(self) -> None:
        factory = ClientFactorySpy(login_error=MailAuthError("bad credentials"))
        provider = ImapOtpProvider(client_factory=factory)

        with pytest.raises(MailAuthError):
            asyncio.run(provider.fetch_otp(_credential(), datetime.now(UTC), 1.0))

        assert len(factory.created) == 1
        assert [call[0] for call in factory.created[0].calls] == ["connect", "login", "logout"]

    def test_missing_password_fails_before_connecting(self) -> None:
        credential = MailAccountCredential(
            account_id=1,
            mailbox_address="mailbox@example.test",
            encrypted_mail_password_blob=b"ciphertext",
        )
        factory = ClientFactorySpy()
        provider = ImapOtpProvider(client_factory=factory)

        with pytest.raises(MailAuthError):
            asyncio.run(provider.fetch_otp(credential, datetime.now(UTC), 1.0))
        assert factory.created == []

    def test_disabled_server_config_fails_fast(self) -> None:
        config = MailServerConfig(
            domain="example.test",
            mail_host="mail.example.test",
            enabled=False,
        )
        provider = ImapOtpProvider(
            repository=FakeMailRepository(config),
            client_factory=ClientFactorySpy(),
        )

        with pytest.raises(MailServerError):
            asyncio.run(provider.fetch_otp(_credential(), datetime.now(UTC), 1.0))


@pytest.mark.unit
class TestImapOtpProviderTimeout:
    def test_returns_none_after_deadline(self) -> None:
        provider = ImapOtpProvider(
            client_factory=ClientFactorySpy(),
            poll_interval=0.01,
        )
        started = time.monotonic()

        result = asyncio.run(
            provider.fetch_otp(_credential(), datetime.now(UTC), timeout_seconds=0.05)
        )
        elapsed = time.monotonic() - started

        assert result is None
        assert elapsed < 1.0

    def test_fetch_otp_or_raise_emits_typed_timeout(self) -> None:
        provider = ImapOtpProvider(
            client_factory=ClientFactorySpy(),
            poll_interval=0.01,
        )

        with pytest.raises(OtpTimeoutError):
            asyncio.run(
                provider.fetch_otp_or_raise(
                    _credential(),
                    datetime.now(UTC),
                    timeout_seconds=0.05,
                )
            )

    def test_zero_timeout_returns_none(self) -> None:
        factory = ClientFactorySpy()
        provider = ImapOtpProvider(client_factory=factory)

        result = asyncio.run(provider.fetch_otp(_credential(), datetime.now(UTC), 0.0))

        assert result is None
        assert factory.created == []


class SlowImapClient(FakeImapClient):
    active = 0
    max_active = 0

    async def connect(self) -> None:
        type(self).active += 1
        type(self).max_active = max(type(self).max_active, type(self).active)
        await super().connect()

    async def search_uids(self, _sender: str, _since: object) -> list[str]:
        await asyncio.sleep(0.01)
        return []

    async def logout(self) -> None:
        await super().logout()
        type(self).active -= 1


@pytest.mark.unit
class TestImapOtpProviderConcurrency:
    def test_semaphore_limits_concurrent_sessions_per_host(self) -> None:
        SlowImapClient.active = 0
        SlowImapClient.max_active = 0

        def factory(host: str, port: int, timeout: float) -> SlowImapClient:
            return SlowImapClient(host, port, timeout)

        provider = ImapOtpProvider(client_factory=factory, poll_interval=0.01)

        async def scenario() -> list[str | None]:
            return await asyncio.gather(
                *[
                    provider.fetch_otp(_credential(), datetime.now(UTC), timeout_seconds=0.5)
                    for _ in range(6)
                ]
            )

        results = asyncio.run(scenario())

        assert results == [None] * 6
        assert SlowImapClient.max_active == 5

    def test_semaphores_are_isolated_per_server(self) -> None:
        provider = ImapOtpProvider(client_factory=ClientFactorySpy())
        first = provider._semaphore_for(
            MailServerConfig(domain="one.test", mail_host="mail.one.test")
        )
        second = provider._semaphore_for(
            MailServerConfig(domain="two.test", mail_host="mail.two.test")
        )
        same_first = provider._semaphore_for(
            MailServerConfig(domain="alias.test", mail_host="mail.one.test")
        )

        assert first is not second
        assert first is same_first

    def test_semaphore_wait_does_not_consume_polling_timeout(self) -> None:
        """When slot is delayed, polling timeout only begins after acquiring slot."""

        class TimedImapClient(FakeImapClient):
            async def search_uids(self, _sender: str, _since: object) -> list[str]:
                await asyncio.sleep(0.04)
                return []

        def factory(host: str, port: int, timeout: float) -> TimedImapClient:
            return TimedImapClient(host, port, timeout)

        provider = ImapOtpProvider(
            client_factory=factory,
            max_concurrency=1,
            poll_interval=0.01,
        )

        async def scenario() -> list[str | None]:
            t1 = asyncio.create_task(
                provider.fetch_otp(_credential(), datetime.now(UTC), timeout_seconds=0.1)
            )
            await asyncio.sleep(0.01)
            t2 = asyncio.create_task(
                provider.fetch_otp(_credential(), datetime.now(UTC), timeout_seconds=0.1)
            )
            return await asyncio.gather(t1, t2)

        results = asyncio.run(scenario())
        assert len(results) == 2

    def test_queue_wait_timeout_fails_fast_without_creating_a_client(self) -> None:
        """A saturated host must not consume the OTP timeout or open a session."""

        class HangingImapClient(FakeImapClient):
            async def search_uids(self, _sender: str, _since: object) -> list[str]:
                await asyncio.sleep(5.0)
                return []

        created: list[HangingImapClient] = []

        def factory(host: str, port: int, timeout: float) -> HangingImapClient:
            client = HangingImapClient(host, port, timeout)
            created.append(client)
            return client

        provider = ImapOtpProvider(
            client_factory=factory,
            max_concurrency=1,
            poll_interval=0.01,
            initial_delay=0.0,
            queue_wait_timeout=0.05,
        )

        async def scenario() -> str | None:
            holder = asyncio.create_task(
                provider.fetch_otp(_credential(), datetime.now(UTC), timeout_seconds=5.0)
            )
            await asyncio.sleep(0.02)
            try:
                return await provider.fetch_otp(
                    _credential(), datetime.now(UTC), timeout_seconds=1.0
                )
            finally:
                holder.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await holder

        assert asyncio.run(scenario()) is None
        assert len(created) == 1
        assert [call[0] for call in created[0].calls[:3]] == ["connect", "login", "select"]


@pytest.mark.unit
class TestImapOtpProviderAdaptivePolling:
    def test_golden_window_uses_tight_interval_and_jitter(self, monkeypatch) -> None:
        monkeypatch.setattr(
            imap_otp_provider.random,
            "uniform",
            lambda _low, high: high,
        )
        provider = ImapOtpProvider(client_factory=ClientFactorySpy())

        delay = provider._poll_delay(0.0)

        assert delay == pytest.approx(GOLDEN_POLL_INTERVAL_SECONDS + 0.3)

    def test_tail_phase_backs_off_after_golden_window(self, monkeypatch) -> None:
        monkeypatch.setattr(
            imap_otp_provider.random,
            "uniform",
            lambda _low, high: high,
        )
        provider = ImapOtpProvider(client_factory=ClientFactorySpy())

        golden_edge = provider._poll_delay(GOLDEN_WINDOW_SECONDS - 0.001)
        tail = provider._poll_delay(GOLDEN_WINDOW_SECONDS)

        assert golden_edge == pytest.approx(GOLDEN_POLL_INTERVAL_SECONDS + 0.3)
        assert tail == pytest.approx(TAIL_POLL_INTERVAL_SECONDS + 0.5)

    def test_delay_never_drops_below_minimum(self, monkeypatch) -> None:
        monkeypatch.setattr(
            imap_otp_provider.random,
            "uniform",
            lambda _low, _high: -10.0,
        )
        provider = ImapOtpProvider(client_factory=ClientFactorySpy())

        assert provider._poll_delay(0.0) == MIN_POLL_DELAY_SECONDS
        assert provider._poll_delay(GOLDEN_WINDOW_SECONDS) == MIN_POLL_DELAY_SECONDS

    def test_explicit_poll_interval_disables_adaptive_phases(self) -> None:
        provider = ImapOtpProvider(client_factory=ClientFactorySpy(), poll_interval=0.25)

        assert provider._poll_delay(0.0) == 0.25
        assert provider._poll_delay(GOLDEN_WINDOW_SECONDS * 10) == 0.25

    def test_initial_silence_delays_the_first_search(self) -> None:
        search_times: list[float] = []

        class TimedSearchClient(FakeImapClient):
            async def search_uids(self, sender: str, since: object) -> list[str]:
                search_times.append(time.monotonic())
                return await super().search_uids(sender, since)

        created: list[TimedSearchClient] = []

        def factory(host: str, port: int, timeout: float) -> TimedSearchClient:
            client = TimedSearchClient(host, port, timeout)
            created.append(client)
            return client

        provider = ImapOtpProvider(
            client_factory=factory,
            initial_delay=0.05,
            poll_interval=0.01,
        )
        started = time.monotonic()

        result = asyncio.run(
            provider.fetch_otp(_credential(), datetime.now(UTC), timeout_seconds=0.12)
        )

        assert result is None
        assert search_times
        assert search_times[0] - started >= 0.04
        assert created[0].calls[2] == ("select", "INBOX")
        assert created[0].calls[3][0] == "search"


@pytest.mark.unit
class TestImapOtpProviderCancellation:
    def test_cancellation_still_logs_out(self) -> None:
        factory = ClientFactorySpy(search_delay=5.0)
        provider = ImapOtpProvider(client_factory=factory, poll_interval=0.01)

        async def scenario() -> None:
            task = asyncio.create_task(
                provider.fetch_otp(_credential(), datetime.now(UTC), timeout_seconds=10.0)
            )
            await asyncio.sleep(0.05)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        asyncio.run(scenario())

        assert any(call[0] == "logout" for call in factory.created[0].calls)

"""Unit tests for the blocking IMAP SSL client wrapper."""

import asyncio
import imaplib
from datetime import UTC, date, datetime
from typing import ClassVar

import pytest

from xbox_manager.core.exceptions import MailAuthError, MailServerError
from xbox_manager.infrastructure.mail import imap_client as imap_client_module
from xbox_manager.infrastructure.mail.imap_client import (
    ImapClient,
    create_imap_ssl_context,
    format_imap_date,
    utc_today,
)


class FakeImapConnection:
    instances: ClassVar[list["FakeImapConnection"]] = []
    connect_error: ClassVar[Exception | None] = None
    login_error: ClassVar[Exception | None] = None
    select_status: ClassVar[str] = "OK"
    search_status: ClassVar[str] = "OK"
    fetch_status: ClassVar[str] = "OK"

    def __init__(
        self,
        host: str,
        port: int,
        ssl_context: object = None,
        timeout: float | None = None,
    ) -> None:
        if type(self).connect_error is not None:
            raise type(self).connect_error
        self.host = host
        self.port = port
        self.ssl_context = ssl_context
        self.timeout = timeout
        self.commands: list[tuple[str, ...]] = []
        self.login_args: tuple[str, str] | None = None
        self.select_args: tuple[str, bool] | None = None
        self.logged_out = False
        self.search_data: list[bytes] = [b"3 5 5 7"]
        self.fetch_payload = b"raw-message-bytes"
        type(self).instances.append(self)

    def login(self, username: str, password: str) -> tuple[str, list[bytes]]:
        if type(self).login_error is not None:
            raise type(self).login_error
        self.login_args = (username, password)
        return "OK", [b"logged-in"]

    def select(self, mailbox: str = "INBOX", readonly: bool = False) -> tuple[str, list[bytes]]:
        self.select_args = (mailbox, readonly)
        return type(self).select_status, [b"1"]

    def uid(self, command: str, *args: str) -> tuple[str, list[object]]:
        self.commands.append((command, *args))
        if command == "SEARCH":
            return type(self).search_status, list(self.search_data)
        if command == "FETCH":
            return type(self).fetch_status, [(b"1 (UID 5 BODY[] {16}", self.fetch_payload)]
        return "BAD", []

    def logout(self) -> tuple[str, list[bytes]]:
        self.logged_out = True
        return "BYE", [b"bye"]


class FakeSocket:
    def __init__(self) -> None:
        self.timeout: float | None = None
        self.closed = False

    def settimeout(self, value: float) -> None:
        self.timeout = value

    def shutdown(self, _how: int) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class FakeImapConnectionWithSocket(FakeImapConnection):
    def __init__(
        self,
        host: str,
        port: int,
        ssl_context: object = None,
        timeout: float | None = None,
    ) -> None:
        super().__init__(host, port, ssl_context=ssl_context, timeout=timeout)
        self.sock = FakeSocket()


def _patch_connection(
    monkeypatch: pytest.MonkeyPatch, connection: type[FakeImapConnection]
) -> None:
    connection.instances = []
    monkeypatch.setattr(imap_client_module.imaplib, "IMAP4_SSL", connection)


@pytest.mark.unit
class TestImapClientCommands:
    def test_connect_login_examine_search_and_peek_fetch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_connection(monkeypatch, FakeImapConnection)

        async def scenario() -> tuple[list[str], bytes, ImapClient]:
            client = ImapClient("mail.example.test", 993, timeout=7.5)
            await client.connect()
            await client.login("mailbox@example.test", "MailboxPass123")
            await client.select_readonly()
            uids = await client.search_uids("accountprotection.microsoft.com", date(2026, 11, 10))
            raw = await client.fetch_raw("5")
            await client.logout()
            return uids, raw, client

        uids, raw, client = asyncio.run(scenario())

        assert uids == ["3", "5", "7"]
        assert raw == b"raw-message-bytes"
        connection = FakeImapConnection.instances[0]
        assert connection.host == "mail.example.test"
        assert connection.port == 993
        assert connection.timeout == 7.5
        assert connection.ssl_context is not None
        assert connection.login_args == ("mailbox@example.test", "MailboxPass123")
        assert connection.select_args == ("INBOX", True)
        assert connection.commands == [
            ("SEARCH", "FROM", '"accountprotection.microsoft.com"', "SINCE", "10-Nov-2026"),
            ("FETCH", "5", "(BODY.PEEK[])"),
        ]
        assert all(
            "BODY[]" not in command[2] or "PEEK" in command[2]
            for command in connection.commands
            if len(command) > 2
        )
        assert connection.logged_out
        assert client.is_connected is False

    def test_connect_applies_timeout_to_the_blocking_socket(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_connection(monkeypatch, FakeImapConnectionWithSocket)

        async def scenario() -> ImapClient:
            client = ImapClient("mail.example.test", 993, timeout=7.5)
            await client.connect()
            return client

        client = asyncio.run(scenario())

        connection = FakeImapConnectionWithSocket.instances[0]
        assert connection.sock is not None
        assert connection.sock.timeout == 7.5
        asyncio.run(client.logout())

    def test_async_context_manager_connects_and_logs_out(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_connection(monkeypatch, FakeImapConnection)

        async def scenario() -> None:
            async with ImapClient("mail.example.test") as client:
                assert client.is_connected

        asyncio.run(scenario())

        assert FakeImapConnection.instances[0].logged_out


@pytest.mark.unit
class TestImapClientErrors:
    def test_connect_error_maps_to_mail_server_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class FailingConnection(FakeImapConnection):
            connect_error = OSError("tls failed")

        _patch_connection(monkeypatch, FailingConnection)

        with pytest.raises(MailServerError):
            asyncio.run(ImapClient("mail.example.test").connect())

    def test_login_error_maps_to_mail_auth_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class FailingConnection(FakeImapConnection):
            login_error = imaplib.IMAP4.error("bad credentials")

        _patch_connection(monkeypatch, FailingConnection)

        async def scenario() -> None:
            client = ImapClient("mail.example.test")
            await client.connect()
            await client.login("user@example.com", "wrong")

        with pytest.raises(MailAuthError):
            asyncio.run(scenario())

    def test_select_rejection_maps_to_mail_server_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class RejectingConnection(FakeImapConnection):
            select_status = "NO"

        _patch_connection(monkeypatch, RejectingConnection)

        async def scenario() -> None:
            client = ImapClient("mail.example.test")
            await client.connect()
            await client.select_readonly()

        with pytest.raises(MailServerError):
            asyncio.run(scenario())

    def test_search_rejection_maps_to_mail_server_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class RejectingConnection(FakeImapConnection):
            search_status = "NO"

        _patch_connection(monkeypatch, RejectingConnection)

        async def scenario() -> None:
            client = ImapClient("mail.example.test")
            await client.connect()
            await client.search_uids("accountprotection.microsoft.com", date(2026, 11, 10))

        with pytest.raises(MailServerError):
            asyncio.run(scenario())

    def test_fetch_rejection_maps_to_mail_server_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class RejectingConnection(FakeImapConnection):
            fetch_status = "NO"

        _patch_connection(monkeypatch, RejectingConnection)

        async def scenario() -> None:
            client = ImapClient("mail.example.test")
            await client.connect()
            await client.fetch_raw("5")

        with pytest.raises(MailServerError):
            asyncio.run(scenario())

    def test_operations_require_connection(self) -> None:
        client = ImapClient("mail.example.test")
        with pytest.raises(MailServerError):
            asyncio.run(client.login("user", "pass"))
        with pytest.raises(MailServerError):
            asyncio.run(client.select_readonly())
        with pytest.raises(MailServerError):
            asyncio.run(client.fetch_raw("1"))
        with pytest.raises(MailServerError):
            asyncio.run(client.search_uids("sender", date.today()))

    def test_logout_is_safe_without_connection(self) -> None:
        asyncio.run(ImapClient("mail.example.test").logout())


@pytest.mark.unit
class TestImapHelpers:
    def test_format_imap_date_is_locale_independent(self) -> None:
        assert format_imap_date(date(2026, 1, 5)) == "05-Jan-2026"
        assert format_imap_date(datetime(2026, 12, 31, 23, 59, tzinfo=UTC)) == "31-Dec-2026"

    def test_utc_today_converts_timezone(self) -> None:
        value = datetime(2026, 11, 10, 23, 30, tzinfo=UTC)
        assert utc_today(value) == date(2026, 11, 10)

    def test_search_uid_parser_ignores_non_numeric_tokens(self) -> None:
        from xbox_manager.infrastructure.mail.imap_client import _parse_search_uids

        assert _parse_search_uids([b"1 2 2 abc", b"3"]) == ["1", "2", "3"]
        assert _parse_search_uids(None) == []

    def test_create_imap_ssl_context_verify_modes(self) -> None:
        import ssl

        insecure_ctx = create_imap_ssl_context(verify_ssl=False)
        assert insecure_ctx.check_hostname is False
        assert insecure_ctx.verify_mode == ssl.CERT_NONE

        secure_ctx = create_imap_ssl_context(verify_ssl=True)
        assert secure_ctx.check_hostname is True
        assert secure_ctx.verify_mode == ssl.CERT_REQUIRED

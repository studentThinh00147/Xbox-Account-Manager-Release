"""Unit tests for ImapConnectionProbe error classification and latency."""

import imaplib
import socket
import ssl
from typing import Any, ClassVar

import pytest

from xbox_manager.core.dto import MailProbeErrorCode, MailProbeStage
from xbox_manager.infrastructure.mail import imap_probe
from xbox_manager.infrastructure.mail.imap_probe import ImapConnectionProbe


class FakeImapConnection:
    instances: ClassVar[list["FakeImapConnection"]] = []
    init_error: Exception | None = None
    logout_error: Exception | None = None
    init_args: tuple[Any, ...] | None = None

    def __init__(self, *args: Any, **_kwargs: Any) -> None:
        type(self).init_args = args
        type(self).instances.append(self)
        if type(self).init_error is not None:
            raise type(self).init_error

    def logout(self) -> None:
        if type(self).logout_error is not None:
            raise type(self).logout_error


@pytest.fixture
def fake_connection(monkeypatch: pytest.MonkeyPatch) -> type[FakeImapConnection]:
    FakeImapConnection.instances = []
    FakeImapConnection.init_error = None
    FakeImapConnection.logout_error = None
    FakeImapConnection.init_args = None
    monkeypatch.setattr(imap_probe.imaplib, "IMAP4_SSL", FakeImapConnection)
    return FakeImapConnection


@pytest.mark.unit
class TestImapConnectionProbeSuccess:
    def test_success_reports_done_and_latency(
        self, fake_connection: type[FakeImapConnection]
    ) -> None:
        probe = ImapConnectionProbe(timeout_seconds=3.0)

        result = probe.test("mail.example.test", 993)

        assert result.ok
        assert result.stage == MailProbeStage.DONE
        assert result.latency_ms is not None
        assert result.latency_ms >= 0
        assert result.error_code is None
        assert fake_connection.init_args == ("mail.example.test", 993)

    def test_success_survives_logout_error(self, fake_connection: type[FakeImapConnection]) -> None:
        fake_connection.logout_error = OSError("already closed")
        probe = ImapConnectionProbe()

        result = probe.test("mail.example.test", 993)

        assert result.ok
        assert len(fake_connection.instances) == 1

    def test_custom_timeout_is_accepted(self) -> None:
        probe = ImapConnectionProbe(timeout_seconds=7.5)

        assert probe.timeout_seconds == 7.5

    def test_invalid_timeout_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            ImapConnectionProbe(timeout_seconds=0)


@pytest.mark.unit
class TestImapConnectionProbeFailures:
    @pytest.mark.parametrize(
        ("error", "stage", "code"),
        [
            (
                socket.gaierror("unknown host"),
                MailProbeStage.DNS,
                MailProbeErrorCode.DNS_NOT_FOUND,
            ),
            (
                ConnectionRefusedError("refused"),
                MailProbeStage.TCP,
                MailProbeErrorCode.CONNECTION_REFUSED,
            ),
            (
                TimeoutError("timed out"),
                MailProbeStage.TCP,
                MailProbeErrorCode.TIMEOUT,
            ),
            (
                ssl.SSLCertVerificationError("bad certificate"),
                MailProbeStage.TLS,
                MailProbeErrorCode.TLS_CERTIFICATE_INVALID,
            ),
            (
                ssl.SSLError("bad handshake"),
                MailProbeStage.TLS,
                MailProbeErrorCode.TLS_HANDSHAKE_FAILED,
            ),
            (
                imaplib.IMAP4.error("bad greeting"),
                MailProbeStage.GREETING,
                MailProbeErrorCode.IMAP_GREETING_INVALID,
            ),
            (
                OSError("network unreachable"),
                MailProbeStage.TCP,
                MailProbeErrorCode.HOST_UNREACHABLE,
            ),
        ],
    )
    def test_exception_maps_to_error_code(
        self,
        fake_connection: type[FakeImapConnection],
        error: Exception,
        stage: MailProbeStage,
        code: MailProbeErrorCode,
    ) -> None:
        fake_connection.init_error = error
        probe = ImapConnectionProbe()

        result = probe.test("mail.example.test", 993)

        assert not result.ok
        assert result.stage == stage
        assert result.error_code == code
        assert result.latency_ms is None
        assert result.error_message is not None

    def test_unknown_exception_maps_to_unknown_code(
        self, fake_connection: type[FakeImapConnection]
    ) -> None:
        fake_connection.init_error = RuntimeError("unexpected")
        probe = ImapConnectionProbe()

        result = probe.test("mail.example.test", 993)

        assert not result.ok
        assert result.error_code == MailProbeErrorCode.UNKNOWN
        assert result.error_message is not None
        assert "unexpected" not in result.error_message

    def test_error_message_does_not_expose_credentials(
        self, fake_connection: type[FakeImapConnection]
    ) -> None:
        fake_connection.init_error = OSError("password=SuperSecret")
        probe = ImapConnectionProbe()

        result = probe.test("mail.example.test", 993)

        assert result.error_message is not None
        assert "SuperSecret" not in result.error_message

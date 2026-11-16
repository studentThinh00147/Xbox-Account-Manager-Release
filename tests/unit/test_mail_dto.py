"""Unit tests for mail DTO invariants, exceptions, and protocol conformance."""

from datetime import UTC, datetime

import pytest

from xbox_manager.core.dto import MailAccountCredential, MailServerConfig
from xbox_manager.core.exceptions import (
    AppError,
    MailAuthError,
    MailServerError,
    OtpTimeoutError,
    UnsupportedProofTypeError,
    ValidationError,
)
from xbox_manager.core.protocols import MailOtpProviderProtocol, MailRepositoryProtocol
from xbox_manager.infrastructure.db.sqlite_mail_repo import SqliteMailRepository
from xbox_manager.infrastructure.mail.imap_otp_provider import ImapOtpProvider


@pytest.mark.unit
class TestMailServerConfig:
    def test_normalizes_domain_and_host(self) -> None:
        config = MailServerConfig(domain=" EXAMPLE.TEST ", mail_host=" MAIL.EXAMPLE.TEST ")

        assert config.domain == "example.test"
        assert config.mail_host == "mail.example.test"
        assert config.port == 993
        assert config.use_ssl
        assert config.enabled

    def test_defaults_are_utc_aware(self) -> None:
        config = MailServerConfig(domain="example.test", mail_host="mail.example.test")

        assert config.created_at.tzinfo == UTC
        assert config.updated_at.tzinfo == UTC

    @pytest.mark.parametrize("port", [1, 143, 993, 65535])
    def test_accepts_ports_within_valid_range(self, port: int) -> None:
        config = MailServerConfig(domain="example.test", mail_host="mail.example.test", port=port)

        assert config.port == port

    @pytest.mark.parametrize("port", [0, -1, 65536])
    def test_rejects_ports_outside_valid_range(self, port: int) -> None:
        with pytest.raises(ValidationError):
            MailServerConfig(domain="example.test", mail_host="mail.example.test", port=port)

    def test_rejects_disabled_ssl(self) -> None:
        with pytest.raises(ValidationError):
            MailServerConfig(domain="example.test", mail_host="mail.example.test", use_ssl=False)

    def test_rejects_host_with_scheme_or_path(self) -> None:
        with pytest.raises(ValidationError):
            MailServerConfig(domain="example.test", mail_host="https://mail.example.test")
        with pytest.raises(ValidationError):
            MailServerConfig(domain="example.test", mail_host="mail.example.test/inbox")

    def test_rejects_domain_with_at_sign(self) -> None:
        with pytest.raises(ValidationError):
            MailServerConfig(domain="user@example.test", mail_host="mail.example.test")

    def test_naive_timestamps_are_coerced_to_utc(self) -> None:
        config = MailServerConfig(
            domain="example.test",
            mail_host="mail.example.test",
            created_at=datetime(2026, 11, 10, 12, 0, 0),
        )

        assert config.created_at == datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC)


@pytest.mark.unit
class TestMailAccountCredential:
    def test_normalizes_mailbox_and_hides_password_from_repr(self) -> None:
        credential = MailAccountCredential(
            account_id=1,
            mailbox_address=" MAILBOX@EXAMPLE.TEST ",
            password="MailboxPass123",
        )

        assert credential.mailbox_address == "mailbox@example.test"
        assert "MailboxPass123" not in repr(credential)
        assert credential.password == "MailboxPass123"

    def test_requires_password_or_ciphertext(self) -> None:
        with pytest.raises(ValidationError):
            MailAccountCredential(account_id=1, mailbox_address="a@b.test")

    def test_requires_positive_account_id(self) -> None:
        with pytest.raises(ValidationError):
            MailAccountCredential(account_id=0, mailbox_address="a@b.test", password="x")

    def test_requires_valid_mailbox(self) -> None:
        with pytest.raises(ValidationError):
            MailAccountCredential(account_id=1, mailbox_address="invalid", password="x")

    def test_naive_updated_at_is_coerced(self) -> None:
        credential = MailAccountCredential(
            account_id=1,
            mailbox_address="a@b.test",
            password="x",
            updated_at=datetime(2026, 11, 10, 12, 0, 0),
        )

        assert credential.updated_at.tzinfo == UTC


@pytest.mark.unit
class TestMailExceptionHierarchy:
    @pytest.mark.parametrize(
        "error_type",
        [
            UnsupportedProofTypeError,
            MailAuthError,
            MailServerError,
            OtpTimeoutError,
        ],
    )
    def test_mail_errors_derive_from_app_error(self, error_type: type[AppError]) -> None:
        error = error_type("safe message")
        assert isinstance(error, AppError)
        assert str(error) == "safe message"


@pytest.mark.unit
class TestMailProtocols:
    def test_imap_provider_satisfies_protocol(self) -> None:
        assert isinstance(ImapOtpProvider(), MailOtpProviderProtocol)

    def test_sqlite_repository_satisfies_protocol(self) -> None:
        import sqlite3

        from xbox_manager.infrastructure.db.connection import configure_connection
        from xbox_manager.infrastructure.db.migrations import initialize_database
        from xbox_manager.infrastructure.security.dpapi_store import DevFallbackSecretStore

        connection = sqlite3.connect(":memory:")
        configure_connection(connection)
        initialize_database(connection)
        try:
            repository = SqliteMailRepository(connection, DevFallbackSecretStore())
            assert isinstance(repository, MailRepositoryProtocol)
        finally:
            connection.close()

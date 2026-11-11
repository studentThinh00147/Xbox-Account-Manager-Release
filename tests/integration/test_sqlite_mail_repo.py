"""Integration tests for SQLite mail configuration and encrypted credential storage."""

import sqlite3

import pytest

from xbox_manager.core.dto import MailAccountCredential, MailServerConfig
from xbox_manager.core.entities import Account
from xbox_manager.core.exceptions import DecryptionError, PersistenceError, ValidationError
from xbox_manager.infrastructure.db.sqlite_account_repo import SqliteAccountRepository
from xbox_manager.infrastructure.db.sqlite_mail_repo import (
    SqliteMailRepository,
    mailbox_domain,
)
from xbox_manager.infrastructure.security.dpapi_store import DevFallbackSecretStore


@pytest.fixture
def secret_store() -> DevFallbackSecretStore:
    return DevFallbackSecretStore(xor_key=0x5A)


@pytest.fixture
def mail_repo(
    in_memory_db: sqlite3.Connection, secret_store: DevFallbackSecretStore
) -> SqliteMailRepository:
    return SqliteMailRepository(in_memory_db, secret_store)


@pytest.fixture
def account_id(in_memory_db: sqlite3.Connection) -> int:
    account = SqliteAccountRepository(in_memory_db).create(
        Account(identifier="mailbox.owner@outlook.com")
    )
    assert account.id is not None
    return account.id


def _credential(account_id: int, password: str = "MailboxPass123") -> MailAccountCredential:
    return MailAccountCredential(
        account_id=account_id,
        mailbox_address="mailbox@example.test",
        password=password,
    )


@pytest.mark.integration
class TestMailServerConfigPersistence:
    def test_upsert_and_fetch_by_domain_case_insensitively(
        self, mail_repo: SqliteMailRepository
    ) -> None:
        stored = mail_repo.upsert_server_config(
            MailServerConfig(domain="EXAMPLE.TEST", mail_host="mail.example.test")
        )

        assert stored.id is not None
        assert stored.domain == "example.test"
        fetched = mail_repo.get_server_config_by_domain("Example.Test")
        assert fetched is not None
        assert fetched.mail_host == "mail.example.test"
        assert fetched.port == 993
        assert fetched.use_ssl
        assert fetched.enabled

    def test_upsert_updates_existing_domain(self, mail_repo: SqliteMailRepository) -> None:
        first = mail_repo.upsert_server_config(
            MailServerConfig(domain="example.test", mail_host="mail.example.test")
        )
        second = mail_repo.upsert_server_config(
            MailServerConfig(
                domain="example.test",
                mail_host="imap.example.test",
                enabled=False,
            )
        )

        assert second.id == first.id
        assert second.mail_host == "imap.example.test"
        assert not second.enabled
        assert mail_repo.list_server_configs() == []
        assert len(mail_repo.list_server_configs(enabled_only=False)) == 1

    def test_resolve_falls_back_to_mail_dot_domain(self, mail_repo: SqliteMailRepository) -> None:
        config = mail_repo.resolve_server_config("mailbox@unknown.test")

        assert config.domain == "unknown.test"
        assert config.mail_host == "mail.unknown.test"
        assert config.port == 993
        assert config.use_ssl

    def test_resolve_prefers_stored_config(self, mail_repo: SqliteMailRepository) -> None:
        mail_repo.upsert_server_config(
            MailServerConfig(domain="example.test", mail_host="imap.example.test")
        )

        config = mail_repo.resolve_server_config("mailbox@example.test")

        assert config.mail_host == "imap.example.test"

    def test_delete_server_config(self, mail_repo: SqliteMailRepository) -> None:
        stored = mail_repo.upsert_server_config(
            MailServerConfig(domain="example.test", mail_host="mail.example.test")
        )
        assert stored.id is not None

        assert mail_repo.delete_server_config(stored.id)
        assert not mail_repo.delete_server_config(stored.id)
        assert mail_repo.get_server_config_by_domain("example.test") is None

    def test_invalid_mailbox_domain_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            mailbox_domain("not-an-email")


@pytest.mark.integration
class TestMailCredentialPersistence:
    def test_password_is_encrypted_at_rest_and_decrypts(
        self,
        in_memory_db: sqlite3.Connection,
        mail_repo: SqliteMailRepository,
        secret_store: DevFallbackSecretStore,
        account_id: int,
    ) -> None:
        stored = mail_repo.save_credential(_credential(account_id))
        assert stored.encrypted_mail_password_blob is not None
        assert b"MailboxPass123" not in stored.encrypted_mail_password_blob

        row = in_memory_db.execute(
            "SELECT encrypted_mail_password_blob FROM account_mail_credentials "
            "WHERE account_id = ?;",
            (account_id,),
        ).fetchone()
        assert row is not None
        blob = bytes(row[0])
        assert blob != b"MailboxPass123"
        assert secret_store.decrypt(blob) == b"MailboxPass123"
        assert mail_repo.get_mailbox_password(account_id) == "MailboxPass123"

    def test_get_credential_does_not_expose_password(
        self, mail_repo: SqliteMailRepository, account_id: int
    ) -> None:
        mail_repo.save_credential(_credential(account_id))

        credential = mail_repo.get_credential(account_id)

        assert credential is not None
        assert credential.mailbox_address == "mailbox@example.test"
        assert credential.password is None
        assert credential.encrypted_mail_password_blob is not None

    def test_lookup_by_mailbox_is_case_insensitive(
        self, mail_repo: SqliteMailRepository, account_id: int
    ) -> None:
        mail_repo.save_credential(_credential(account_id))

        credential = mail_repo.get_credential_by_mailbox("MAILBOX@EXAMPLE.TEST")

        assert credential is not None
        assert credential.account_id == account_id

    def test_upsert_updates_password(
        self, mail_repo: SqliteMailRepository, account_id: int
    ) -> None:
        mail_repo.save_credential(_credential(account_id, "old-password"))
        mail_repo.save_credential(_credential(account_id, "new-password"))

        assert mail_repo.get_mailbox_password(account_id) == "new-password"
        assert len(mail_repo.list_credentials()) == 1

    def test_save_existing_ciphertext(
        self, mail_repo: SqliteMailRepository, account_id: int
    ) -> None:
        ciphertext = b"\x01\x02ciphertext\xff"
        stored = mail_repo.save_credential(
            MailAccountCredential(
                account_id=account_id,
                mailbox_address="mailbox@example.test",
                encrypted_mail_password_blob=ciphertext,
            )
        )

        assert stored.encrypted_mail_password_blob == ciphertext

    def test_get_mailbox_password_returns_none_when_missing(
        self, mail_repo: SqliteMailRepository, account_id: int
    ) -> None:
        assert mail_repo.get_mailbox_password(account_id) is None
        assert mail_repo.get_credential(account_id) is None

    def test_decryption_error_is_typed(
        self,
        in_memory_db: sqlite3.Connection,
        secret_store: DevFallbackSecretStore,
        account_id: int,
    ) -> None:
        repo = SqliteMailRepository(in_memory_db, secret_store)
        repo.save_credential(
            MailAccountCredential(
                account_id=account_id,
                mailbox_address="mailbox@example.test",
                encrypted_mail_password_blob=secret_store.encrypt(b"\xff\xfe"),
            )
        )

        with pytest.raises(DecryptionError):
            repo.get_mailbox_password(account_id)

    def test_delete_credential(self, mail_repo: SqliteMailRepository, account_id: int) -> None:
        mail_repo.save_credential(_credential(account_id))

        assert mail_repo.delete_credential(account_id)
        assert not mail_repo.delete_credential(account_id)
        assert mail_repo.get_credential(account_id) is None

    def test_unknown_account_raises_persistence_error(
        self, mail_repo: SqliteMailRepository
    ) -> None:
        with pytest.raises(PersistenceError):
            mail_repo.save_credential(_credential(999_999))

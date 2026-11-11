"""SQLite implementation of MailRepositoryProtocol."""

import sqlite3
from datetime import UTC, datetime

from xbox_manager.core.dto import MailAccountCredential, MailServerConfig
from xbox_manager.core.exceptions import (
    DecryptionError,
    PersistenceError,
    ValidationError,
)
from xbox_manager.core.protocols import SecretStoreProtocol
from xbox_manager.infrastructure.db.connection import transaction


def _format_datetime(value: datetime) -> str:
    normalized = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return normalized.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_datetime(value: str | None) -> datetime:
    if not value:
        return datetime.now(UTC)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return datetime.now(UTC)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _row_to_server_config(row: sqlite3.Row) -> MailServerConfig:
    return MailServerConfig(
        id=int(row["id"]),
        domain=str(row["domain"]),
        mail_host=str(row["mail_host"]),
        port=int(row["port"]),
        use_ssl=bool(row["use_ssl"]),
        enabled=bool(row["enabled"]),
        created_at=_parse_datetime(row["created_at"]),
        updated_at=_parse_datetime(row["updated_at"]),
    )


def _row_to_credential(row: sqlite3.Row) -> MailAccountCredential:
    raw_blob = row["encrypted_mail_password_blob"]
    blob = bytes(raw_blob) if raw_blob is not None else None
    return MailAccountCredential(
        account_id=int(row["account_id"]),
        mailbox_address=str(row["mailbox_address"]),
        encrypted_mail_password_blob=blob,
        updated_at=_parse_datetime(row["updated_at"]),
    )


def mailbox_domain(mailbox_address: str) -> str:
    mailbox = mailbox_address.strip().lower()
    local_part, separator, domain = mailbox.rpartition("@")
    if not separator or not local_part or not domain:
        raise ValidationError("Mailbox address must contain a local part and a domain.")
    return domain


class SqliteMailRepository:
    """Repository managing mail server configuration and encrypted mailbox credentials."""

    def __init__(self, connection: sqlite3.Connection, secret_store: SecretStoreProtocol) -> None:
        self._conn = connection
        self._secret_store = secret_store

    def upsert_server_config(self, config: MailServerConfig) -> MailServerConfig:
        now = _format_datetime(datetime.now(UTC))
        query = """
            INSERT INTO mail_server_configs (
                domain, mail_host, port, use_ssl, enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(domain) DO UPDATE SET
                mail_host = excluded.mail_host,
                port = excluded.port,
                use_ssl = excluded.use_ssl,
                enabled = excluded.enabled,
                updated_at = excluded.updated_at;
        """
        params = (
            config.domain,
            config.mail_host,
            config.port,
            int(config.use_ssl),
            int(config.enabled),
            _format_datetime(config.created_at),
            now,
        )
        with transaction(self._conn) as cursor:
            try:
                cursor.execute(query, params)
            except sqlite3.IntegrityError as exc:
                raise PersistenceError(
                    f"Failed to persist mail server config for domain '{config.domain}'.",
                    safe_details=str(exc),
                ) from exc
        stored = self.get_server_config_by_domain(config.domain)
        if stored is None:
            raise PersistenceError("Mail server config upsert did not return a stored row.")
        return stored

    def get_server_config_by_domain(self, domain: str) -> MailServerConfig | None:
        normalized = domain.strip().lower()
        cursor = self._conn.cursor()
        try:
            cursor.execute(
                "SELECT * FROM mail_server_configs WHERE domain = ? COLLATE NOCASE;",
                (normalized,),
            )
            row = cursor.fetchone()
            return None if row is None else _row_to_server_config(row)
        finally:
            cursor.close()

    def resolve_server_config(self, mailbox_address: str) -> MailServerConfig:
        domain = mailbox_domain(mailbox_address)
        stored = self.get_server_config_by_domain(domain)
        if stored is not None:
            return stored
        return MailServerConfig(domain=domain, mail_host=f"mail.{domain}")

    def list_server_configs(self, enabled_only: bool = True) -> list[MailServerConfig]:
        query = "SELECT * FROM mail_server_configs"
        if enabled_only:
            query += " WHERE enabled = 1"
        query += " ORDER BY domain COLLATE NOCASE ASC;"
        cursor = self._conn.cursor()
        try:
            cursor.execute(query)
            return [_row_to_server_config(row) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def delete_server_config(self, config_id: int) -> bool:
        with transaction(self._conn) as cursor:
            cursor.execute("DELETE FROM mail_server_configs WHERE id = ?;", (config_id,))
            return cursor.rowcount > 0

    def save_credential(self, credential: MailAccountCredential) -> MailAccountCredential:
        encrypted_blob = credential.encrypted_mail_password_blob
        if credential.password is not None:
            encrypted_blob = self._secret_store.encrypt(credential.password.encode("utf-8"))
        if encrypted_blob is None:
            raise ValidationError("Mail credential requires a password or an encrypted blob.")
        now = datetime.now(UTC)
        query = """
            INSERT INTO account_mail_credentials (
                account_id, mailbox_address, encrypted_mail_password_blob, updated_at
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(account_id) DO UPDATE SET
                mailbox_address = excluded.mailbox_address,
                encrypted_mail_password_blob = excluded.encrypted_mail_password_blob,
                updated_at = excluded.updated_at;
        """
        params = (
            credential.account_id,
            credential.mailbox_address,
            encrypted_blob,
            _format_datetime(now),
        )
        with transaction(self._conn) as cursor:
            try:
                cursor.execute(query, params)
            except sqlite3.IntegrityError as exc:
                raise PersistenceError(
                    f"Failed to persist mail credential for account {credential.account_id}.",
                    safe_details=str(exc),
                ) from exc
        return MailAccountCredential(
            account_id=credential.account_id,
            mailbox_address=credential.mailbox_address,
            encrypted_mail_password_blob=encrypted_blob,
            updated_at=now,
        )

    def get_credential(self, account_id: int) -> MailAccountCredential | None:
        cursor = self._conn.cursor()
        try:
            cursor.execute(
                "SELECT * FROM account_mail_credentials WHERE account_id = ?;",
                (account_id,),
            )
            row = cursor.fetchone()
            return None if row is None else _row_to_credential(row)
        finally:
            cursor.close()

    def get_credential_by_mailbox(self, mailbox_address: str) -> MailAccountCredential | None:
        normalized = mailbox_address.strip().lower()
        cursor = self._conn.cursor()
        try:
            cursor.execute(
                "SELECT * FROM account_mail_credentials "
                "WHERE mailbox_address = ? COLLATE NOCASE LIMIT 1;",
                (normalized,),
            )
            row = cursor.fetchone()
            return None if row is None else _row_to_credential(row)
        finally:
            cursor.close()

    def list_credentials(self) -> list[MailAccountCredential]:
        cursor = self._conn.cursor()
        try:
            cursor.execute("SELECT * FROM account_mail_credentials ORDER BY account_id ASC;")
            return [_row_to_credential(row) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def get_mailbox_password(self, account_id: int) -> str | None:
        credential = self.get_credential(account_id)
        if credential is None or credential.encrypted_mail_password_blob is None:
            return None
        try:
            plaintext = self._secret_store.decrypt(credential.encrypted_mail_password_blob)
            return plaintext.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise DecryptionError("Mailbox password could not be decoded.") from exc

    def delete_credential(self, account_id: int) -> bool:
        with transaction(self._conn) as cursor:
            cursor.execute(
                "DELETE FROM account_mail_credentials WHERE account_id = ?;",
                (account_id,),
            )
            return cursor.rowcount > 0

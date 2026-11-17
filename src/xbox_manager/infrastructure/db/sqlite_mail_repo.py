"""SQLite implementation of MailRepositoryProtocol."""

import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime

from xbox_manager.core.dto import (
    MailAccountCredential,
    MailServerConfig,
    MailServerConfigListItemDTO,
    UnconfiguredMailDomainDTO,
)
from xbox_manager.core.exceptions import (
    DecryptionError,
    MailConfigConflictError,
    MailConfigNotFoundError,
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


def _row_to_server_config_item(row: sqlite3.Row) -> MailServerConfigListItemDTO:
    return MailServerConfigListItemDTO(
        id=int(row["id"]),
        domain=str(row["domain"]),
        mail_host=str(row["mail_host"]),
        port=int(row["port"]),
        use_ssl=bool(row["use_ssl"]),
        enabled=bool(row["enabled"]),
        credential_count=int(row["credential_count"]),
        updated_at=_parse_datetime(row["updated_at"]),
    )


def _row_to_unconfigured_domain(row: sqlite3.Row) -> UnconfiguredMailDomainDTO:
    sample = row["sample_mailbox"]
    return UnconfiguredMailDomainDTO(
        domain=str(row["domain"]),
        credential_count=int(row["credential_count"]),
        sample_mailbox=str(sample) if sample is not None else None,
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

    def get_server_config(self, config_id: int) -> MailServerConfig | None:
        cursor = self._conn.cursor()
        try:
            cursor.execute("SELECT * FROM mail_server_configs WHERE id = ?;", (config_id,))
            row = cursor.fetchone()
            return None if row is None else _row_to_server_config(row)
        finally:
            cursor.close()

    def create_server_config(self, config: MailServerConfig) -> MailServerConfig:
        now = datetime.now(UTC)
        query = """
            INSERT INTO mail_server_configs (
                domain, mail_host, port, use_ssl, enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?);
        """
        params = (
            config.domain,
            config.mail_host,
            config.port,
            int(config.use_ssl),
            int(config.enabled),
            _format_datetime(now),
            _format_datetime(now),
        )
        with transaction(self._conn) as cursor:
            try:
                cursor.execute(query, params)
            except sqlite3.IntegrityError as exc:
                raise MailConfigConflictError(
                    f"Miền {config.domain} đã có cấu hình máy chủ mail.",
                    safe_details=str(exc),
                ) from exc
        stored = self.get_server_config_by_domain(config.domain)
        if stored is None:
            raise PersistenceError("Cấu hình máy chủ mail không được lưu vào cơ sở dữ liệu.")
        return stored

    def update_server_config(self, config: MailServerConfig) -> MailServerConfig:
        if config.id is None:
            raise ValidationError("Cập nhật cấu hình yêu cầu ID hợp lệ.")
        now = datetime.now(UTC)
        query = """
            UPDATE mail_server_configs
            SET domain = ?, mail_host = ?, port = ?, use_ssl = ?, enabled = ?, updated_at = ?
            WHERE id = ?;
        """
        params = (
            config.domain,
            config.mail_host,
            config.port,
            int(config.use_ssl),
            int(config.enabled),
            _format_datetime(now),
            config.id,
        )
        with transaction(self._conn) as cursor:
            try:
                cursor.execute(query, params)
            except sqlite3.IntegrityError as exc:
                raise MailConfigConflictError(
                    f"Miền {config.domain} đã có cấu hình máy chủ mail.",
                    safe_details=str(exc),
                ) from exc
            if cursor.rowcount == 0:
                raise MailConfigNotFoundError(
                    f"Không tìm thấy cấu hình máy chủ mail có ID {config.id}."
                )
        stored = self.get_server_config(config.id)
        if stored is None:
            raise MailConfigNotFoundError(
                f"Không tìm thấy cấu hình máy chủ mail có ID {config.id}."
            )
        return stored

    def set_server_config_enabled(self, config_id: int, enabled: bool) -> MailServerConfig | None:
        query = """
            UPDATE mail_server_configs
            SET enabled = ?, updated_at = ?
            WHERE id = ?;
        """
        with transaction(self._conn) as cursor:
            cursor.execute(
                query,
                (int(enabled), _format_datetime(datetime.now(UTC)), config_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_server_config(config_id)

    def list_server_config_items(
        self, query: str | None = None
    ) -> list[MailServerConfigListItemDTO]:
        base_query = """
            SELECT s.id, s.domain, s.mail_host, s.port, s.use_ssl, s.enabled, s.updated_at,
                   COUNT(c.account_id) AS credential_count
            FROM mail_server_configs s
            LEFT JOIN account_mail_credentials c
              ON lower(substr(c.mailbox_address, instr(c.mailbox_address, '@') + 1))
                 = lower(s.domain)
        """
        parameters: tuple[str, ...] = ()
        if query is not None and query.strip():
            pattern = f"%{query.strip()}%"
            base_query += """
                WHERE s.domain LIKE ? COLLATE NOCASE OR s.mail_host LIKE ? COLLATE NOCASE
            """
            parameters = (pattern, pattern)
        base_query += """
            GROUP BY s.id
            ORDER BY s.domain COLLATE NOCASE ASC;
        """
        cursor = self._conn.cursor()
        try:
            cursor.execute(base_query, parameters)
            return [_row_to_server_config_item(row) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def list_unconfigured_domains(self) -> list[UnconfiguredMailDomainDTO]:
        query = """
            SELECT lower(substr(c.mailbox_address, instr(c.mailbox_address, '@') + 1)) AS domain,
                   COUNT(*) AS credential_count,
                   MIN(c.mailbox_address) AS sample_mailbox
            FROM account_mail_credentials c
            LEFT JOIN mail_server_configs s
              ON lower(s.domain)
                 = lower(substr(c.mailbox_address, instr(c.mailbox_address, '@') + 1))
            WHERE instr(c.mailbox_address, '@') > 0
              AND instr(c.mailbox_address, '@') < length(c.mailbox_address)
              AND s.id IS NULL
            GROUP BY domain
            ORDER BY credential_count DESC, domain ASC;
        """
        cursor = self._conn.cursor()
        try:
            cursor.execute(query)
            return [_row_to_unconfigured_domain(row) for row in cursor.fetchall()]
        finally:
            cursor.close()

    def count_credentials_by_domain(self, domain: str) -> int:
        normalized = domain.strip().lower()
        query = """
            SELECT COUNT(*) AS total
            FROM account_mail_credentials
            WHERE lower(substr(mailbox_address, instr(mailbox_address, '@') + 1)) = ?;
        """
        cursor = self._conn.cursor()
        try:
            cursor.execute(query, (normalized,))
            row = cursor.fetchone()
            return 0 if row is None else int(row["total"])
        finally:
            cursor.close()

    def upsert_server_configs(self, configs: Sequence[MailServerConfig]) -> list[MailServerConfig]:
        if not configs:
            return []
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
        parameters = [
            (
                config.domain,
                config.mail_host,
                config.port,
                int(config.use_ssl),
                int(config.enabled),
                _format_datetime(config.created_at),
                now,
            )
            for config in configs
        ]
        with transaction(self._conn) as cursor:
            try:
                cursor.executemany(query, parameters)
            except sqlite3.IntegrityError as exc:
                raise PersistenceError(
                    "Không thể lưu danh sách cấu hình máy chủ mail.",
                    safe_details=str(exc),
                ) from exc
        stored = [self.get_server_config_by_domain(config.domain) for config in configs]
        return [config for config in stored if config is not None]

    def insert_server_configs_ignore_existing(
        self, configs: Sequence[MailServerConfig]
    ) -> list[MailServerConfig]:
        if not configs:
            return []
        existing_domains = {
            config.domain for config in self.list_server_configs(enabled_only=False)
        }
        now = _format_datetime(datetime.now(UTC))
        query = """
            INSERT INTO mail_server_configs (
                domain, mail_host, port, use_ssl, enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(domain) DO NOTHING;
        """
        parameters = [
            (
                config.domain,
                config.mail_host,
                config.port,
                int(config.use_ssl),
                int(config.enabled),
                _format_datetime(config.created_at),
                now,
            )
            for config in configs
            if config.domain not in existing_domains
        ]
        if not parameters:
            return []
        with transaction(self._conn) as cursor:
            try:
                cursor.executemany(query, parameters)
            except sqlite3.IntegrityError as exc:
                raise PersistenceError(
                    "Không thể thêm danh sách cấu hình máy chủ mail.",
                    safe_details=str(exc),
                ) from exc
        created: list[MailServerConfig] = []
        for config in configs:
            if config.domain in existing_domains:
                continue
            stored = self.get_server_config_by_domain(config.domain)
            if stored is not None:
                created.append(stored)
        return created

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
                "WHERE mailbox_address = ? COLLATE NOCASE "
                "ORDER BY updated_at DESC LIMIT 1;",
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

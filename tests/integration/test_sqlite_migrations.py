"""Integration tests for Schema Migrations, Version Tracking, and the v1 to v2 upgrade."""

import sqlite3
from pathlib import Path

import pytest

from xbox_manager.core.dto import MailAccountCredential
from xbox_manager.core.entities import Account, SyncAccountError, SyncBatch
from xbox_manager.core.exceptions import DatabaseCorruptedError
from xbox_manager.core.value_objects import BatchStatus, TriggerType
from xbox_manager.infrastructure.db.connection import configure_connection, create_connection
from xbox_manager.infrastructure.db.migrations import (
    TARGET_SCHEMA_VERSION,
    get_schema_version,
    initialize_database,
    load_schema_ddl,
    set_schema_version,
)
from xbox_manager.infrastructure.db.sqlite_account_repo import SqliteAccountRepository
from xbox_manager.infrastructure.db.sqlite_mail_repo import SqliteMailRepository
from xbox_manager.infrastructure.security.dpapi_store import DevFallbackSecretStore

PASSWORD_COLUMN = "encrypted_password_blob"


def _account_columns(conn: sqlite3.Connection) -> set[str]:
    cursor = conn.cursor()
    try:
        cursor.execute("PRAGMA table_info(accounts);")
        return {str(row[1]) for row in cursor.fetchall()}
    finally:
        cursor.close()


def _create_v1_database(path: Path) -> sqlite3.Connection:
    connection = create_connection(path)
    v2_ddl = load_schema_ddl()
    password_column_line = f"    {PASSWORD_COLUMN} BLOB NULL,\n"
    assert password_column_line in v2_ddl
    connection.executescript(v2_ddl.replace(password_column_line, ""))
    set_schema_version(connection, 1)
    return connection


def _insert_v1_account(
    conn: sqlite3.Connection,
    identifier: str,
    display_name: str,
    token_blob: bytes | None,
) -> None:
    conn.execute(
        "INSERT INTO accounts (identifier, display_name, encrypted_secret_blob) VALUES (?, ?, ?);",
        (identifier, display_name, token_blob),
    )


@pytest.mark.integration
class TestSqliteMigrations:
    """Verify schema initialization, version checks, and migration rollback resilience."""

    def test_initial_migration_sets_target_version(self) -> None:
        conn = sqlite3.connect(":memory:")
        configure_connection(conn)

        assert get_schema_version(conn) == 0

        initialize_database(conn)
        assert get_schema_version(conn) == TARGET_SCHEMA_VERSION

        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = {row[0] for row in cursor.fetchall()}
        assert "accounts" in tables
        assert "sync_batches" in tables
        assert "sync_account_errors" in tables
        assert "mail_server_configs" in tables
        assert "account_mail_credentials" in tables
        cursor.close()
        conn.close()

    def test_target_schema_version_is_eight(self) -> None:
        assert TARGET_SCHEMA_VERSION == 8

    def test_fresh_schema_contains_reconciliation_columns(self) -> None:
        conn = sqlite3.connect(":memory:")
        configure_connection(conn)
        initialize_database(conn)

        columns = {
            row[1]: row
            for row in conn.execute("PRAGMA table_info(accounts);").fetchall()
        }
        assert columns["initial_balance"][2].upper() == "REAL"
        assert columns["initial_balance"][3] == 0
        assert columns["initial_balance"][4] is None
        assert columns["reconciliation_status"][2].upper() == "TEXT"
        assert columns["reconciliation_status"][3] == 1
        assert columns["reconciliation_status"][4] == "'PENDING'"

        conn.execute(
            "INSERT INTO accounts (identifier) VALUES (?);",
            ("reconciliation-default@example.com",),
        )
        row = conn.execute(
            "SELECT initial_balance, reconciliation_status FROM accounts "
            "WHERE identifier = ?;",
            ("reconciliation-default@example.com",),
        ).fetchone()
        assert row is not None
        assert row["initial_balance"] is None
        assert row["reconciliation_status"] == "PENDING"
        conn.close()

    def test_fresh_schema_contains_nullable_password_column(self) -> None:
        conn = sqlite3.connect(":memory:")
        configure_connection(conn)
        initialize_database(conn)

        assert PASSWORD_COLUMN in _account_columns(conn)
        assert {"last_error_code", "last_error_message"} <= _account_columns(conn)

        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(accounts);")
        columns = {row[1]: row for row in cursor.fetchall()}
        cursor.close()
        conn.close()

        column = columns[PASSWORD_COLUMN]
        assert column[2].upper() == "BLOB"
        assert column[3] == 0
        assert column[4] is None

    def test_migration_idempotent(self) -> None:
        conn = sqlite3.connect(":memory:")
        configure_connection(conn)

        initialize_database(conn)
        assert get_schema_version(conn) == TARGET_SCHEMA_VERSION

        initialize_database(conn)
        assert get_schema_version(conn) == TARGET_SCHEMA_VERSION
        assert PASSWORD_COLUMN in _account_columns(conn)
        conn.close()

    def test_initialize_database_repairs_partial_schema_even_when_version_is_current(self) -> None:
        conn = sqlite3.connect(":memory:")
        configure_connection(conn)

        conn.execute(
            """
            CREATE TABLE accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                identifier TEXT NOT NULL COLLATE NOCASE,
                display_name TEXT NULL,
                note TEXT NULL,
                tags TEXT NULL,
                auth_state TEXT NOT NULL DEFAULT 'NOT_AUTHENTICATED',
                encrypted_secret_blob BLOB NULL,
                balance_amount REAL NULL,
                initial_balance REAL NULL,
                reconciliation_status TEXT NOT NULL DEFAULT 'PENDING',
                imported_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                received_at TEXT NULL,
                balance_currency TEXT NULL,
                balance_updated_at TEXT NULL,
                balance_source TEXT NULL,
                last_sync_status TEXT NOT NULL DEFAULT 'IDLE',
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
            );
            """
        )
        set_schema_version(conn, TARGET_SCHEMA_VERSION)

        initialize_database(conn)

        columns = _account_columns(conn)
        assert "encrypted_password_blob" in columns
        assert "country" in columns
        assert "reconciliation_resolution_reason" in columns
        assert "last_error_code" in columns
        conn.close()

    def test_higher_version_raises_database_corrupted(self) -> None:
        conn = sqlite3.connect(":memory:")
        configure_connection(conn)

        set_schema_version(conn, 999)
        with pytest.raises(DatabaseCorruptedError) as exc_info:
            initialize_database(conn)

        assert "higher than supported target" in str(exc_info.value)
        conn.close()

    def test_version_three_upgrade_preserves_sync_error_foreign_keys(self) -> None:
        conn = sqlite3.connect(":memory:")
        configure_connection(conn)
        initialize_database(conn)
        repository = SqliteAccountRepository(conn)
        account = repository.create(Account(identifier="migration@example.com"))
        batch = repository.create_sync_batch(
            SyncBatch(trigger_type=TriggerType.MANUAL_SINGLE, total_accounts=1)
        )
        repository.record_sync_error(
            SyncAccountError(
                batch_id=batch.id,
                account_id=account.id,
                error_code="AuthenticationError",
                error_message="AuthenticationError",
            )
        )
        set_schema_version(conn, 3)

        initialize_database(conn)
        batch.status = BatchStatus.PARTIAL_SUCCESS
        repository.update_sync_batch(batch)

        assert get_schema_version(conn) == TARGET_SCHEMA_VERSION
        assert repository.get_sync_batch(batch.id).status == BatchStatus.PARTIAL_SUCCESS
        assert len(repository.get_recent_errors(batch.id)) == 1
        assert conn.execute("PRAGMA foreign_key_check;").fetchall() == []
        conn.close()


@pytest.mark.integration
class TestVersionOneToVersionTwoMigration:
    """Verify the v1 to v2 upgrade adds the password column without losing data."""

    def test_migration_upgrades_version_and_preserves_existing_rows(self, tmp_path: Path) -> None:
        db_path = tmp_path / "legacy_v1.db"
        conn = _create_v1_database(db_path)
        assert get_schema_version(conn) == 1
        assert PASSWORD_COLUMN not in _account_columns(conn)

        _insert_v1_account(conn, "legacy.one@outlook.com", "Legacy One", b"legacy-token-one")
        _insert_v1_account(conn, "legacy.two@outlook.com", "Legacy Two", None)

        initialize_database(conn)

        assert get_schema_version(conn) == TARGET_SCHEMA_VERSION
        assert PASSWORD_COLUMN in _account_columns(conn)

        cursor = conn.cursor()
        cursor.execute(
            "SELECT identifier, display_name, encrypted_secret_blob, "
            f"{PASSWORD_COLUMN} FROM accounts ORDER BY id ASC;"
        )
        rows = cursor.fetchall()
        cursor.close()

        assert len(rows) == 2
        assert rows[0]["identifier"] == "legacy.one@outlook.com"
        assert rows[0]["display_name"] == "Legacy One"
        assert bytes(rows[0]["encrypted_secret_blob"]) == b"legacy-token-one"
        assert rows[0][PASSWORD_COLUMN] is None
        assert rows[1]["identifier"] == "legacy.two@outlook.com"
        assert rows[1]["encrypted_secret_blob"] is None
        assert rows[1][PASSWORD_COLUMN] is None
        conn.close()

    def test_migrated_database_persists_upgrade_on_reopen(self, tmp_path: Path) -> None:
        db_path = tmp_path / "reopen_v1.db"
        conn = _create_v1_database(db_path)
        _insert_v1_account(conn, "reopen@outlook.com", "Reopen", None)
        initialize_database(conn)
        conn.close()

        reopened = create_connection(db_path)
        try:
            assert get_schema_version(reopened) == TARGET_SCHEMA_VERSION
            assert PASSWORD_COLUMN in _account_columns(reopened)
            row = reopened.execute(
                "SELECT identifier FROM accounts WHERE identifier = ?;",
                ("reopen@outlook.com",),
            ).fetchone()
            assert row is not None
            assert row["identifier"] == "reopen@outlook.com"
        finally:
            reopened.close()

    def test_migrated_database_accepts_password_ciphertext(self, tmp_path: Path) -> None:
        db_path = tmp_path / "write_after_migration.db"
        conn = _create_v1_database(db_path)
        _insert_v1_account(conn, "write.after@outlook.com", "Write After", None)
        initialize_database(conn)

        ciphertext = b"\x00\x01migrated-password-ciphertext\xff"
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE accounts SET {PASSWORD_COLUMN} = ? WHERE identifier = ?;",
            (ciphertext, "write.after@outlook.com"),
        )
        cursor.close()

        cursor = conn.cursor()
        cursor.execute(
            f"SELECT {PASSWORD_COLUMN} FROM accounts WHERE identifier = ?;",
            ("write.after@outlook.com",),
        )
        row = cursor.fetchone()
        cursor.close()
        conn.close()

        assert row is not None
        assert bytes(row[PASSWORD_COLUMN]) == ciphertext

    def test_migration_is_safe_when_password_column_already_exists(self, tmp_path: Path) -> None:
        db_path = tmp_path / "partial_v1.db"
        conn = _create_v1_database(db_path)
        conn.execute(f"ALTER TABLE accounts ADD COLUMN {PASSWORD_COLUMN} BLOB NULL;")
        conn.execute(
            "INSERT INTO accounts (identifier, display_name, encrypted_password_blob) "
            "VALUES (?, ?, ?);",
            ("partial.migration@outlook.com", "Partial", b"existing-ciphertext"),
        )
        set_schema_version(conn, 1)

        initialize_database(conn)

        assert get_schema_version(conn) == TARGET_SCHEMA_VERSION
        assert PASSWORD_COLUMN in _account_columns(conn)
        row = conn.execute(
            f"SELECT display_name, {PASSWORD_COLUMN} FROM accounts WHERE identifier = ?;",
            ("partial.migration@outlook.com",),
        ).fetchone()
        assert row is not None
        assert row["display_name"] == "Partial"
        assert bytes(row[PASSWORD_COLUMN]) == b"existing-ciphertext"
        conn.close()

    def test_migration_of_empty_v1_database(self, tmp_path: Path) -> None:
        db_path = tmp_path / "empty_v1.db"
        conn = _create_v1_database(db_path)

        initialize_database(conn)

        assert get_schema_version(conn) == TARGET_SCHEMA_VERSION
        assert PASSWORD_COLUMN in _account_columns(conn)
        count = conn.execute("SELECT COUNT(*) FROM accounts;").fetchone()[0]
        assert count == 0
        conn.close()


def _create_v5_database(path: Path) -> sqlite3.Connection:
    connection = create_connection(path)
    initialize_database(connection)
    connection.executescript(
        "DROP TABLE IF EXISTS account_mail_credentials;DROP TABLE IF EXISTS mail_server_configs;"
    )
    set_schema_version(connection, 5)
    return connection


def _table_names(conn: sqlite3.Connection) -> set[str]:
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        return {str(row[0]) for row in cursor.fetchall()}
    finally:
        cursor.close()


def _index_names(conn: sqlite3.Connection) -> set[str]:
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT name FROM sqlite_master WHERE type='index';")
        return {str(row[0]) for row in cursor.fetchall()}
    finally:
        cursor.close()


@pytest.mark.integration
class TestVersionFiveToVersionSixMigration:
    """Verify the v5 to v6 mail schema upgrade without losing existing data."""

    def test_upgrade_adds_mail_tables_and_preserves_accounts(self, tmp_path: Path) -> None:
        db_path = tmp_path / "legacy_v5.db"
        connection = _create_v5_database(db_path)
        assert get_schema_version(connection) == 5
        assert "mail_server_configs" not in _table_names(connection)
        repository = SqliteAccountRepository(connection)
        account = repository.create(
            Account(identifier="legacy.v5@outlook.com", display_name="Legacy")
        )

        initialize_database(connection)

        assert get_schema_version(connection) == TARGET_SCHEMA_VERSION
        assert {"mail_server_configs", "account_mail_credentials"} <= _table_names(connection)
        preserved = repository.get_by_id(account.id)
        assert preserved is not None
        assert preserved.identifier == "legacy.v5@outlook.com"
        assert preserved.display_name == "Legacy"
        assert connection.execute("PRAGMA foreign_key_check;").fetchall() == []
        connection.close()

    def test_upgrade_creates_expected_indexes(self, tmp_path: Path) -> None:
        db_path = tmp_path / "indexes_v5.db"
        connection = _create_v5_database(db_path)

        initialize_database(connection)

        indexes = _index_names(connection)
        assert "idx_mail_server_configs_domain" in indexes
        assert "idx_account_mail_credentials_mailbox" in indexes
        connection.close()

    def test_mail_credential_cascades_on_account_delete(
        self, in_memory_db: sqlite3.Connection
    ) -> None:
        account_repository = SqliteAccountRepository(in_memory_db)
        mail_repository = SqliteMailRepository(in_memory_db, DevFallbackSecretStore())
        account = account_repository.create(Account(identifier="cascade@outlook.com"))
        assert account.id is not None
        mail_repository.save_credential(
            MailAccountCredential(
                account_id=account.id,
                mailbox_address="cascade@example.test",
                password="MailboxPass123",
            )
        )

        account_repository.delete(account.id)

        count = in_memory_db.execute(
            "SELECT COUNT(*) FROM account_mail_credentials WHERE account_id = ?;",
            (account.id,),
        ).fetchone()[0]
        assert count == 0

    def test_repeated_upgrade_is_idempotent(self, tmp_path: Path) -> None:
        db_path = tmp_path / "idempotent_v5.db"
        connection = _create_v5_database(db_path)

        initialize_database(connection)
        initialize_database(connection)

        assert get_schema_version(connection) == TARGET_SCHEMA_VERSION
        assert "mail_server_configs" in _table_names(connection)
        connection.close()

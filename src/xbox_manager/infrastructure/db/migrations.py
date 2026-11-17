"""Database Schema Versioning and Migration Engine.

Tracks database versions via PRAGMA user_version and applies sequential DDL upgrades
within explicit immediate transactions.
"""

import contextlib
import sqlite3
from pathlib import Path

from xbox_manager.core.exceptions import DatabaseCorruptedError, PersistenceError

TARGET_SCHEMA_VERSION = 9

MAIL_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS mail_server_configs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        domain TEXT NOT NULL COLLATE NOCASE UNIQUE,
        mail_host TEXT NOT NULL,
        port INTEGER NOT NULL DEFAULT 993 CHECK (port BETWEEN 1 AND 65535),
        use_ssl INTEGER NOT NULL DEFAULT 1 CHECK (use_ssl = 1),
        enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS account_mail_credentials (
        account_id INTEGER PRIMARY KEY,
        mailbox_address TEXT NOT NULL COLLATE NOCASE,
        encrypted_mail_password_blob BLOB NOT NULL,
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        CONSTRAINT fk_mail_credentials_account_id FOREIGN KEY (account_id)
            REFERENCES accounts(id) ON DELETE CASCADE
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_mail_server_configs_domain
    ON mail_server_configs(domain);
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_account_mail_credentials_mailbox
    ON account_mail_credentials(mailbox_address);
    """,
)


def get_schema_version(conn: sqlite3.Connection) -> int:
    """Retrieve current schema version from SQLite PRAGMA user_version."""
    cursor = conn.cursor()
    try:
        cursor.execute("PRAGMA user_version;")
        row = cursor.fetchone()
        if row is not None:
            return int(row[0])
        return 0
    finally:
        cursor.close()


def set_schema_version(conn: sqlite3.Connection, version: int) -> None:
    """Update SQLite PRAGMA user_version."""
    cursor = conn.cursor()
    try:
        cursor.execute(f"PRAGMA user_version = {version};")
    finally:
        cursor.close()


def load_schema_ddl() -> str:
    """Load initialization DDL SQL script from packaged schema.sql file."""
    schema_path = Path(__file__).parent / "schema.sql"
    if not schema_path.exists():
        raise PersistenceError(f"Missing schema.sql file at {schema_path}")
    return schema_path.read_text(encoding="utf-8")


def get_account_columns(conn: sqlite3.Connection) -> set[str]:
    """Return the set of column names currently defined on the accounts table."""
    cursor = conn.cursor()
    try:
        cursor.execute("PRAGMA table_info(accounts);")
        return {str(row[1]) for row in cursor.fetchall()}
    finally:
        cursor.close()


def ensure_accounts_schema_compatibility(conn: sqlite3.Connection) -> None:
    """Repair partially upgraded databases without requiring a full version reset.

    This guards against stale databases where PRAGMA user_version already matches the
    target but one or more columns were never added during an earlier migration.
    """
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='accounts';")
        if cursor.fetchone() is None:
            return

        columns = get_account_columns(conn)
        if "encrypted_password_blob" not in columns:
            cursor.execute("ALTER TABLE accounts ADD COLUMN encrypted_password_blob BLOB NULL;")
        if "country" not in columns:
            cursor.execute(
                "ALTER TABLE accounts ADD COLUMN country TEXT NULL "
                "CHECK (country IS NULL OR length(country) <= 10);"
            )
        if "initial_balance" not in columns:
            cursor.execute("ALTER TABLE accounts ADD COLUMN initial_balance REAL NULL;")
        if "reconciliation_status" not in columns:
            cursor.execute(
                "ALTER TABLE accounts ADD COLUMN reconciliation_status TEXT NOT NULL DEFAULT 'PENDING' "
                "CHECK (reconciliation_status IN ('PENDING', 'VERIFIED_MATCH', 'DISPUTED_DIFF', 'INTERNAL_LEAK', 'RESOLVED'));"
            )
        if "reconciliation_resolution_reason" not in columns:
            cursor.execute(
                "ALTER TABLE accounts ADD COLUMN reconciliation_resolution_reason TEXT NULL "
                "CHECK (reconciliation_resolution_reason IS NULL OR "
                "reconciliation_resolution_reason IN ('SELLER_FRAUD', 'INTERNAL_LEAK', 'OTHER'));"
            )
        if "reconciliation_resolved_by" not in columns:
            cursor.execute("ALTER TABLE accounts ADD COLUMN reconciliation_resolved_by TEXT NULL;")
        if "reconciliation_resolved_at" not in columns:
            cursor.execute("ALTER TABLE accounts ADD COLUMN reconciliation_resolved_at TEXT NULL;")
        if "reconciliation_note" not in columns:
            cursor.execute("ALTER TABLE accounts ADD COLUMN reconciliation_note TEXT NULL;")
        if "imported_at" not in columns:
            cursor.execute("ALTER TABLE accounts ADD COLUMN imported_at TEXT NULL;")
            cursor.execute(
                "UPDATE accounts SET imported_at = created_at WHERE imported_at IS NULL;"
            )
        if "received_at" not in columns:
            cursor.execute("ALTER TABLE accounts ADD COLUMN received_at TEXT NULL;")
        if "last_error_code" not in columns:
            cursor.execute("ALTER TABLE accounts ADD COLUMN last_error_code TEXT NULL;")
        if "last_error_message" not in columns:
            cursor.execute("ALTER TABLE accounts ADD COLUMN last_error_message TEXT NULL;")
        if "updated_at" not in columns:
            cursor.execute(
                "ALTER TABLE accounts ADD COLUMN updated_at TEXT NOT NULL DEFAULT "
                "(strftime('%Y-%m-%dT%H:%M:%SZ', 'now'));"
            )
        conn.commit()
    except sqlite3.Error as exc:
        with contextlib.suppress(sqlite3.Error):
            conn.rollback()
        raise DatabaseCorruptedError(
            "Failed to repair missing account schema columns.",
            safe_details=str(exc),
        ) from exc
    finally:
        cursor.close()


def initialize_database(conn: sqlite3.Connection) -> None:
    """Initialize or upgrade database schema to TARGET_SCHEMA_VERSION."""
    ensure_accounts_schema_compatibility(conn)
    current_version = get_schema_version(conn)

    if current_version == TARGET_SCHEMA_VERSION:
        return

    if current_version > TARGET_SCHEMA_VERSION:
        raise DatabaseCorruptedError(
            f"Database schema version {current_version} is higher "
            f"than supported target {TARGET_SCHEMA_VERSION}"
        )

    if current_version == 0:
        ddl_script = load_schema_ddl()
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
            cursor.executescript(ddl_script)
            cursor.execute(f"PRAGMA user_version = {TARGET_SCHEMA_VERSION};")
            conn.commit()
        except sqlite3.Error as exc:
            with contextlib.suppress(sqlite3.Error):
                conn.rollback()
            raise DatabaseCorruptedError(
                "Failed to initialize database schema from schema.sql",
                safe_details=str(exc),
            ) from exc
        finally:
            cursor.close()
        current_version = TARGET_SCHEMA_VERSION

    if current_version == 1:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
            if "encrypted_password_blob" not in get_account_columns(conn):
                cursor.execute("ALTER TABLE accounts ADD COLUMN encrypted_password_blob BLOB NULL;")
            cursor.execute("PRAGMA user_version = 2;")
            conn.commit()
        except sqlite3.Error as exc:
            with contextlib.suppress(sqlite3.Error):
                conn.rollback()
            raise DatabaseCorruptedError(
                "Failed to upgrade database schema from version 1 to version 2",
                safe_details=str(exc),
            ) from exc
        finally:
            cursor.close()

    if get_schema_version(conn) == 2:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
            if "country" not in get_account_columns(conn):
                cursor.execute(
                    "ALTER TABLE accounts ADD COLUMN country TEXT NULL "
                    "CHECK (country IS NULL OR length(country) <= 10);"
                )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_accounts_country ON accounts(country) "
                "WHERE country IS NOT NULL;"
            )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_accounts_balance_amount "
                "ON accounts(balance_amount);"
            )
            cursor.execute("PRAGMA user_version = 3;")
            conn.commit()
        except sqlite3.Error as exc:
            with contextlib.suppress(sqlite3.Error):
                conn.rollback()
            raise DatabaseCorruptedError(
                "Failed to upgrade database schema from version 2 to version 3",
                safe_details=str(exc),
            ) from exc
        finally:
            cursor.close()

    if get_schema_version(conn) == 3:
        cursor = conn.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = OFF;")
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
            cursor.execute(
                """
                CREATE TABLE sync_batches_v4 (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    trigger_type TEXT NOT NULL,
                    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                    finished_at TEXT NULL,
                    total_accounts INTEGER NOT NULL DEFAULT 0,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    failed_count INTEGER NOT NULL DEFAULT 0,
                    cancelled_count INTEGER NOT NULL DEFAULT 0,
                    duration_ms INTEGER NULL,
                    status TEXT NOT NULL DEFAULT 'RUNNING',
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                    CONSTRAINT chk_batches_trigger_type CHECK (
                        trigger_type IN (
                            'MANUAL_ALL', 'MANUAL_SELECTED', 'MANUAL_SINGLE', 'RETRY_FAILED'
                        )
                    ),
                    CONSTRAINT chk_batches_status CHECK (
                        status IN ('RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED', 'PARTIAL_SUCCESS')
                    ),
                    CONSTRAINT chk_batches_counts CHECK (
                        total_accounts >= 0 AND success_count >= 0 AND failed_count >= 0
                        AND cancelled_count >= 0
                    )
                );
                """
            )
            cursor.execute(
                """
                INSERT INTO sync_batches_v4 (
                    id, trigger_type, started_at, finished_at, total_accounts,
                    success_count, failed_count, cancelled_count, duration_ms, status, created_at
                )
                SELECT id, trigger_type, started_at, finished_at, total_accounts,
                       success_count, failed_count, cancelled_count, duration_ms, status, created_at
                FROM sync_batches;
                """
            )
            cursor.execute("DROP TABLE sync_batches;")
            cursor.execute("ALTER TABLE sync_batches_v4 RENAME TO sync_batches;")
            cursor.execute("PRAGMA user_version = 4;")
            conn.commit()
        except sqlite3.Error as exc:
            with contextlib.suppress(sqlite3.Error):
                conn.rollback()
            raise DatabaseCorruptedError(
                "Failed to upgrade database schema from version 3 to version 4",
                safe_details=str(exc),
            ) from exc
        finally:
            cursor.execute("PRAGMA foreign_keys = ON;")
            cursor.close()

    if get_schema_version(conn) == 4:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS order_history (
                    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id              INTEGER NOT NULL,
                    order_id                TEXT NOT NULL,
                    ordered_date            TEXT NOT NULL,
                    description             TEXT NOT NULL,
                    amount                  REAL NOT NULL,
                    currency                TEXT NOT NULL,
                    order_state             TEXT NOT NULL,
                    transaction_status      INTEGER NOT NULL DEFAULT 0,
                    piid                    TEXT NULL,
                    user_id                 TEXT NULL,
                    email                   TEXT NULL,
                    country                 TEXT NULL,
                    line_items_json         TEXT NULL,
                    synced_at               TEXT NOT NULL DEFAULT (
                        strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
                    ),
                    CONSTRAINT uq_order_history_account_order UNIQUE (account_id, order_id),
                    CONSTRAINT fk_order_history_account_id FOREIGN KEY (account_id)
                        REFERENCES accounts(id) ON DELETE CASCADE
                );
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_order_history_account_id
                ON order_history(account_id);
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_order_history_ordered_date
                ON order_history(ordered_date DESC);
                """
            )
            cursor.execute("PRAGMA user_version = 5;")
            conn.commit()
        except sqlite3.Error as exc:
            with contextlib.suppress(sqlite3.Error):
                conn.rollback()
            raise DatabaseCorruptedError(
                "Failed to upgrade database schema from version 4 to version 5",
                safe_details=str(exc),
            ) from exc
        finally:
            cursor.close()

    if get_schema_version(conn) == 5:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
            for statement in MAIL_SCHEMA_STATEMENTS:
                cursor.execute(statement)
            cursor.execute("PRAGMA user_version = 6;")
            conn.commit()
        except sqlite3.Error as exc:
            with contextlib.suppress(sqlite3.Error):
                conn.rollback()
            raise DatabaseCorruptedError(
                "Failed to upgrade database schema from version 5 to version 6",
                safe_details=str(exc),
            ) from exc
        finally:
            cursor.close()

    if get_schema_version(conn) == 6:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
            columns = get_account_columns(conn)
            if "initial_balance" not in columns:
                cursor.execute("ALTER TABLE accounts ADD COLUMN initial_balance REAL NULL;")
            if "reconciliation_status" not in columns:
                cursor.execute(
                    "ALTER TABLE accounts ADD COLUMN reconciliation_status "
                    "TEXT NOT NULL DEFAULT 'PENDING' "
                    "CHECK (reconciliation_status IN ("
                    "'PENDING', 'VERIFIED_MATCH', 'DISPUTED_DIFF', 'INTERNAL_LEAK', 'RESOLVED'"
                    "));"
                )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_accounts_reconciliation_status "
                "ON accounts(reconciliation_status);"
            )
            if "last_error_code" not in columns:
                cursor.execute("ALTER TABLE accounts ADD COLUMN last_error_code TEXT NULL;")
            if "last_error_message" not in columns:
                cursor.execute("ALTER TABLE accounts ADD COLUMN last_error_message TEXT NULL;")
            cursor.execute("PRAGMA user_version = 7;")
            conn.commit()
        except sqlite3.Error as exc:
            with contextlib.suppress(sqlite3.Error):
                conn.rollback()
            raise DatabaseCorruptedError(
                "Failed to upgrade database schema from version 6 to version 7",
                safe_details=str(exc),
            ) from exc
        finally:
            cursor.close()

    if get_schema_version(conn) == 7:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
            columns = get_account_columns(conn)
            if "imported_at" not in columns:
                cursor.execute(
                    "ALTER TABLE accounts ADD COLUMN imported_at TEXT NULL;"
                )
                cursor.execute(
                    "UPDATE accounts SET imported_at = created_at WHERE imported_at IS NULL;"
                )
            if "received_at" not in columns:
                cursor.execute("ALTER TABLE accounts ADD COLUMN received_at TEXT NULL;")
            cursor.execute("PRAGMA user_version = 8;")
            conn.commit()
        except sqlite3.Error as exc:
            with contextlib.suppress(sqlite3.Error):
                conn.rollback()
            raise DatabaseCorruptedError(
                "Failed to upgrade database schema from version 7 to version 8",
                safe_details=str(exc),
            ) from exc
        finally:
            cursor.close()

    if get_schema_version(conn) == 8:
        cursor = conn.cursor()
        try:
            cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
            columns = get_account_columns(conn)
            if "reconciliation_resolution_reason" not in columns:
                cursor.execute(
                    "ALTER TABLE accounts ADD COLUMN reconciliation_resolution_reason TEXT NULL "
                    "CHECK (reconciliation_resolution_reason IS NULL OR "
                    "reconciliation_resolution_reason IN ('SELLER_FRAUD', 'INTERNAL_LEAK', 'OTHER'));"
                )
            if "reconciliation_resolved_by" not in columns:
                cursor.execute("ALTER TABLE accounts ADD COLUMN reconciliation_resolved_by TEXT NULL;")
            if "reconciliation_resolved_at" not in columns:
                cursor.execute("ALTER TABLE accounts ADD COLUMN reconciliation_resolved_at TEXT NULL;")
            if "reconciliation_note" not in columns:
                cursor.execute("ALTER TABLE accounts ADD COLUMN reconciliation_note TEXT NULL;")
            cursor.execute("PRAGMA user_version = 9;")
            conn.commit()
        except sqlite3.Error as exc:
            with contextlib.suppress(sqlite3.Error):
                conn.rollback()
            raise DatabaseCorruptedError(
                "Failed to upgrade database schema from version 8 to version 9",
                safe_details=str(exc),
            ) from exc
        finally:
            cursor.close()

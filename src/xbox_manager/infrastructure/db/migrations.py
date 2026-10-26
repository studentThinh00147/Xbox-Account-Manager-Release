"""Database Schema Versioning and Migration Engine.

Tracks database versions via PRAGMA user_version and applies sequential DDL upgrades
within explicit immediate transactions.
"""

import contextlib
import sqlite3
from pathlib import Path

from xbox_manager.core.exceptions import DatabaseCorruptedError, PersistenceError

TARGET_SCHEMA_VERSION = 3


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


def initialize_database(conn: sqlite3.Connection) -> None:
    """Initialize or upgrade database schema to TARGET_SCHEMA_VERSION."""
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
            cursor.execute("PRAGMA user_version = 3;")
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

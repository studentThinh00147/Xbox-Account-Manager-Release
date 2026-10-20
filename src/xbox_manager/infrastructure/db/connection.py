"""SQLite Database Connection Management and PRAGMA Configuration.

Implements SQLite WAL mode, 7 required PRAGMAs, immediate transaction control,
and online backup API.
"""

import os
import platform
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager, suppress
from pathlib import Path

from xbox_manager.core.exceptions import (
    AppError,
    DatabaseUnavailableError,
    PersistenceError,
)


def get_default_database_dir() -> Path:
    """Determine OS-specific application data directory for database storage."""
    env_override = os.environ.get("XBOX_MANAGER_DATA_DIR")
    if env_override:
        return Path(env_override)

    system = platform.system()
    if system == "Windows":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base_dir = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return base_dir / "XboxAccountManager" / "data"

    # Linux / macOS / POSIX fallback
    xdg_data = os.environ.get("XDG_DATA_HOME")
    base_dir = Path(xdg_data) if xdg_data else Path.home() / ".local" / "share"
    return base_dir / "XboxAccountManager" / "data"


def get_default_database_path() -> Path:
    """Determine full file path for default database."""
    env_path = os.environ.get("XBOX_MANAGER_DB_PATH")
    if env_path:
        return Path(env_path)
    return get_default_database_dir() / "xbox_accounts.db"


def configure_connection(conn: sqlite3.Connection) -> None:
    """Configure required runtime PRAGMAs on an active SQLite connection.

    7 Standard Pragmas:
    1. journal_mode = WAL (Write-Ahead Logging for concurrent reads & single writer)
    2. synchronous = NORMAL (Durability with minimal fsync micro-freezes)
    3. foreign_keys = ON (Enforces ON DELETE CASCADE and integrity constraints)
    4. busy_timeout = 5000 (Wait up to 5s before throwing SQLITE_BUSY)
    5. cache_size = -64000 (64MB RAM page cache)
    6. temp_store = MEMORY (In-memory temporary tables and indexes)
    7. encoding = 'UTF-8' (Consistent text encoding)
    """
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    try:
        cursor.execute("PRAGMA journal_mode = WAL;")
        cursor.execute("PRAGMA synchronous = NORMAL;")
        cursor.execute("PRAGMA foreign_keys = ON;")
        cursor.execute("PRAGMA busy_timeout = 5000;")
        cursor.execute("PRAGMA cache_size = -64000;")
        cursor.execute("PRAGMA temp_store = MEMORY;")
        cursor.execute("PRAGMA encoding = 'UTF-8';")
    finally:
        cursor.close()


def create_connection(database_path: str | Path | None = None) -> sqlite3.Connection:
    """Create and configure a new SQLite connection."""
    if database_path is None:
        db_path = get_default_database_path()
    elif str(database_path) == ":memory:":
        db_path = Path(":memory:")
    else:
        db_path = Path(database_path)

    if str(db_path) != ":memory:":
        try:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise DatabaseUnavailableError(
                f"Cannot create database directory: {db_path.parent}",
                safe_details=str(exc),
            ) from exc

    try:
        conn = sqlite3.connect(
            str(db_path),
            timeout=5.0,
            isolation_level=None,  # Explicit transaction control
            check_same_thread=False,
        )
        configure_connection(conn)
        return conn
    except sqlite3.Error as exc:
        raise DatabaseUnavailableError(
            f"Failed to connect to SQLite database at {db_path}",
            safe_details=str(exc),
        ) from exc


@contextmanager
def transaction(conn: sqlite3.Connection) -> Generator[sqlite3.Cursor, None, None]:
    """Context manager executing block inside BEGIN IMMEDIATE TRANSACTION."""
    cursor = conn.cursor()
    cursor.execute("BEGIN IMMEDIATE TRANSACTION;")
    try:
        yield cursor
        conn.commit()
    except Exception as exc:
        with suppress(sqlite3.Error):
            conn.rollback()
        if isinstance(exc, AppError):
            raise
        raise PersistenceError(
            "Transaction failed and rolled back.", safe_details=str(exc)
        ) from exc
    finally:
        cursor.close()


def backup_database(source_conn: sqlite3.Connection, target_path: str | Path) -> None:
    """Perform hot, non-blocking online backup using SQLite Online Backup API."""
    target_p = Path(target_path)
    target_p.parent.mkdir(parents=True, exist_ok=True)

    dest_conn = sqlite3.connect(str(target_p))
    try:
        with dest_conn:
            source_conn.backup(dest_conn, pages=100, sleep=0.01)
    except sqlite3.Error as exc:
        raise PersistenceError(
            f"Failed to backup database to {target_p}", safe_details=str(exc)
        ) from exc
    finally:
        dest_conn.close()

"""Integration tests for SQLite connection and 7 required PRAGMAs."""

import sqlite3
from pathlib import Path

import pytest

from xbox_manager.core.exceptions import PersistenceError
from xbox_manager.infrastructure.db.connection import (
    backup_database,
    configure_connection,
    create_connection,
    transaction,
)


@pytest.mark.integration
class TestSqliteConnection:
    """Verify runtime PRAGMAs, WAL mode, transaction safety, and online backup."""

    def test_pragmas_on_disk_database(self, temp_disk_db: sqlite3.Connection) -> None:
        cursor = temp_disk_db.cursor()

        # 1. journal_mode == wal
        cursor.execute("PRAGMA journal_mode;")
        assert cursor.fetchone()[0].lower() == "wal"

        # 2. synchronous == 1 (NORMAL)
        cursor.execute("PRAGMA synchronous;")
        assert cursor.fetchone()[0] == 1

        # 3. foreign_keys == 1 (ON)
        cursor.execute("PRAGMA foreign_keys;")
        assert cursor.fetchone()[0] == 1

        # 4. busy_timeout == 5000
        cursor.execute("PRAGMA busy_timeout;")
        assert cursor.fetchone()[0] == 5000

        # 5. cache_size == -64000
        cursor.execute("PRAGMA cache_size;")
        assert cursor.fetchone()[0] == -64000

        # 6. temp_store == 2 (MEMORY)
        cursor.execute("PRAGMA temp_store;")
        assert cursor.fetchone()[0] == 2

        # 7. encoding == UTF-8
        cursor.execute("PRAGMA encoding;")
        assert cursor.fetchone()[0] == "UTF-8"

        cursor.close()

    def test_transaction_commit(self, in_memory_db: sqlite3.Connection) -> None:
        with transaction(in_memory_db) as cursor:
            cursor.execute(
                "INSERT INTO accounts (identifier, auth_state) VALUES (?, ?);",
                ("commit_test@outlook.com", "NOT_AUTHENTICATED"),
            )

        cursor = in_memory_db.cursor()
        cursor.execute(
            "SELECT identifier FROM accounts WHERE identifier = ?;",
            ("commit_test@outlook.com",),
        )
        row = cursor.fetchone()
        assert row is not None
        assert row["identifier"] == "commit_test@outlook.com"
        cursor.close()

    def test_transaction_rollback_on_exception(self, in_memory_db: sqlite3.Connection) -> None:
        with pytest.raises(PersistenceError), transaction(in_memory_db) as cursor:
            cursor.execute(
                "INSERT INTO accounts (identifier, auth_state) VALUES (?, ?);",
                ("rollback_test@outlook.com", "NOT_AUTHENTICATED"),
            )
            raise ValueError("Simulated unexpected business failure")

        cursor = in_memory_db.cursor()
        cursor.execute(
            "SELECT * FROM accounts WHERE identifier = ?;",
            ("rollback_test@outlook.com",),
        )
        assert cursor.fetchone() is None
        cursor.close()

    def test_online_backup_database(self, temp_disk_db: sqlite3.Connection, tmp_path: Path) -> None:
        # Insert a sample row into source
        cursor = temp_disk_db.cursor()
        cursor.execute(
            "INSERT INTO accounts (identifier, auth_state) VALUES (?, ?);",
            ("backup_subject@outlook.com", "NOT_AUTHENTICATED"),
        )
        temp_disk_db.commit()
        cursor.close()

        # Perform online backup
        backup_file = tmp_path / "backup_accounts.db"
        backup_database(temp_disk_db, backup_file)
        assert backup_file.exists()

        # Verify target database
        backup_conn = create_connection(backup_file)
        configure_connection(backup_conn)
        b_cursor = backup_conn.cursor()
        b_cursor.execute(
            "SELECT identifier FROM accounts WHERE identifier = ?;",
            ("backup_subject@outlook.com",),
        )
        assert b_cursor.fetchone() is not None
        b_cursor.close()
        backup_conn.close()

    def test_default_database_dir_and_path(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from xbox_manager.infrastructure.db.connection import (
            get_default_database_dir,
            get_default_database_path,
        )

        monkeypatch.setenv("XBOX_MANAGER_DATA_DIR", str(tmp_path / "custom_data"))
        assert get_default_database_dir() == tmp_path / "custom_data"

        monkeypatch.setenv("XBOX_MANAGER_DB_PATH", str(tmp_path / "custom.db"))
        assert get_default_database_path() == tmp_path / "custom.db"

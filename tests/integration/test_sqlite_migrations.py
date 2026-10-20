"""Integration tests for Schema Migrations and Version Tracking."""

import sqlite3

import pytest

from xbox_manager.core.exceptions import DatabaseCorruptedError
from xbox_manager.infrastructure.db.connection import configure_connection
from xbox_manager.infrastructure.db.migrations import (
    TARGET_SCHEMA_VERSION,
    get_schema_version,
    initialize_database,
    set_schema_version,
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

        # Verify tables exist
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = {row[0] for row in cursor.fetchall()}
        assert "accounts" in tables
        assert "sync_batches" in tables
        assert "sync_account_errors" in tables
        cursor.close()
        conn.close()

    def test_migration_idempotent(self) -> None:
        conn = sqlite3.connect(":memory:")
        configure_connection(conn)

        initialize_database(conn)
        assert get_schema_version(conn) == TARGET_SCHEMA_VERSION

        # Calling again should be a clean no-op
        initialize_database(conn)
        assert get_schema_version(conn) == TARGET_SCHEMA_VERSION
        conn.close()

    def test_higher_version_raises_database_corrupted(self) -> None:
        conn = sqlite3.connect(":memory:")
        configure_connection(conn)

        set_schema_version(conn, 999)
        with pytest.raises(DatabaseCorruptedError) as exc_info:
            initialize_database(conn)

        assert "higher than supported target" in str(exc_info.value)
        conn.close()

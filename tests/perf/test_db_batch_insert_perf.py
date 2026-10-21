"""Performance Benchmark: 1.000 Accounts Batch Insert into SQLite WAL.

Architecture.md §5.1 / §5.2 Performance Gate:
- Insert and commit 1.000 accounts into SQLite WAL <= 800 ms.
"""

import sqlite3
import time
from datetime import UTC, datetime

import pytest

from xbox_manager.core.entities import Account
from xbox_manager.core.value_objects import AuthState, SyncStatus
from xbox_manager.infrastructure.db.connection import transaction
from xbox_manager.infrastructure.db.sqlite_account_repo import (
    SqliteAccountRepository,
    _format_datetime,
)


@pytest.mark.perf
class TestDbBatchInsertPerformance:
    """Benchmark tests validating high-performance disk I/O in SQLite WAL mode."""

    def test_insert_1000_accounts_under_800ms(self, temp_disk_db: sqlite3.Connection) -> None:
        """Benchmark inserting 1.000 accounts into SQLite WAL within 800ms."""
        now = datetime.now(UTC)
        accounts = [
            Account(
                identifier=f"perf_user_{i:04d}@outlook.com",
                display_name=f"Player_{i}",
                note="Benchmark account",
                tags="Benchmark,Perf",
                auth_state=AuthState.AUTHENTICATED,
                encrypted_secret_blob=b"benchmark_token_blob",
                balance_amount=round(float(i) * 1.25, 2),
                balance_currency="USD",
                balance_updated_at=now,
                last_sync_status=SyncStatus.SUCCESS,
            )
            for i in range(1000)
        ]

        query = """
            INSERT INTO accounts (
                identifier, display_name, note, tags, auth_state,
                encrypted_secret_blob, balance_amount, balance_currency,
                balance_updated_at, balance_source, last_sync_status,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """
        rows = [
            (
                a.identifier,
                a.display_name,
                a.note,
                a.tags,
                a.auth_state.value,
                a.encrypted_secret_blob,
                a.balance_amount,
                a.balance_currency,
                _format_datetime(a.balance_updated_at),
                None,
                a.last_sync_status.value,
                _format_datetime(a.created_at),
                _format_datetime(a.updated_at),
            )
            for a in accounts
        ]

        start_time = time.perf_counter()

        with transaction(temp_disk_db) as cursor:
            cursor.executemany(query, rows)

        elapsed_ms = (time.perf_counter() - start_time) * 1000.0

        cursor = temp_disk_db.cursor()
        cursor.execute("SELECT count(*) FROM accounts;")
        count = cursor.fetchone()[0]
        cursor.close()

        assert count == 1000
        assert elapsed_ms <= 800.0, f"Batch insert took {elapsed_ms:.2f}ms (threshold: 800ms)"

    def test_bulk_insert_10000_password_accounts_under_2500ms(
        self,
        temp_disk_db: sqlite3.Connection,
    ) -> None:
        repo = SqliteAccountRepository(temp_disk_db)
        accounts = [
            Account(
                identifier=f"perf_password_{index:05d}@outlook.com",
                display_name=f"Password Player {index}",
                encrypted_password_blob=f"encrypted-password-blob-{index:05d}".encode(),
                auth_state=AuthState.NOT_AUTHENTICATED,
                last_sync_status=SyncStatus.IDLE,
            )
            for index in range(10000)
        ]

        started_at = time.perf_counter()
        inserted = repo.create_bulk(accounts)
        elapsed_ms = (time.perf_counter() - started_at) * 1000.0

        assert inserted == 10000
        assert elapsed_ms <= 2500.0, f"Bulk insert took {elapsed_ms:.2f}ms (threshold: 2500ms)"

        count = temp_disk_db.execute("SELECT COUNT(*) FROM accounts;").fetchone()[0]
        assert count == 10000

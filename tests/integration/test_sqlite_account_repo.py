"""Integration tests for SqliteAccountRepository."""

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from xbox_manager.core.entities import (
    Account,
    AccountBalanceUpdateDTO,
    SyncAccountError,
    SyncBatch,
)
from xbox_manager.core.exceptions import (
    AccountDuplicateError,
    RecordNotFoundError,
)
from xbox_manager.core.value_objects import (
    AuthState,
    BalanceSource,
    BatchStatus,
    SyncStatus,
    TriggerType,
)
from xbox_manager.infrastructure.db.sqlite_account_repo import SqliteAccountRepository


@pytest.mark.integration
class TestSqliteAccountRepository:
    """Comprehensive persistence tests for SqliteAccountRepository."""

    def test_create_and_get_by_id_and_identifier(
        self, in_memory_db: sqlite3.Connection, sample_account_factory: Callable[..., Account]
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        account = sample_account_factory(identifier="MasterChief@Xbox.com", display_name="John-117")

        saved = repo.create(account)
        assert saved.id is not None
        assert saved.identifier == "masterchief@xbox.com"

        by_id = repo.get_by_id(saved.id)
        assert by_id is not None
        assert by_id.identifier == "masterchief@xbox.com"
        assert by_id.display_name == "John-117"

        # Case-insensitive lookup (Collate NOCASE)
        by_ident = repo.get_by_identifier("MASTERCHIEF@XBOX.COM")
        assert by_ident is not None
        assert by_ident.id == saved.id

    def test_account_duplicate_raises_error(
        self, in_memory_db: sqlite3.Connection, sample_account_factory: Callable[..., Account]
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        acc1 = sample_account_factory(identifier="dup_user@outlook.com")
        repo.create(acc1)

        acc2 = sample_account_factory(identifier="DUP_USER@outlook.com")
        with pytest.raises(AccountDuplicateError):
            repo.create(acc2)

    def test_balance_amount_none_is_strictly_preserved(
        self, in_memory_db: sqlite3.Connection, sample_account_factory: Callable[..., Account]
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        account = sample_account_factory(
            identifier="no_data@outlook.com",
            balance_amount=None,
            balance_currency=None,
            balance_updated_at=None,
        )
        saved = repo.create(account)
        assert saved.id is not None

        retrieved = repo.get_by_id(saved.id)
        assert retrieved is not None
        assert retrieved.balance_amount is None
        assert retrieved.balance_currency is None
        assert retrieved.balance_updated_at is None

    def test_update_account_and_trigger(
        self, in_memory_db: sqlite3.Connection, sample_account_factory: Callable[..., Account]
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        account = sample_account_factory(identifier="update_me@outlook.com", note="Old Note")
        saved = repo.create(account)
        assert saved.id is not None

        saved.note = "New Note"
        saved.display_name = "NewDisplayName"
        saved.auth_state = AuthState.NEEDS_REAUTH
        updated = repo.update(saved)

        assert updated.note == "New Note"
        assert updated.display_name == "NewDisplayName"
        assert updated.auth_state == AuthState.NEEDS_REAUTH

    def test_delete_cascades_sync_errors(
        self, in_memory_db: sqlite3.Connection, sample_account_factory: Callable[..., Account]
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        account = repo.create(sample_account_factory(identifier="cascade_target@outlook.com"))
        assert account.id is not None

        batch = repo.create_sync_batch(SyncBatch(trigger_type=TriggerType.MANUAL_SINGLE))
        assert batch.id is not None

        # Add error linked to this account and batch
        error = SyncAccountError(
            batch_id=batch.id,
            account_id=account.id,
            error_code="TEST_ERROR",
            error_message="Sample failure",
        )
        repo.record_sync_error(error)

        # Verify error exists
        errors_before = repo.get_recent_errors(batch.id)
        assert len(errors_before) == 1

        # Delete account
        deleted = repo.delete(account.id)
        assert deleted is True

        # Verify account is gone
        assert repo.get_by_id(account.id) is None

        # Verify error was cascaded and deleted automatically by foreign key
        errors_after = repo.get_recent_errors(batch.id)
        assert len(errors_after) == 0

    def test_delete_bulk(
        self, in_memory_db: sqlite3.Connection, sample_account_factory: Callable[..., Account]
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        a1 = repo.create(sample_account_factory(identifier="bulk1@outlook.com"))
        a2 = repo.create(sample_account_factory(identifier="bulk2@outlook.com"))
        a3 = repo.create(sample_account_factory(identifier="bulk3@outlook.com"))

        assert a1.id is not None and a2.id is not None and a3.id is not None
        deleted_count = repo.delete_bulk([a1.id, a2.id])
        assert deleted_count == 2
        assert repo.get_by_id(a1.id) is None
        assert repo.get_by_id(a2.id) is None
        assert repo.get_by_id(a3.id) is not None

    def test_batch_update_balances(
        self, in_memory_db: sqlite3.Connection, sample_account_factory: Callable[..., Account]
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        a1 = repo.create(
            sample_account_factory(identifier="sync1@outlook.com", balance_amount=None)
        )
        a2 = repo.create(
            sample_account_factory(identifier="sync2@outlook.com", balance_amount=None)
        )

        assert a1.id is not None and a2.id is not None

        now = datetime.now(UTC)
        updates = [
            AccountBalanceUpdateDTO(
                account_id=a1.id,
                balance_amount=49.99,
                balance_currency="usd",
                balance_updated_at=now,
                balance_source=BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
                last_sync_status=SyncStatus.SUCCESS,
            ),
            AccountBalanceUpdateDTO(
                account_id=a2.id,
                balance_amount=15.00,
                balance_currency="eur",
                balance_updated_at=now,
                balance_source=BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
                last_sync_status=SyncStatus.SUCCESS,
            ),
        ]

        repo.batch_update_balances(updates)

        u1 = repo.get_by_id(a1.id)
        u2 = repo.get_by_id(a2.id)

        assert u1 is not None and u1.balance_amount == 49.99
        assert u1.balance_currency == "USD"
        assert u1.last_sync_status == SyncStatus.SUCCESS

        assert u2 is not None and u2.balance_amount == 15.00
        assert u2.balance_currency == "EUR"
        assert u2.last_sync_status == SyncStatus.SUCCESS

    def test_sync_batches_and_pruning(
        self, in_memory_db: sqlite3.Connection, sample_account_factory: Callable[..., Account]
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        account = repo.create(sample_account_factory(identifier="prune_test@outlook.com"))
        assert account.id is not None

        # Create old batch (> 60 days ago)
        old_time = datetime.now(UTC) - timedelta(days=65)
        old_batch = SyncBatch(
            trigger_type=TriggerType.MANUAL_ALL,
            started_at=old_time,
            finished_at=old_time,
            status=BatchStatus.COMPLETED,
        )
        saved_old_batch = repo.create_sync_batch(old_batch)
        assert saved_old_batch.id is not None

        # Manually force started_at in SQLite to test date filter
        cursor = in_memory_db.cursor()
        cursor.execute(
            "UPDATE sync_batches SET started_at = ? WHERE id = ?;",
            (old_time.strftime("%Y-%m-%dT%H:%M:%SZ"), saved_old_batch.id),
        )
        in_memory_db.commit()
        cursor.close()

        # Add error to old batch
        repo.record_sync_error(
            SyncAccountError(
                batch_id=saved_old_batch.id,
                account_id=account.id,
                error_code="OLD_ERR",
                error_message="Old failure",
            )
        )

        # Create recent batch (< 60 days ago)
        recent_batch = repo.create_sync_batch(SyncBatch(trigger_type=TriggerType.MANUAL_ALL))
        assert recent_batch.id is not None

        # Prune older than 60 days
        pruned_count = repo.prune_old_batches(days=60)
        assert pruned_count >= 1

        assert repo.get_sync_batch(saved_old_batch.id) is None
        assert repo.get_sync_batch(recent_batch.id) is not None
        assert len(repo.get_recent_errors(saved_old_batch.id)) == 0

    def test_update_nonexistent_account_raises(self, in_memory_db: sqlite3.Connection) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        fake_acc = Account(id=99999, identifier="fake@example.com")
        with pytest.raises(RecordNotFoundError):
            repo.update(fake_acc)

    def test_list_all(
        self, in_memory_db: sqlite3.Connection, sample_account_factory: Callable[..., Account]
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        repo.create(sample_account_factory(identifier="user1@example.com"))
        repo.create(sample_account_factory(identifier="user2@example.com"))
        all_accounts = repo.list_all()
        assert len(all_accounts) == 2

    def test_update_balance_and_status(
        self, in_memory_db: sqlite3.Connection, sample_account_factory: Callable[..., Account]
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        acc = repo.create(sample_account_factory(identifier="single_update@example.com"))
        assert acc.id is not None

        now = datetime.now(UTC)
        repo.update_balance_and_status(
            account_id=acc.id,
            amount=99.99,
            currency="usd",
            updated_at=now,
            source=BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
            status=SyncStatus.SUCCESS,
        )

        refetched = repo.get_by_id(acc.id)
        assert refetched is not None
        assert refetched.balance_amount == 99.99
        assert refetched.balance_currency == "USD"
        assert refetched.last_sync_status == SyncStatus.SUCCESS

    def test_update_sync_batch_and_list_batches(self, in_memory_db: sqlite3.Connection) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        batch = repo.create_sync_batch(SyncBatch(trigger_type=TriggerType.MANUAL_ALL))
        assert batch.id is not None

        batch.status = BatchStatus.COMPLETED
        batch.finished_at = datetime.now(UTC)
        batch.success_count = 5
        batch.failed_count = 1
        batch.duration_ms = 450
        repo.update_sync_batch(batch)

        fetched = repo.get_sync_batch(batch.id)
        assert fetched is not None
        assert fetched.status == BatchStatus.COMPLETED
        assert fetched.success_count == 5

        batches = repo.list_sync_batches(limit=10)
        assert len(batches) == 1

    def test_record_sync_errors_bulk(
        self, in_memory_db: sqlite3.Connection, sample_account_factory: Callable[..., Account]
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        acc = repo.create(sample_account_factory(identifier="err_user@example.com"))
        assert acc.id is not None
        batch = repo.create_sync_batch(SyncBatch(trigger_type=TriggerType.MANUAL_ALL))
        assert batch.id is not None

        errors = [
            SyncAccountError(
                batch_id=batch.id,
                account_id=acc.id,
                error_code="ERR_1",
                error_message="First error",
            ),
            SyncAccountError(
                batch_id=batch.id,
                account_id=acc.id,
                error_code="ERR_2",
                error_message="Second error",
            ),
        ]
        repo.record_sync_errors_bulk(errors)

        recorded = repo.get_recent_errors(batch.id)
        assert len(recorded) == 2

    def test_empty_bulk_operations(self, in_memory_db: sqlite3.Connection) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        assert repo.delete_bulk([]) == 0
        repo.batch_update_balances([])
        repo.record_sync_errors_bulk([])

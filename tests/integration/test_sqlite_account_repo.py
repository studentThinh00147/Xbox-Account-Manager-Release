"""Integration tests for SqliteAccountRepository."""

import sqlite3
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest

from xbox_manager.core.dto import (
    AccountBalanceUpdateDTO,
    AccountFilterDTO,
)
from xbox_manager.core.entities import Account, SyncAccountError, SyncBatch
from xbox_manager.core.exceptions import (
    AccountDuplicateError,
    RecordNotFoundError,
)
from xbox_manager.core.value_objects import (
    AccountSortField,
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

        by_ident = repo.get_by_identifier("MASTERCHIEF@XBOX.COM")
        assert by_ident is not None
        assert by_ident.id == saved.id

    def test_search_and_filter_rows_preserves_received_at(
        self, in_memory_db: sqlite3.Connection, sample_account_factory: Callable[..., Account]
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        received_at = datetime(2025, 12, 14, 10, 15, tzinfo=UTC)
        account = Account(
            identifier="received@outlook.com",
            display_name="Receiver",
            auth_state=AuthState.AUTHENTICATED,
            encrypted_secret_blob=b"token",
            encrypted_password_blob=b"pw",
            balance_amount=10.0,
            balance_currency="USD",
            balance_updated_at=received_at,
            last_sync_status=SyncStatus.SUCCESS,
            received_at=received_at,
        )

        saved = repo.create(account)
        assert saved.id is not None

        rows = repo.search_and_filter_rows(AccountFilterDTO())
        assert any(row.id == saved.id and row.received_at == received_at for row in rows)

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
        saved.last_error_code = "IP_RATE_LIMITED"
        saved.last_error_message = "Smart Lockout"
        updated = repo.update(saved)

        assert updated.note == "New Note"
        assert updated.display_name == "NewDisplayName"
        assert updated.auth_state == AuthState.NEEDS_REAUTH
        loaded = repo.get_by_id(saved.id)
        assert loaded is not None
        assert loaded.last_error_code == "IP_RATE_LIMITED"
        assert loaded.last_error_message == "Smart Lockout"
        row = repo.search_and_filter_rows(AccountFilterDTO())[0]
        assert row.last_error_code == "IP_RATE_LIMITED"
        assert row.last_error_message == "Smart Lockout"

    def test_delete_cascades_sync_errors(
        self, in_memory_db: sqlite3.Connection, sample_account_factory: Callable[..., Account]
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        account = repo.create(sample_account_factory(identifier="cascade_target@outlook.com"))
        assert account.id is not None

        batch = repo.create_sync_batch(SyncBatch(trigger_type=TriggerType.MANUAL_SINGLE))
        assert batch.id is not None

        error = SyncAccountError(
            batch_id=batch.id,
            account_id=account.id,
            error_code="TEST_ERROR",
            error_message="Sample failure",
        )
        repo.record_sync_error(error)

        errors_before = repo.get_recent_errors(batch.id)
        assert len(errors_before) == 1

        deleted = repo.delete(account.id)
        assert deleted is True

        assert repo.get_by_id(account.id) is None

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

        old_time = datetime.now(UTC) - timedelta(days=65)
        old_batch = SyncBatch(
            trigger_type=TriggerType.MANUAL_ALL,
            started_at=old_time,
            finished_at=old_time,
            status=BatchStatus.COMPLETED,
        )
        saved_old_batch = repo.create_sync_batch(old_batch)
        assert saved_old_batch.id is not None

        cursor = in_memory_db.cursor()
        cursor.execute(
            "UPDATE sync_batches SET started_at = ? WHERE id = ?;",
            (old_time.strftime("%Y-%m-%dT%H:%M:%SZ"), saved_old_batch.id),
        )
        in_memory_db.commit()
        cursor.close()

        repo.record_sync_error(
            SyncAccountError(
                batch_id=saved_old_batch.id,
                account_id=account.id,
                error_code="OLD_ERR",
                error_message="Old failure",
            )
        )

        recent_batch = repo.create_sync_batch(SyncBatch(trigger_type=TriggerType.MANUAL_ALL))
        assert recent_batch.id is not None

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


@pytest.mark.integration
class TestSqliteAccountExistsByIdentifier:
    """Verify duplicate detection and exclusion behavior for identifier lookups."""

    def test_exists_by_identifier_returns_false_when_absent(
        self, in_memory_db: sqlite3.Connection
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        assert repo.exists_by_identifier("missing@outlook.com") is False
        assert repo.exists_by_identifier("") is False

    def test_exists_by_identifier_is_case_insensitive_and_trimmed(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        repo.create(sample_account_factory(identifier="mixed.case@outlook.com"))

        assert repo.exists_by_identifier("mixed.case@outlook.com") is True
        assert repo.exists_by_identifier("MIXED.CASE@OUTLOOK.COM") is True
        assert repo.exists_by_identifier("  Mixed.Case@Outlook.com  ") is True
        assert repo.exists_by_identifier("other@outlook.com") is False

    def test_exists_by_identifier_excludes_requested_id(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        first = repo.create(sample_account_factory(identifier="exclude.one@outlook.com"))
        second = repo.create(sample_account_factory(identifier="exclude.two@outlook.com"))
        assert first.id is not None and second.id is not None

        assert repo.exists_by_identifier("exclude.one@outlook.com", exclude_id=first.id) is False
        assert repo.exists_by_identifier("exclude.one@outlook.com", exclude_id=second.id) is True
        assert repo.exists_by_identifier("exclude.one@outlook.com", exclude_id=999_999) is True
        assert repo.exists_by_identifier("exclude.one@outlook.com", exclude_id=None) is True


@pytest.mark.integration
class TestSqliteAccountSearchAndFilter:
    """Verify dynamic, parameterized search and filter queries against SQLite."""

    def _create_search_fixtures(
        self,
        repo: SqliteAccountRepository,
        sample_account_factory: Callable[..., Account],
    ) -> dict[str, Account]:
        alpha = repo.create(
            sample_account_factory(
                identifier="alpha.gamer@outlook.com",
                display_name="Alpha Gamer",
                note="Discount 100% valid",
                tags="VIP,US",
                auth_state=AuthState.AUTHENTICATED,
                last_sync_status=SyncStatus.SUCCESS,
            )
        )
        beta = repo.create(
            sample_account_factory(
                identifier="beta.gamer@outlook.com",
                display_name="Beta Gamer",
                note="Discount 100X valid",
                tags="EU",
                auth_state=AuthState.NEEDS_REAUTH,
                last_sync_status=SyncStatus.FAILED,
            )
        )
        gamma = repo.create(
            sample_account_factory(
                identifier="gamma.gamer@outlook.com",
                display_name="Gamma Gamer",
                note="under_score profile",
                tags="FAMILY",
                auth_state=AuthState.AUTHENTICATED,
                last_sync_status=SyncStatus.FAILED,
            )
        )
        delta = repo.create(
            sample_account_factory(
                identifier="delta.gamer@outlook.com",
                display_name="Delta Gamer",
                note="underXscore profile",
                tags="FAMILY,US",
                auth_state=AuthState.NOT_AUTHENTICATED,
                last_sync_status=SyncStatus.IDLE,
            )
        )
        assert alpha.id is not None and beta.id is not None
        assert gamma.id is not None and delta.id is not None
        return {"alpha": alpha, "beta": beta, "gamma": gamma, "delta": delta}

    def test_empty_filter_returns_all_ordered_by_id(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        fixtures = self._create_search_fixtures(repo, sample_account_factory)

        results = repo.search_and_filter(AccountFilterDTO())

        assert [account.id for account in results] == [
            fixtures["alpha"].id,
            fixtures["beta"].id,
            fixtures["gamma"].id,
            fixtures["delta"].id,
        ]

    def test_search_query_matches_identifier_display_name_and_note(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        fixtures = self._create_search_fixtures(repo, sample_account_factory)

        by_identifier = repo.search_and_filter(AccountFilterDTO(search_query="ALPHA.GAMER"))
        assert [account.id for account in by_identifier] == [fixtures["alpha"].id]

        by_display_name = repo.search_and_filter(AccountFilterDTO(search_query="Gamer"))
        assert len(by_display_name) == 4

        by_note = repo.search_and_filter(AccountFilterDTO(search_query="profile"))
        assert [account.id for account in by_note] == [
            fixtures["gamma"].id,
            fixtures["delta"].id,
        ]

    def test_search_query_escapes_like_wildcards(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        fixtures = self._create_search_fixtures(repo, sample_account_factory)

        percent_results = repo.search_and_filter(AccountFilterDTO(search_query="100%"))
        assert [account.id for account in percent_results] == [fixtures["alpha"].id]

        underscore_results = repo.search_and_filter(AccountFilterDTO(search_query="under_score"))
        assert [account.id for account in underscore_results] == [fixtures["gamma"].id]

        backslash_account = repo.create(
            sample_account_factory(
                identifier="backslash@outlook.com",
                note="path \\ folder",
            )
        )
        assert backslash_account.id is not None
        backslash_results = repo.search_and_filter(AccountFilterDTO(search_query="path \\ folder"))
        assert [account.id for account in backslash_results] == [backslash_account.id]

    def test_filter_by_sync_status_auth_state_and_tag(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        fixtures = self._create_search_fixtures(repo, sample_account_factory)

        failed = repo.search_and_filter(AccountFilterDTO(sync_status=SyncStatus.FAILED))
        assert [account.id for account in failed] == [
            fixtures["beta"].id,
            fixtures["gamma"].id,
        ]

        authenticated = repo.search_and_filter(AccountFilterDTO(auth_state=AuthState.AUTHENTICATED))
        assert [account.id for account in authenticated] == [
            fixtures["alpha"].id,
            fixtures["gamma"].id,
        ]

        vip_tag = repo.search_and_filter(AccountFilterDTO(tag="VIP"))
        assert [account.id for account in vip_tag] == [fixtures["alpha"].id]

        us_tag = repo.search_and_filter(AccountFilterDTO(tag="US"))
        assert [account.id for account in us_tag] == [
            fixtures["alpha"].id,
            fixtures["delta"].id,
        ]

        family_tag = repo.search_and_filter(AccountFilterDTO(tag="family"))
        assert [account.id for account in family_tag] == [
            fixtures["gamma"].id,
            fixtures["delta"].id,
        ]

    def test_combined_filters_use_and_semantics(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        fixtures = self._create_search_fixtures(repo, sample_account_factory)

        combined = repo.search_and_filter(
            AccountFilterDTO(
                search_query="gamer",
                sync_status=SyncStatus.FAILED,
                auth_state=AuthState.NEEDS_REAUTH,
                tag="EU",
            )
        )
        assert [account.id for account in combined] == [fixtures["beta"].id]

        no_match = repo.search_and_filter(
            AccountFilterDTO(
                search_query="alpha",
                sync_status=SyncStatus.FAILED,
            )
        )
        assert no_match == []

    def test_whitespace_only_filters_are_ignored(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        self._create_search_fixtures(repo, sample_account_factory)

        results = repo.search_and_filter(AccountFilterDTO(search_query="   ", tag="   "))
        assert len(results) == 4

    def test_search_supports_offset_and_limit_pagination(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        accounts = [
            repo.create(sample_account_factory(identifier=f"paged{index}@outlook.com"))
            for index in range(5)
        ]
        account_ids = [account.id for account in accounts]

        first_page = repo.search_and_filter(AccountFilterDTO(), offset=0, limit=2)
        second_page = repo.search_and_filter(AccountFilterDTO(), offset=2, limit=2)
        last_page = repo.search_and_filter(AccountFilterDTO(), offset=4, limit=10)

        assert [account.id for account in first_page] == account_ids[0:2]
        assert [account.id for account in second_page] == account_ids[2:4]
        assert [account.id for account in last_page] == account_ids[4:5]
        assert repo.search_and_filter(AccountFilterDTO(), offset=99, limit=2) == []

    def test_search_treats_sql_injection_payload_as_literal(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        self._create_search_fixtures(repo, sample_account_factory)

        results = repo.search_and_filter(AccountFilterDTO(search_query="' OR 1=1 --"))
        assert results == []

        tag_results = repo.search_and_filter(AccountFilterDTO(tag="' OR '1'='1"))
        assert tag_results == []


@pytest.mark.integration
class TestSqliteAccountPasswordBlob:
    """Verify durable encrypted password storage and high-volume password inserts."""

    def test_create_and_read_password_blob_round_trip(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        ciphertext = bytes(range(256)) + b"\x00\xffpassword-tail"
        account = sample_account_factory(
            identifier="password.roundtrip@outlook.com",
            encrypted_password_blob=ciphertext,
        )

        saved = repo.create(account)
        assert saved.id is not None

        retrieved = repo.get_by_id(saved.id)
        assert retrieved is not None
        assert retrieved.encrypted_password_blob == ciphertext
        assert retrieved.encrypted_password_blob is not None
        assert len(retrieved.encrypted_password_blob) == len(ciphertext)

        cursor = in_memory_db.cursor()
        try:
            cursor.execute(
                "SELECT encrypted_password_blob, length(encrypted_password_blob) "
                "FROM accounts WHERE id = ?;",
                (saved.id,),
            )
            row = cursor.fetchone()
        finally:
            cursor.close()

        assert row is not None
        assert bytes(row["encrypted_password_blob"]) == ciphertext
        assert row[1] == len(ciphertext)

    def test_password_blob_defaults_to_null(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        account = sample_account_factory(
            identifier="password.none@outlook.com",
            encrypted_password_blob=None,
        )

        saved = repo.create(account)
        retrieved = repo.get_by_id(saved.id) if saved.id is not None else None

        assert retrieved is not None
        assert retrieved.encrypted_password_blob is None

        cursor = in_memory_db.cursor()
        try:
            cursor.execute(
                "SELECT encrypted_password_blob FROM accounts WHERE identifier = ?;",
                ("password.none@outlook.com",),
            )
            row = cursor.fetchone()
        finally:
            cursor.close()
        assert row is not None
        assert row["encrypted_password_blob"] is None

    def test_update_password_blob_only_changes_password(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        account = sample_account_factory(
            identifier="password.update.only@outlook.com",
            note="Untouched",
            encrypted_secret_blob=b"token-before",
            encrypted_password_blob=b"password-before",
        )
        saved = repo.create(account)
        assert saved.id is not None

        repo.update_password_blob(saved.id, b"password-after")

        refreshed = repo.get_by_id(saved.id)
        assert refreshed is not None
        assert refreshed.encrypted_password_blob == b"password-after"
        assert refreshed.encrypted_secret_blob == b"token-before"
        assert refreshed.note == "Untouched"
        assert refreshed.auth_state == saved.auth_state

    def test_update_password_blob_can_clear_password(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        saved = repo.create(
            sample_account_factory(
                identifier="password.clear@outlook.com",
                encrypted_password_blob=b"password-before",
            )
        )
        assert saved.id is not None

        repo.update_password_blob(saved.id, None)

        refreshed = repo.get_by_id(saved.id)
        assert refreshed is not None
        assert refreshed.encrypted_password_blob is None
        assert refreshed.encrypted_secret_blob == b"encrypted_token_sample"

    def test_update_password_blob_missing_account_raises(
        self,
        in_memory_db: sqlite3.Connection,
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)

        with pytest.raises(RecordNotFoundError):
            repo.update_password_blob(999_999, b"orphan-password")

    def test_update_account_preserves_password_and_token(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        saved = repo.create(
            sample_account_factory(
                identifier="password.preserve@outlook.com",
                encrypted_password_blob=b"password-blob",
                encrypted_secret_blob=b"token-blob",
            )
        )
        assert saved.id is not None

        saved.display_name = "Renamed"
        repo.update(saved)

        refreshed = repo.get_by_id(saved.id)
        assert refreshed is not None
        assert refreshed.display_name == "Renamed"
        assert refreshed.encrypted_password_blob == b"password-blob"
        assert refreshed.encrypted_secret_blob == b"token-blob"

    def test_create_bulk_empty_list_returns_zero(self, in_memory_db: sqlite3.Connection) -> None:
        repo = SqliteAccountRepository(in_memory_db)

        assert repo.create_bulk([]) == 0
        assert repo.list_all() == []

    def test_create_bulk_inserts_one_thousand_password_accounts_under_500ms(
        self,
        temp_disk_db: sqlite3.Connection,
    ) -> None:
        repo = SqliteAccountRepository(temp_disk_db)
        accounts = [
            Account(
                identifier=f"bulk_password_{index:04d}@outlook.com",
                display_name=f"Bulk {index}",
                encrypted_secret_blob=b"bulk-token-blob",
                encrypted_password_blob=f"cipher-password-{index:04d}".encode(),
                auth_state=AuthState.NOT_AUTHENTICATED,
                last_sync_status=SyncStatus.IDLE,
            )
            for index in range(1000)
        ]

        started_at = time.perf_counter()
        inserted = repo.create_bulk(accounts)
        elapsed_ms = (time.perf_counter() - started_at) * 1000.0

        assert inserted == 1000
        assert elapsed_ms < 500.0, f"Bulk insert took {elapsed_ms:.2f}ms"

        count = temp_disk_db.execute("SELECT COUNT(*) FROM accounts;").fetchone()[0]
        assert count == 1000

        first = repo.get_by_identifier("bulk_password_0000@outlook.com")
        last = repo.get_by_identifier("bulk_password_0999@outlook.com")
        assert first is not None and last is not None
        assert first.encrypted_password_blob == b"cipher-password-0000"
        assert last.encrypted_password_blob == b"cipher-password-0999"

    def test_create_bulk_opens_one_transaction_for_all_rows(
        self,
        in_memory_db: sqlite3.Connection,
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        accounts = [
            Account(
                identifier=f"bulk_atomic_{index:03d}@outlook.com",
                encrypted_password_blob=f"blob-{index}".encode(),
            )
            for index in range(250)
        ]

        inserted = repo.create_bulk(accounts)

        assert inserted == 250
        assert len(repo.list_all()) == 250
        assert all(account.encrypted_password_blob is not None for account in repo.list_all())

    def test_delete_account_removes_password_blob(
        self,
        in_memory_db: sqlite3.Connection,
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        saved = repo.create(
            Account(
                identifier="password.delete@outlook.com",
                encrypted_password_blob=b"doomed-password-blob",
            )
        )
        assert saved.id is not None

        assert repo.delete(saved.id) is True
        assert repo.get_by_id(saved.id) is None

        cursor = in_memory_db.cursor()
        try:
            cursor.execute(
                "SELECT COUNT(*) FROM accounts WHERE encrypted_password_blob IS NOT NULL;"
            )
            remaining = cursor.fetchone()[0]
        finally:
            cursor.close()
        assert remaining == 0


@pytest.mark.integration
class TestSqliteAccountPaginationProjectionAndTargetedUpdates:
    """Verify count, projection, sorting, bulk duplicate handling, and targeted updates."""

    def _seed(
        self,
        repo: SqliteAccountRepository,
        factory: Callable[..., Account],
    ) -> dict[str, Account]:
        now = datetime.now(UTC)
        alpha = repo.create(
            factory(
                identifier="alpha@outlook.com",
                display_name="Alpha",
                tags="VIP",
                auth_state=AuthState.AUTHENTICATED,
                balance_amount=10.0,
                balance_currency="USD",
                balance_updated_at=now,
                balance_source=BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
                last_sync_status=SyncStatus.SUCCESS,
                encrypted_password_blob=b"password-alpha",
                encrypted_secret_blob=b"token-alpha",
            )
        )
        beta = repo.create(
            factory(
                identifier="beta@outlook.com",
                display_name="Beta",
                tags="EU",
                auth_state=AuthState.NOT_AUTHENTICATED,
                balance_amount=None,
                balance_currency=None,
                balance_updated_at=None,
                balance_source=None,
                last_sync_status=SyncStatus.FAILED,
                encrypted_password_blob=None,
                encrypted_secret_blob=None,
            )
        )
        gamma = repo.create(
            factory(
                identifier="gamma@outlook.com",
                display_name="Gamma",
                tags="VIP,EU",
                auth_state=AuthState.NEEDS_REAUTH,
                balance_amount=5.0,
                balance_currency="USD",
                balance_updated_at=now - timedelta(days=2),
                balance_source=BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
                last_sync_status=SyncStatus.IDLE,
                encrypted_password_blob=b"password-gamma",
                encrypted_secret_blob=None,
            )
        )
        assert alpha.id is not None and beta.id is not None and gamma.id is not None
        return {"alpha": alpha, "beta": beta, "gamma": gamma}

    def test_count_accounts_reports_table_size(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)

        assert repo.count_accounts() == 0

        self._seed(repo, sample_account_factory)

        assert repo.count_accounts() == 3

    def test_list_identifiers_returns_sorted_identifiers_only(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        self._seed(repo, sample_account_factory)

        assert repo.list_identifiers() == [
            "alpha@outlook.com",
            "beta@outlook.com",
            "gamma@outlook.com",
        ]

    def test_count_and_filter_applies_all_criteria(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        self._seed(repo, sample_account_factory)
        now = datetime.now(UTC)

        assert repo.count_and_filter(AccountFilterDTO()) == 3
        assert repo.count_and_filter(AccountFilterDTO(sync_status=SyncStatus.FAILED)) == 1
        assert repo.count_and_filter(AccountFilterDTO(auth_state=AuthState.AUTHENTICATED)) == 1
        assert repo.count_and_filter(AccountFilterDTO(tag="VIP")) == 2
        assert repo.count_and_filter(AccountFilterDTO(has_balance=True)) == 2
        assert repo.count_and_filter(AccountFilterDTO(has_balance=False)) == 1
        assert (
            repo.count_and_filter(AccountFilterDTO(balance_updated_before=now - timedelta(days=1)))
            == 1
        )
        assert (
            repo.count_and_filter(AccountFilterDTO(balance_updated_after=now - timedelta(days=1)))
            == 1
        )
        assert repo.count_and_filter(AccountFilterDTO(search_query="alpha")) == 1
        assert repo.count_and_filter(AccountFilterDTO(search_query="no-match")) == 0

    def test_search_and_filter_rows_returns_lightweight_projection(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        fixtures = self._seed(repo, sample_account_factory)

        rows = repo.search_and_filter_rows(AccountFilterDTO(), offset=0, limit=2)

        assert [row.id for row in rows] == [fixtures["alpha"].id, fixtures["beta"].id]
        assert rows[0].identifier == "alpha@outlook.com"
        assert rows[0].has_password is True
        assert rows[0].has_token is True
        assert rows[0].balance_amount == 10.0
        assert rows[1].has_password is False
        assert rows[1].has_token is False
        assert rows[1].balance_amount is None
        assert not hasattr(rows[0], "encrypted_password_blob")
        assert not hasattr(rows[0], "encrypted_secret_blob")
        assert not hasattr(rows[0], "note")

    def test_search_and_filter_rows_uses_offset_and_limit(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        fixtures = self._seed(repo, sample_account_factory)

        tail = repo.search_and_filter_rows(AccountFilterDTO(), offset=2, limit=10)
        beyond = repo.search_and_filter_rows(AccountFilterDTO(), offset=99, limit=10)

        assert [row.id for row in tail] == [fixtures["gamma"].id]
        assert beyond == []

    @pytest.mark.parametrize(
        ("sort_field", "sort_desc", "expected_order"),
        [
            (AccountSortField.ID, True, ["gamma", "beta", "alpha"]),
            (AccountSortField.IDENTIFIER, False, ["alpha", "beta", "gamma"]),
            (AccountSortField.IDENTIFIER, True, ["gamma", "beta", "alpha"]),
            (AccountSortField.DISPLAY_NAME, False, ["alpha", "beta", "gamma"]),
            (AccountSortField.DISPLAY_NAME, True, ["gamma", "beta", "alpha"]),
            (AccountSortField.BALANCE_AMOUNT, False, ["gamma", "alpha", "beta"]),
            (AccountSortField.BALANCE_AMOUNT, True, ["alpha", "gamma", "beta"]),
            (AccountSortField.LAST_SYNC_STATUS, False, ["beta", "gamma", "alpha"]),
            (AccountSortField.LAST_SYNC_STATUS, True, ["alpha", "gamma", "beta"]),
        ],
    )
    def test_search_and_filter_rows_uses_whitelisted_sorting(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
        sort_field: AccountSortField,
        sort_desc: bool,
        expected_order: list[str],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        fixtures = self._seed(repo, sample_account_factory)

        rows = repo.search_and_filter_rows(
            AccountFilterDTO(),
            offset=0,
            limit=100,
            sort_field=sort_field,
            sort_desc=sort_desc,
        )

        expected_ids = [fixtures[name].id for name in expected_order]
        assert [row.id for row in rows] == expected_ids

    def test_search_rows_filters_combine_with_sorting_and_pagination(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        self._seed(repo, sample_account_factory)

        rows = repo.search_and_filter_rows(
            AccountFilterDTO(tag="VIP", has_balance=True),
            offset=0,
            limit=1,
            sort_field=AccountSortField.BALANCE_AMOUNT,
            sort_desc=True,
        )

        assert len(rows) == 1
        assert rows[0].identifier == "alpha@outlook.com"

    def test_create_bulk_ignore_duplicates_skips_existing_rows(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        fixtures = self._seed(repo, sample_account_factory)

        inserted, skipped = repo.create_bulk_ignore_duplicates(
            [
                sample_account_factory(
                    identifier="ALPHA@outlook.com",
                    display_name="Should Not Replace",
                ),
                sample_account_factory(identifier="new.one@outlook.com"),
                sample_account_factory(identifier="new.two@outlook.com"),
            ]
        )

        assert (inserted, skipped) == (2, 1)
        assert repo.count_accounts() == 5
        preserved = repo.get_by_identifier("alpha@outlook.com")
        assert preserved is not None
        assert preserved.display_name == "Alpha"
        assert preserved.id == fixtures["alpha"].id

    def test_create_bulk_ignore_duplicates_empty_list(
        self,
        in_memory_db: sqlite3.Connection,
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)

        assert repo.create_bulk_ignore_duplicates([]) == (0, 0)

    def test_create_bulk_maps_duplicate_integrity_error_and_rolls_back(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        self._seed(repo, sample_account_factory)

        with pytest.raises(AccountDuplicateError):
            repo.create_bulk(
                [
                    sample_account_factory(identifier="fresh@outlook.com"),
                    sample_account_factory(identifier="beta@outlook.com"),
                ]
            )

        assert repo.count_accounts() == 3
        assert repo.get_by_identifier("fresh@outlook.com") is None

    def test_update_profile_changes_only_user_managed_fields(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        fixtures = self._seed(repo, sample_account_factory)
        alpha = fixtures["alpha"]
        assert alpha.id is not None

        changed = repo.update_profile(alpha.id, "Renamed Alpha", None, "FAMILY")

        assert changed is True
        refreshed = repo.get_by_id(alpha.id)
        assert refreshed is not None
        assert refreshed.display_name == "Renamed Alpha"
        assert refreshed.note is None
        assert refreshed.tags == "FAMILY"
        assert refreshed.encrypted_password_blob == b"password-alpha"
        assert refreshed.encrypted_secret_blob == b"token-alpha"
        assert refreshed.balance_amount == 10.0
        assert refreshed.balance_currency == "USD"
        assert refreshed.auth_state == AuthState.AUTHENTICATED
        assert refreshed.last_sync_status == SyncStatus.SUCCESS

    def test_update_profile_missing_account_returns_false(
        self,
        in_memory_db: sqlite3.Connection,
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)

        assert repo.update_profile(999_999, "Ghost", None, None) is False

    def test_clear_password_blob_preserves_token_and_balance(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        fixtures = self._seed(repo, sample_account_factory)
        alpha = fixtures["alpha"]
        assert alpha.id is not None

        cleared = repo.clear_password_blob(alpha.id)

        assert cleared is True
        refreshed = repo.get_by_id(alpha.id)
        assert refreshed is not None
        assert refreshed.encrypted_password_blob is None
        assert refreshed.encrypted_secret_blob == b"token-alpha"
        assert refreshed.balance_amount == 10.0
        assert refreshed.balance_currency == "USD"
        assert refreshed.auth_state == AuthState.AUTHENTICATED

    def test_clear_password_blob_missing_account_returns_false(
        self,
        in_memory_db: sqlite3.Connection,
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)

        assert repo.clear_password_blob(999_999) is False

    def test_targeted_auth_updates_preserve_balance_and_password(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        fixtures = self._seed(repo, sample_account_factory)
        alpha = fixtures["alpha"]
        assert alpha.id is not None

        repo.update_auth_credentials(alpha.id, b"new-token", AuthState.AUTHENTICATED)
        authenticated = repo.get_by_id(alpha.id)
        assert authenticated is not None
        assert authenticated.encrypted_secret_blob == b"new-token"
        assert authenticated.encrypted_password_blob == b"password-alpha"
        assert authenticated.balance_amount == 10.0

        repo.clear_auth_credentials(alpha.id)
        cleared = repo.get_by_id(alpha.id)
        assert cleared is not None
        assert cleared.encrypted_secret_blob is None
        assert cleared.auth_state == AuthState.NOT_AUTHENTICATED
        assert cleared.encrypted_password_blob == b"password-alpha"
        assert cleared.balance_amount == 10.0
        assert cleared.balance_currency == "USD"

    def test_country_filtering_sorting_and_distinct_aggregation(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        repo.create(
            sample_account_factory(identifier="us1@outlook.com", country="US", balance_amount=15.0)
        )
        repo.create(
            sample_account_factory(identifier="us2@outlook.com", country="US", balance_amount=5.0)
        )
        repo.create(
            sample_account_factory(identifier="tr1@outlook.com", country="TR", balance_amount=20.0)
        )
        repo.create(
            sample_account_factory(
                identifier="no_country@outlook.com", country=None, balance_amount=None
            )
        )

        summary = repo.list_distinct_countries()
        assert summary == [("US", 2), ("TR", 1)]

        us_rows = repo.search_and_filter_rows(AccountFilterDTO(country="US"))
        assert len(us_rows) == 2
        assert {row.identifier for row in us_rows} == {"us1@outlook.com", "us2@outlook.com"}

        tr_count = repo.count_and_filter(AccountFilterDTO(country="tr"))
        assert tr_count == 1

        sorted_asc = repo.search_and_filter_rows(
            AccountFilterDTO(),
            sort_field=AccountSortField.COUNTRY,
            sort_desc=False,
        )
        assert [r.country for r in sorted_asc] == [None, "TR", "US", "US"]

    def test_delete_by_identifier_removes_record(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        repo.create(sample_account_factory(identifier="remove.me@outlook.com"))
        assert repo.exists_by_identifier("remove.me@outlook.com") is True

        assert repo.delete_by_identifier("remove.me@outlook.com") is True
        assert repo.exists_by_identifier("remove.me@outlook.com") is False
        assert repo.delete_by_identifier("remove.me@outlook.com") is False

    def test_filter_by_display_name_in_sqlite(
        self,
        in_memory_db: sqlite3.Connection,
        sample_account_factory: Callable[..., Account],
    ) -> None:
        repo = SqliteAccountRepository(in_memory_db)
        repo.create(
            sample_account_factory(identifier="user1@outlook.com", display_name="Master Chief")
        )
        repo.create(
            sample_account_factory(identifier="user2@outlook.com", display_name="Cortana AI")
        )

        chief_rows = repo.search_and_filter_rows(AccountFilterDTO(display_name="Chief"))
        assert len(chief_rows) == 1
        assert chief_rows[0].identifier == "user1@outlook.com"

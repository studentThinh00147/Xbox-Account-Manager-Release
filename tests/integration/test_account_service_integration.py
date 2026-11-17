"""Integration tests for AccountService using SQLite WAL and DevFallbackSecretStore."""

import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from xbox_manager.core.dto import (
    AccountBatchItemDTO,
    AccountCreateDTO,
    AccountFilterDTO,
    AccountUpdateDTO,
)
from xbox_manager.core.entities import Account, SyncAccountError, SyncBatch
from xbox_manager.core.exceptions import (
    AccountDuplicateError,
    InvalidIdentifierError,
    InvalidPasswordError,
    RecordNotFoundError,
)
from xbox_manager.core.value_objects import (
    AuthState,
    BalanceSource,
    SyncStatus,
    TriggerType,
)
from xbox_manager.infrastructure.db.sqlite_account_repo import SqliteAccountRepository
from xbox_manager.infrastructure.db.sqlite_mail_repo import SqliteMailRepository
from xbox_manager.infrastructure.security.dpapi_store import DevFallbackSecretStore
from xbox_manager.services.account_service import AccountService


@pytest.fixture
def repository(in_memory_db: sqlite3.Connection) -> SqliteAccountRepository:
    return SqliteAccountRepository(in_memory_db)


@pytest.fixture
def service(
    repository: SqliteAccountRepository,
    mock_secret_store: DevFallbackSecretStore,
) -> AccountService:
    return AccountService(repository=repository, secret_store=mock_secret_store)


def _require_account(repository: SqliteAccountRepository, account_id: int) -> Account:
    account = repository.get_by_id(account_id)
    assert account is not None
    return account


@pytest.mark.integration
class TestAccountServiceIntegration:
    """Verify end-to-end account lifecycle against real SQLite persistence."""

    def test_import_credentials_bulk_encrypts_and_skips_duplicates(
        self,
        service: AccountService,
        repository: SqliteAccountRepository,
        mock_secret_store: DevFallbackSecretStore,
    ) -> None:
        inserted, duplicates, errors = service.import_credentials_bulk(
            [
                "first@example.com: password-one ",
                "second@example.com,password-two",
                "third@example.com\tpassword-three",
                "invalid-line",
                "first@example.com:another-password",
            ]
        )

        assert (inserted, duplicates) == (3, 1)
        assert len(errors) == 1
        assert "Row 4" in errors[0]
        first = repository.get_by_identifier("first@example.com")
        assert first is not None
        assert first.encrypted_password_blob is not None
        assert mock_secret_store.decrypt(first.encrypted_password_blob) == b"password-one"

    def test_import_credentials_bulk_persists_2fa_mailbox(
        self,
        in_memory_db: sqlite3.Connection,
        mock_secret_store: DevFallbackSecretStore,
    ) -> None:
        account_repository = SqliteAccountRepository(in_memory_db)
        mail_repository = SqliteMailRepository(in_memory_db, mock_secret_store)
        service = AccountService(
            repository=account_repository,
            secret_store=mock_secret_store,
            mail_repository=mail_repository,
        )

        inserted, duplicates, errors = service.import_credentials_bulk(
            ["user@outlook.com  LoginPass!  mail@hc0210.top  MailPass!  200"]
        )

        assert (inserted, duplicates, errors) == (1, 0, [])
        account = account_repository.get_by_identifier("user@outlook.com")
        assert account is not None
        assert account.id is not None
        credential = mail_repository.get_credential(account.id)
        assert credential is not None
        assert credential.mailbox_address == "mail@hc0210.top"
        assert mail_repository.get_mailbox_password(account.id) == "MailPass!"

    def test_account_lifecycle_end_to_end(
        self,
        in_memory_db: sqlite3.Connection,
        service: AccountService,
        mock_secret_store: DevFallbackSecretStore,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(
                identifier="  Lifecycle.User@Outlook.COM ",
                display_name="Lifecycle User",
                note="Initial note",
                tags="VIP,US",
            )
        )
        assert created.id is not None
        account_id = created.id
        assert created.identifier == "lifecycle.user@outlook.com"
        assert created.auth_state == AuthState.NOT_AUTHENTICATED
        assert created.balance_amount is None
        assert created.balance_currency is None
        assert created.last_sync_status == SyncStatus.IDLE

        fetched = service.get_account(account_id)
        assert fetched.identifier == created.identifier
        assert fetched.display_name == "Lifecycle User"

        updated = service.update_account_info(
            account_id,
            AccountUpdateDTO(
                display_name="Updated User",
                note="Updated note",
                tags="VIP,FAMILY",
            ),
        )
        assert updated.display_name == "Updated User"
        assert updated.note == "Updated note"
        assert updated.tags == "VIP,FAMILY"
        assert updated.auth_state == AuthState.NOT_AUTHENTICATED
        assert updated.balance_amount is None

        token = b"lifecycle-refresh-token-secret"
        authenticated = service.update_auth_credentials(account_id, token)
        assert authenticated.auth_state == AuthState.AUTHENTICATED
        assert authenticated.encrypted_secret_blob is not None
        assert authenticated.encrypted_secret_blob != token
        assert token not in authenticated.encrypted_secret_blob
        assert mock_secret_store.decrypt(authenticated.encrypted_secret_blob) == token
        assert authenticated.balance_amount is None

        cursor = in_memory_db.cursor()
        try:
            cursor.execute(
                "SELECT encrypted_secret_blob FROM accounts WHERE id = ?;",
                (account_id,),
            )
            row = cursor.fetchone()
        finally:
            cursor.close()
        assert row is not None
        persisted_blob = bytes(row["encrypted_secret_blob"])
        assert persisted_blob == authenticated.encrypted_secret_blob
        assert token not in persisted_blob
        assert mock_secret_store.decrypt(persisted_blob) == token

        cleared = service.clear_auth_credentials(account_id)
        assert cleared.auth_state == AuthState.NOT_AUTHENTICATED
        assert cleared.encrypted_secret_blob is None
        assert service.get_account(account_id).encrypted_secret_blob is None

        assert service.delete_account(account_id) is True
        with pytest.raises(RecordNotFoundError):
            service.get_account(account_id)
        assert service.get_by_identifier("lifecycle.user@outlook.com") is None

        cursor = in_memory_db.cursor()
        try:
            cursor.execute("SELECT COUNT(*) AS total FROM accounts;")
            count_row = cursor.fetchone()
        finally:
            cursor.close()
        assert count_row is not None
        assert count_row["total"] == 0

    def test_cascading_delete_removes_errors_on_account_service_delete(
        self,
        in_memory_db: sqlite3.Connection,
        repository: SqliteAccountRepository,
        service: AccountService,
    ) -> None:
        first = service.create_account(AccountCreateDTO(identifier="cascade.one@outlook.com"))
        second = service.create_account(AccountCreateDTO(identifier="cascade.two@outlook.com"))
        third = service.create_account(AccountCreateDTO(identifier="cascade.three@outlook.com"))
        assert first.id is not None and second.id is not None and third.id is not None

        batch = repository.create_sync_batch(SyncBatch(trigger_type=TriggerType.MANUAL_ALL))
        assert batch.id is not None

        repository.record_sync_errors_bulk(
            [
                SyncAccountError(
                    batch_id=batch.id,
                    account_id=first.id,
                    error_code="AUTH_EXPIRED",
                    error_message="Token expired for first account",
                ),
                SyncAccountError(
                    batch_id=batch.id,
                    account_id=second.id,
                    error_code="RATE_LIMITED",
                    error_message="Rate limited for second account",
                ),
                SyncAccountError(
                    batch_id=batch.id,
                    account_id=third.id,
                    error_code="NETWORK",
                    error_message="Network failure for third account",
                ),
            ]
        )
        assert len(repository.get_recent_errors(batch.id)) == 3

        assert service.delete_account(first.id) is True
        remaining = repository.get_recent_errors(batch.id)
        assert len(remaining) == 2
        assert {error.account_id for error in remaining} == {second.id, third.id}

        assert service.delete_accounts_bulk([second.id, third.id]) == 2
        assert repository.get_recent_errors(batch.id) == []

        cursor = in_memory_db.cursor()
        try:
            cursor.execute("SELECT COUNT(*) AS total FROM sync_account_errors;")
            error_row = cursor.fetchone()
            cursor.execute("SELECT COUNT(*) AS total FROM accounts;")
            account_row = cursor.fetchone()
        finally:
            cursor.close()
        assert error_row is not None and account_row is not None
        assert error_row["total"] == 0
        assert account_row["total"] == 0

        assert repository.get_sync_batch(batch.id) is not None

    def test_concurrent_search_and_filter_in_sqlite(
        self,
        repository: SqliteAccountRepository,
        service: AccountService,
    ) -> None:
        alpha = service.create_account(
            AccountCreateDTO(
                identifier="alpha.gamer@outlook.com",
                display_name="Alpha Gamer",
                note="Discount 100% valid",
                tags="VIP,US",
            )
        )
        beta = service.create_account(
            AccountCreateDTO(
                identifier="beta.gamer@outlook.com",
                display_name="Beta Gamer",
                note="Discount 100X valid",
                tags="EU",
            )
        )
        gamma = service.create_account(
            AccountCreateDTO(
                identifier="gamma.gamer@outlook.com",
                display_name="Gamma Gamer",
                note="under_score profile",
                tags="FAMILY",
            )
        )
        delta = service.create_account(
            AccountCreateDTO(
                identifier="delta.gamer@outlook.com",
                display_name="Delta Gamer",
                note="underXscore profile",
                tags="FAMILY,US",
            )
        )
        assert alpha.id is not None and beta.id is not None
        assert gamma.id is not None and delta.id is not None

        alpha_record = _require_account(repository, alpha.id)
        beta_record = _require_account(repository, beta.id)
        gamma_record = _require_account(repository, gamma.id)
        alpha_record.last_sync_status = SyncStatus.SUCCESS
        alpha_record.auth_state = AuthState.AUTHENTICATED
        beta_record.last_sync_status = SyncStatus.FAILED
        beta_record.auth_state = AuthState.NEEDS_REAUTH
        gamma_record.last_sync_status = SyncStatus.FAILED
        gamma_record.auth_state = AuthState.AUTHENTICATED
        repository.update(alpha_record)
        repository.update(beta_record)
        repository.update(gamma_record)

        assert [account.id for account in repository.search_and_filter(AccountFilterDTO())] == [
            alpha.id,
            beta.id,
            gamma.id,
            delta.id,
        ]

        by_identifier = repository.search_and_filter(AccountFilterDTO(search_query="ALPHA.GAMER"))
        assert [account.id for account in by_identifier] == [alpha.id]

        by_display_name = repository.search_and_filter(AccountFilterDTO(search_query="Gamer"))
        assert [account.id for account in by_display_name] == [
            alpha.id,
            beta.id,
            gamma.id,
            delta.id,
        ]

        by_note = repository.search_and_filter(AccountFilterDTO(search_query="profile"))
        assert [account.id for account in by_note] == [gamma.id, delta.id]

        escaped_percent = repository.search_and_filter(AccountFilterDTO(search_query="100%"))
        assert [account.id for account in escaped_percent] == [alpha.id]

        escaped_underscore = repository.search_and_filter(
            AccountFilterDTO(search_query="under_score")
        )
        assert [account.id for account in escaped_underscore] == [gamma.id]

        by_sync_status = repository.search_and_filter(
            AccountFilterDTO(sync_status=SyncStatus.FAILED)
        )
        assert [account.id for account in by_sync_status] == [beta.id, gamma.id]

        by_auth_state = repository.search_and_filter(
            AccountFilterDTO(auth_state=AuthState.AUTHENTICATED)
        )
        assert [account.id for account in by_auth_state] == [alpha.id, gamma.id]

        by_tag = repository.search_and_filter(AccountFilterDTO(tag="US"))
        assert [account.id for account in by_tag] == [alpha.id, delta.id]

        combined = repository.search_and_filter(
            AccountFilterDTO(
                search_query="gamer",
                sync_status=SyncStatus.FAILED,
                auth_state=AuthState.NEEDS_REAUTH,
                tag="EU",
            )
        )
        assert [account.id for account in combined] == [beta.id]

        assert (
            repository.search_and_filter(AccountFilterDTO(search_query="   ", tag="   "))
            == repository.list_all()
        )

        assert repository.search_and_filter(AccountFilterDTO(search_query="no-such-account")) == []

        injection_attempt = "' OR 1=1 --"
        assert repository.search_and_filter(AccountFilterDTO(search_query=injection_attempt)) == []

    def test_balance_invariants_preserved(
        self,
        in_memory_db: sqlite3.Connection,
        repository: SqliteAccountRepository,
        service: AccountService,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(
                identifier="balance.none@outlook.com",
                display_name="No Balance",
                note="Never synced",
                tags="NEW",
            )
        )
        assert created.id is not None
        account_id = created.id

        def assert_balance_is_null() -> None:
            fetched = service.get_account(account_id)
            assert fetched.balance_amount is None
            assert fetched.balance_currency is None
            assert fetched.balance_updated_at is None
            assert fetched.balance_source is None

            cursor = in_memory_db.cursor()
            try:
                cursor.execute(
                    "SELECT balance_amount, balance_currency FROM accounts WHERE id = ?;",
                    (account_id,),
                )
                row = cursor.fetchone()
            finally:
                cursor.close()
            assert row is not None
            assert row["balance_amount"] is None
            assert row["balance_currency"] is None

        assert_balance_is_null()

        service.update_account_info(
            account_id,
            AccountUpdateDTO(display_name="Still No Balance", note="Edited", tags="EDITED"),
        )
        assert_balance_is_null()

        service.update_auth_credentials(account_id, b"balance-token")
        assert_balance_is_null()

        service.clear_auth_credentials(account_id)
        assert_balance_is_null()

        search_page = service.search_accounts_page(AccountFilterDTO(search_query="balance.none"))
        assert search_page.total == 1
        assert search_page.items[0].balance_amount is None
        assert_balance_is_null()

        funded = service.create_account(AccountCreateDTO(identifier="balance.funded@outlook.com"))
        assert funded.id is not None
        repository.update_balance_and_status(
            account_id=funded.id,
            amount=125.50,
            currency="usd",
            updated_at=datetime.now(UTC),
            source=BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
            status=SyncStatus.SUCCESS,
        )

        funded_updated = service.update_account_info(
            funded.id,
            AccountUpdateDTO(display_name="Funded", note="Preserve balance", tags="PAID"),
        )
        assert funded_updated.balance_amount == 125.50
        assert funded_updated.balance_currency == "USD"
        assert funded_updated.balance_source == BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API
        assert funded_updated.last_sync_status == SyncStatus.SUCCESS

        funded_authenticated = service.update_auth_credentials(funded.id, b"funded-token")
        assert funded_authenticated.balance_amount == 125.50
        assert funded_authenticated.balance_currency == "USD"

        funded_cleared = service.clear_auth_credentials(funded.id)
        assert funded_cleared.balance_amount == 125.50
        assert funded_cleared.balance_currency == "USD"

        cursor = in_memory_db.cursor()
        try:
            cursor.execute(
                "SELECT balance_amount FROM accounts WHERE id = ?;",
                (funded.id,),
            )
            funded_row = cursor.fetchone()
        finally:
            cursor.close()
        assert funded_row is not None
        assert funded_row["balance_amount"] == 125.50

    def test_duplicate_and_invalid_identifier_rejected_by_sqlite(
        self,
        repository: SqliteAccountRepository,
        service: AccountService,
    ) -> None:
        service.create_account(AccountCreateDTO(identifier="duplicate@outlook.com"))

        with pytest.raises(AccountDuplicateError):
            service.create_account(AccountCreateDTO(identifier="DUPLICATE@outlook.com"))

        with pytest.raises(InvalidIdentifierError):
            service.create_account(AccountCreateDTO(identifier="   "))

        with pytest.raises(RecordNotFoundError):
            service.delete_account(999_999)

        assert len(repository.list_all()) == 1

        duplicate = service.get_by_identifier("  Duplicate@Outlook.com ")
        assert duplicate is not None
        assert duplicate.identifier == "duplicate@outlook.com"

    def test_bulk_delete_ignores_missing_ids_and_returns_deleted_count(
        self,
        repository: SqliteAccountRepository,
        service: AccountService,
    ) -> None:
        first = service.create_account(AccountCreateDTO(identifier="bulk.one@outlook.com"))
        second = service.create_account(AccountCreateDTO(identifier="bulk.two@outlook.com"))
        assert first.id is not None and second.id is not None

        deleted = service.delete_accounts_bulk([first.id, first.id, 999_999, 0, -1])

        assert deleted == 1
        assert repository.get_by_id(first.id) is None
        assert repository.get_by_id(second.id) is not None
        assert service.delete_accounts_bulk([]) == 0


@pytest.mark.integration
class TestAccountPasswordIntegration:
    """Verify durable password storage across the full token and auto-login lifecycle."""

    def test_create_password_token_update_and_clear_keeps_password(
        self,
        in_memory_db: sqlite3.Connection,
        repository: SqliteAccountRepository,
        service: AccountService,
        mock_secret_store: DevFallbackSecretStore,
    ) -> None:
        password = "Lifecycle!Password42"

        created = service.create_account(
            AccountCreateDTO(
                identifier="lifecycle.password@outlook.com",
                password=password,
            )
        )
        assert created.id is not None
        account_id = created.id
        password_blob = created.encrypted_password_blob
        assert password_blob is not None
        assert password.encode("utf-8") not in password_blob
        assert mock_secret_store.decrypt(password_blob) == password.encode("utf-8")

        cursor = in_memory_db.cursor()
        try:
            cursor.execute(
                "SELECT encrypted_password_blob, encrypted_secret_blob FROM accounts WHERE id = ?;",
                (account_id,),
            )
            created_row = cursor.fetchone()
        finally:
            cursor.close()
        assert created_row is not None
        assert bytes(created_row["encrypted_password_blob"]) == password_blob
        assert created_row["encrypted_secret_blob"] is None

        token = b"lifecycle-session-token"
        authenticated = service.update_auth_credentials(account_id, token)
        assert authenticated.auth_state == AuthState.AUTHENTICATED
        assert authenticated.encrypted_secret_blob is not None
        assert authenticated.encrypted_password_blob == password_blob

        cleared = service.clear_auth_credentials(account_id)

        assert cleared.auth_state == AuthState.NOT_AUTHENTICATED
        assert cleared.encrypted_secret_blob is None
        assert cleared.encrypted_password_blob == password_blob
        assert service.get_account_password(account_id) == password

        cursor = in_memory_db.cursor()
        try:
            cursor.execute(
                "SELECT encrypted_password_blob, encrypted_secret_blob, auth_state "
                "FROM accounts WHERE id = ?;",
                (account_id,),
            )
            cleared_row = cursor.fetchone()
        finally:
            cursor.close()
        assert cleared_row is not None
        assert bytes(cleared_row["encrypted_password_blob"]) == password_blob
        assert cleared_row["encrypted_secret_blob"] is None
        assert cleared_row["auth_state"] == AuthState.NOT_AUTHENTICATED.value

        assert service.delete_account(account_id) is True
        assert repository.get_by_id(account_id) is None

    def test_password_rotation_persists_new_ciphertext(
        self,
        in_memory_db: sqlite3.Connection,
        repository: SqliteAccountRepository,
        service: AccountService,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(
                identifier="rotate.password@outlook.com",
                password="Original!Password1",
            )
        )
        assert created.id is not None
        account_id = created.id
        original_blob = created.encrypted_password_blob
        assert original_blob is not None

        updated = service.update_account_password(account_id, "Rotated!Password2")

        assert updated.encrypted_password_blob is not None
        assert updated.encrypted_password_blob != original_blob
        assert service.get_account_password(account_id) == "Rotated!Password2"

        persisted = repository.get_by_id(account_id)
        assert persisted is not None
        assert persisted.encrypted_password_blob == updated.encrypted_password_blob

        cursor = in_memory_db.cursor()
        try:
            cursor.execute(
                "SELECT encrypted_password_blob FROM accounts WHERE id = ?;",
                (account_id,),
            )
            row = cursor.fetchone()
        finally:
            cursor.close()
        assert row is not None
        assert bytes(row["encrypted_password_blob"]) == updated.encrypted_password_blob

    def test_update_account_info_without_password_keeps_password(
        self,
        service: AccountService,
        repository: SqliteAccountRepository,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(
                identifier="metadata.only@outlook.com",
                password="Metadata!Password1",
            )
        )
        assert created.id is not None
        blob = created.encrypted_password_blob
        assert blob is not None

        updated = service.update_account_info(
            created.id,
            AccountUpdateDTO(display_name="Renamed", note="Edited", tags="EDITED"),
        )

        assert updated.encrypted_password_blob == blob
        assert service.get_account_password(created.id) == "Metadata!Password1"

        persisted = repository.get_by_id(created.id)
        assert persisted is not None
        assert persisted.display_name == "Renamed"
        assert persisted.encrypted_password_blob == blob

    def test_invalid_password_never_reaches_sqlite(
        self,
        in_memory_db: sqlite3.Connection,
        service: AccountService,
    ) -> None:
        with pytest.raises(InvalidPasswordError):
            service.create_account(
                AccountCreateDTO(
                    identifier="invalid.integration@outlook.com",
                    password="   ",
                )
            )

        count = in_memory_db.execute("SELECT COUNT(*) FROM accounts;").fetchone()[0]
        assert count == 0

    def test_bulk_import_one_thousand_accounts_with_passwords(
        self,
        temp_disk_db: sqlite3.Connection,
    ) -> None:
        repository = SqliteAccountRepository(temp_disk_db)
        secret_store = DevFallbackSecretStore(xor_key=0x5A)
        service = AccountService(repository=repository, secret_store=secret_store)
        batch = [
            AccountBatchItemDTO(
                identifier=f"imported.user{index:04d}@outlook.com",
                password=f"Imported!Password{index:04d}",
                display_name=f"Imported {index}",
                tags="IMPORTED",
            )
            for index in range(1000)
        ]

        started_at = time.perf_counter()
        inserted, duplicates, errors = service.import_accounts_bulk(batch)
        elapsed_ms = (time.perf_counter() - started_at) * 1000.0

        assert inserted == 1000
        assert duplicates == 0
        assert errors == []
        assert elapsed_ms < 5000.0, f"Bulk import took {elapsed_ms:.2f}ms"
        assert temp_disk_db.execute("SELECT COUNT(*) FROM accounts;").fetchone()[0] == 1000

        first = repository.get_by_identifier("imported.user0000@outlook.com")
        middle = repository.get_by_identifier("imported.user0500@outlook.com")
        last = repository.get_by_identifier("imported.user0999@outlook.com")
        assert first is not None and middle is not None and last is not None
        assert first.encrypted_password_blob is not None
        assert middle.encrypted_password_blob is not None
        assert last.encrypted_password_blob is not None
        assert b"Imported!Password0000" not in first.encrypted_password_blob
        assert b"Imported!Password0999" not in last.encrypted_password_blob
        assert service.get_account_password(first.id or 0) == "Imported!Password0000"
        assert service.get_account_password(middle.id or 0) == "Imported!Password0500"
        assert service.get_account_password(last.id or 0) == "Imported!Password0999"

    def test_bulk_import_reports_duplicates_and_validation_errors(
        self,
        service: AccountService,
        repository: SqliteAccountRepository,
    ) -> None:
        service.create_account(AccountCreateDTO(identifier="already.exists@outlook.com"))

        batch = [
            AccountBatchItemDTO(identifier="already.exists@outlook.com", password="Pass!1"),
            AccountBatchItemDTO(identifier="new.one@outlook.com", password="Pass!2"),
            AccountBatchItemDTO(identifier="NEW.ONE@outlook.com", password="Pass!3"),
            AccountBatchItemDTO(identifier="not-an-email", password="Pass!4"),
            AccountBatchItemDTO(identifier="bad.password@outlook.com", password=""),
        ]

        inserted, duplicates, errors = service.import_accounts_bulk(batch)

        assert inserted == 1
        assert duplicates == 2
        assert len(errors) == 2
        assert len(repository.list_all()) == 2
        new_account = repository.get_by_identifier("new.one@outlook.com")
        assert new_account is not None
        assert service.get_account_password(new_account.id or 0) == "Pass!2"

    def test_sqlite_file_never_contains_plaintext_password(
        self,
        temp_disk_db: sqlite3.Connection,
        temp_disk_db_path: Path,
    ) -> None:
        repository = SqliteAccountRepository(temp_disk_db)
        secret_store = DevFallbackSecretStore(xor_key=0x5A)
        service = AccountService(repository=repository, secret_store=secret_store)
        passwords = [
            "DiskAudit!FirstPassword",
            "DiskAudit!SecondPassword",
            "DiskAudit!ThirdPassword",
        ]

        for index, password in enumerate(passwords):
            service.create_account(
                AccountCreateDTO(
                    identifier=f"disk.audit{index}@outlook.com",
                    password=password,
                )
            )

        temp_disk_db.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        raw_bytes = temp_disk_db_path.read_bytes()

        for password in passwords:
            assert password.encode("utf-8") not in raw_bytes

        for index in range(len(passwords)):
            account = repository.get_by_identifier(f"disk.audit{index}@outlook.com")
            assert account is not None
            assert account.encrypted_password_blob is not None
            assert secret_store.decrypt(account.encrypted_password_blob) == passwords[index].encode(
                "utf-8"
            )

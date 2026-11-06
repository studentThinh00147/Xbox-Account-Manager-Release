"""Concurrency tests proving targeted updates do not overwrite synchronized balances."""

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest

from xbox_manager.core.dto import AccountCreateDTO, AccountUpdateDTO
from xbox_manager.core.entities import Account
from xbox_manager.core.value_objects import BalanceSource, SyncStatus
from xbox_manager.infrastructure.db.connection import create_connection
from xbox_manager.infrastructure.db.sqlite_account_repo import SqliteAccountRepository
from xbox_manager.infrastructure.security.dpapi_store import DevFallbackSecretStore
from xbox_manager.services.account_service import AccountService


def _balance_source() -> BalanceSource:
    return BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API


@pytest.mark.integration
def test_profile_update_waits_for_balance_write_and_preserves_it(
    temp_disk_db: sqlite3.Connection,
    temp_disk_db_path: Path,
    mock_secret_store: DevFallbackSecretStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = SqliteAccountRepository(temp_disk_db)
    service = AccountService(repository=repo, secret_store=mock_secret_store)
    created = service.create_account(
        AccountCreateDTO(
            identifier="deterministic.race@outlook.com",
            display_name="Original Name",
            note="Original Note",
        )
    )
    assert created.id is not None
    account_id = created.id

    balance_connection = create_connection(temp_disk_db_path)
    balance_repo = SqliteAccountRepository(balance_connection)
    read_completed = threading.Event()
    balance_written = threading.Event()
    original_get_by_id = repo.get_by_id

    def paused_get_by_id(requested_id: int) -> Account | None:
        account = original_get_by_id(requested_id)
        read_completed.set()
        if not balance_written.wait(timeout=5.0):
            raise AssertionError("balance worker did not finish in time")
        return account

    monkeypatch.setattr(repo, "get_by_id", paused_get_by_id)

    def update_balance() -> None:
        if not read_completed.wait(timeout=5.0):
            raise AssertionError("profile worker did not read the account in time")
        balance_repo.update_balance_and_status(
            account_id=account_id,
            amount=150.75,
            currency="USD",
            updated_at=datetime.now(UTC),
            source=_balance_source(),
            status=SyncStatus.SUCCESS,
        )
        balance_written.set()

    def update_profile() -> None:
        service.update_account_info(
            account_id,
            AccountUpdateDTO(display_name="Updated Name", note="New Note"),
        )

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            balance_future = executor.submit(update_balance)
            profile_future = executor.submit(update_profile)
            balance_future.result(timeout=10.0)
            profile_future.result(timeout=10.0)
    finally:
        balance_connection.close()

    final_account = service.get_account(account_id)

    assert final_account.display_name == "Updated Name"
    assert final_account.note == "New Note"
    assert final_account.balance_amount == 150.75
    assert final_account.balance_currency == "USD"
    assert final_account.last_sync_status == SyncStatus.SUCCESS
    assert final_account.balance_source == _balance_source()


@pytest.mark.integration
@pytest.mark.parametrize("round_index", range(5))
def test_concurrent_profile_and_balance_updates_keep_both_changes(
    temp_disk_db: sqlite3.Connection,
    temp_disk_db_path: Path,
    mock_secret_store: DevFallbackSecretStore,
    round_index: int,
) -> None:
    repo = SqliteAccountRepository(temp_disk_db)
    service = AccountService(repository=repo, secret_store=mock_secret_store)
    created = service.create_account(
        AccountCreateDTO(
            identifier=f"concurrent.race{round_index}@outlook.com",
            display_name="Before",
            note="Before",
        )
    )
    assert created.id is not None
    account_id = created.id

    balance_connection = create_connection(temp_disk_db_path)
    balance_repo = SqliteAccountRepository(balance_connection)
    barrier = threading.Barrier(2)

    def update_balance() -> None:
        barrier.wait(timeout=5.0)
        balance_repo.update_balance_and_status(
            account_id=account_id,
            amount=88.25,
            currency="EUR",
            updated_at=datetime.now(UTC),
            source=_balance_source(),
            status=SyncStatus.SUCCESS,
        )

    def update_profile() -> None:
        barrier.wait(timeout=5.0)
        service.update_account_info(
            account_id,
            AccountUpdateDTO(display_name="After", note="After", tags="CONCURRENT"),
        )

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            balance_future = executor.submit(update_balance)
            profile_future = executor.submit(update_profile)
            balance_future.result(timeout=10.0)
            profile_future.result(timeout=10.0)
    finally:
        balance_connection.close()

    final_account = service.get_account(account_id)

    assert final_account.display_name == "After"
    assert final_account.note == "After"
    assert final_account.tags == "CONCURRENT"
    assert final_account.balance_amount == 88.25
    assert final_account.balance_currency == "EUR"
    assert final_account.last_sync_status == SyncStatus.SUCCESS


@pytest.mark.integration
def test_password_and_auth_updates_preserve_concurrent_balance(
    temp_disk_db: sqlite3.Connection,
    temp_disk_db_path: Path,
    mock_secret_store: DevFallbackSecretStore,
) -> None:
    repo = SqliteAccountRepository(temp_disk_db)
    service = AccountService(repository=repo, secret_store=mock_secret_store)
    created = service.create_account(
        AccountCreateDTO(
            identifier="credential.race@outlook.com",
            password="Original!1",
        )
    )
    assert created.id is not None
    account_id = created.id

    balance_connection = create_connection(temp_disk_db_path)
    balance_repo = SqliteAccountRepository(balance_connection)

    try:
        balance_repo.update_balance_and_status(
            account_id=account_id,
            amount=42.5,
            currency="USD",
            updated_at=datetime.now(UTC),
            source=_balance_source(),
            status=SyncStatus.SUCCESS,
        )
        rotated = service.update_account_password(account_id, "Rotated!2")
        authenticated = service.update_auth_credentials(account_id, b"fresh-token")
        cleared = service.clear_auth_credentials(account_id)
    finally:
        balance_connection.close()

    assert rotated.balance_amount == 42.5
    assert authenticated.balance_amount == 42.5
    assert cleared.balance_amount == 42.5
    assert cleared.balance_currency == "USD"
    assert cleared.encrypted_secret_blob is None
    assert service.get_account_password(account_id) == "Rotated!2"

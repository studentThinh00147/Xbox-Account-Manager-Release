"""SQLite integration coverage for balance check persistence."""

import asyncio

from xbox_manager.core.entities import Account
from xbox_manager.core.exceptions import AccessDeniedError, AuthenticationError
from xbox_manager.core.value_objects import AuthState, BalanceSource, BatchStatus, SyncStatus
from xbox_manager.infrastructure.db.sqlite_account_repo import SqliteAccountRepository
from xbox_manager.services.balance_check_service import BalanceCheckService


class StubBalanceSource:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    async def fetch_balance(
        self, account: Account
    ) -> tuple[float | None, str | None, BalanceSource]:
        if self.error is not None:
            raise self.error
        account.country = "TR"
        account.display_name = "Xbox Player"
        return 10.75, "TRY", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API


def test_single_check_persists_balance_and_enrichment(in_memory_db) -> None:
    repository = SqliteAccountRepository(in_memory_db)
    account = repository.create(Account(identifier="check@example.com"))
    service = BalanceCheckService(repository, StubBalanceSource())

    result = asyncio.run(service.check_account(account.id))
    persisted = repository.get_by_id(account.id)

    assert result.last_sync_status == SyncStatus.SUCCESS
    assert persisted is not None
    assert persisted.balance_amount == 10.75
    assert persisted.balance_currency == "TRY"
    assert persisted.country == "TR"
    assert persisted.display_name == "Xbox Player"


def test_batch_check_marks_auth_failure_and_keeps_old_balance(in_memory_db) -> None:
    repository = SqliteAccountRepository(in_memory_db)
    account = repository.create(
        Account(
            identifier="expired@example.com",
            balance_amount=5.0,
            balance_currency="USD",
            auth_state=AuthState.AUTHENTICATED,
        )
    )
    service = BalanceCheckService(repository, StubBalanceSource(AuthenticationError("expired")))

    results = asyncio.run(service.check_accounts([account.id]))
    persisted = repository.get_by_id(account.id)

    assert results[0].auth_state == AuthState.NEEDS_REAUTH
    assert persisted is not None
    assert persisted.balance_amount == 5.0
    assert persisted.balance_currency == "USD"
    assert persisted.last_sync_status == SyncStatus.FAILED
    batch = repository.list_sync_batches(limit=1)[0]
    assert batch.total_accounts == 1
    assert batch.failed_count == 1
    assert batch.status == BatchStatus.FAILED
    errors = repository.get_recent_errors(batch.id)
    assert len(errors) == 1
    assert errors[0].account_id == account.id
    assert errors[0].error_code == "AuthenticationError"


def test_access_denial_does_not_require_reauth(in_memory_db) -> None:
    repository = SqliteAccountRepository(in_memory_db)
    account = repository.create(
        Account(
            identifier="challenge@example.com",
            balance_amount=5.0,
            balance_currency="USD",
            auth_state=AuthState.AUTHENTICATED,
        )
    )
    service = BalanceCheckService(repository, StubBalanceSource(AccessDeniedError("challenge")))

    results = asyncio.run(service.check_accounts([account.id]))
    persisted = repository.get_by_id(account.id)

    assert results[0].auth_state == AuthState.AUTHENTICATED
    assert persisted is not None
    assert persisted.balance_amount == 5.0
    assert persisted.last_sync_status == SyncStatus.FAILED


def test_batch_check_records_partial_success(in_memory_db) -> None:
    repository = SqliteAccountRepository(in_memory_db)
    first = repository.create(Account(identifier="good@example.com"))
    second = repository.create(Account(identifier="bad@example.com"))

    class MixedBalanceSource:
        async def fetch_balance(self, account: Account):
            if account.id == second.id:
                raise AuthenticationError("expired")
            return 8.5, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API

    service = BalanceCheckService(repository, MixedBalanceSource())

    results = asyncio.run(service.check_accounts([first.id, second.id]))
    batch = repository.list_sync_batches(limit=1)[0]

    assert len(results) == 2
    assert batch.success_count == 1
    assert batch.failed_count == 1
    assert batch.status == BatchStatus.PARTIAL_SUCCESS
    assert len(repository.get_recent_errors(batch.id)) == 1


def test_large_batch_persists_results_through_single_flush_per_chunk(in_memory_db) -> None:
    repository = SqliteAccountRepository(in_memory_db)
    accounts = [
        repository.create(Account(identifier=f"bulk{index}@example.com")) for index in range(6)
    ]
    service = BalanceCheckService(repository, StubBalanceSource(), chunk_size=3)

    results = asyncio.run(service.check_accounts([account.id for account in accounts]))
    batch = repository.list_sync_batches(limit=1)[0]

    assert len(results) == 6
    assert batch.total_accounts == 6
    assert batch.success_count == 6
    assert batch.failed_count == 0
    assert batch.status == BatchStatus.COMPLETED
    assert all(repository.get_by_id(account.id).balance_amount == 10.75 for account in accounts)

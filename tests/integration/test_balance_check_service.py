"""SQLite integration coverage for balance check persistence."""

import asyncio

from xbox_manager.core.entities import Account
from xbox_manager.core.exceptions import AccessDeniedError, AuthenticationError
from xbox_manager.core.value_objects import AuthState, BalanceSource, SyncStatus
from xbox_manager.infrastructure.db.sqlite_account_repo import SqliteAccountRepository
from xbox_manager.services.balance_check_service import BalanceCheckService


class StubBalanceSource:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.slow_semaphore = None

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

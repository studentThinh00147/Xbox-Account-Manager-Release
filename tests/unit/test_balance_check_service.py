"""Unit tests for bounded balance check orchestration."""

import asyncio

import pytest

from xbox_manager.core.circuit_breaker import AccountCircuitBreaker
from xbox_manager.core.entities import Account, SyncAccountError, SyncBatch
from xbox_manager.core.exceptions import (
    AccessDeniedError,
    AuthenticationError,
    BalanceApiUnavailableError,
    RateLimitedError,
    RecordNotFoundError,
)
from xbox_manager.core.value_objects import (
    AuthState,
    BalanceSource,
    BatchStatus,
    SyncStatus,
    TriggerType,
)
from xbox_manager.services.balance_check_service import BalanceCheckService


class MemoryRepository:
    def __init__(self, accounts: list[Account]) -> None:
        self.accounts = {account.id: account for account in accounts}
        self.updates: list[Account] = []
        self.persisted_statuses: list[SyncStatus] = []
        self.bulk_update_sizes: list[int] = []
        self.batches: list[SyncBatch] = []
        self.sync_errors: list[SyncAccountError] = []

    def get_by_id(self, account_id: int) -> Account | None:
        return self.accounts.get(account_id)

    def get_by_identifier(self, identifier: str) -> Account | None:
        norm = identifier.strip().lower()
        for account in self.accounts.values():
            if account.identifier == norm:
                return account
        return None

    def update(self, account: Account) -> Account:
        self.accounts[account.id] = account
        self.updates.append(account)
        self.persisted_statuses.append(account.last_sync_status)
        return account

    def update_many(self, accounts: list[Account]) -> None:
        self.bulk_update_sizes.append(len(accounts))
        for account in accounts:
            self.update(account)

    def create_sync_batch(self, batch: SyncBatch) -> SyncBatch:
        batch.id = len(self.batches) + 1
        self.batches.append(batch)
        return batch

    def update_sync_batch(self, batch: SyncBatch) -> None:
        self.batches[batch.id - 1] = batch

    def record_sync_errors_bulk(self, errors: list[SyncAccountError]) -> None:
        self.sync_errors.extend(errors)


class MockBalanceSource:
    def __init__(
        self,
        result: tuple[float | None, str | None, BalanceSource],
        session_blob: bytes | None = None,
    ) -> None:
        self.result = result
        self.session_blob = session_blob
        self.error: Exception | None = None
        self.active = 0
        self.maximum_active = 0
        self.calls = 0

    async def fetch_balance(
        self, account: Account
    ) -> tuple[float | None, str | None, BalanceSource]:
        self.calls += 1
        self.active += 1
        self.maximum_active = max(self.maximum_active, self.active)
        await asyncio.sleep(0)
        self.active -= 1
        if self.error is not None:
            raise self.error
        account.country = "us"
        account.display_name = "Player"
        if self.session_blob is not None:
            account.encrypted_secret_blob = self.session_blob
        return self.result


class RecordingOrderHistory:
    """Order-history use case double capturing in-memory account hand-off."""

    def __init__(self, error: Exception | None = None, delay: float = 0.0) -> None:
        self.error = error
        self.delay = delay
        self.accounts: list[Account] = []
        self.active = 0
        self.maximum_active = 0

    def get_order_history(self, _account_id: int) -> list[object]:
        return []

    async def sync_order_history(self, _account_id: int) -> list[object]:
        raise AssertionError("balance checks must use the in-memory account overload")

    async def sync_order_history_for_account(self, account: Account) -> list[object]:
        self.accounts.append(account)
        self.active += 1
        self.maximum_active = max(self.maximum_active, self.active)
        try:
            if self.delay:
                await asyncio.sleep(self.delay)
            if self.error is not None:
                raise self.error
            return []
        finally:
            self.active -= 1


def make_account(account_id: int = 1) -> Account:
    return Account(
        id=account_id,
        identifier=f"player{account_id}@example.com",
        balance_amount=14.25,
        balance_currency="USD",
        last_sync_status=SyncStatus.SUCCESS,
    )


def test_success_updates_balance_and_profile_fields() -> None:
    account = make_account()
    repository = MemoryRepository([account])
    source = MockBalanceSource((22.5, "eur", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API))
    service = BalanceCheckService(repository, source)

    result = asyncio.run(service.check_account(1))

    assert result.balance_amount == 22.5
    assert result.balance_currency == "eur"
    assert result.country == "US"
    assert result.display_name == "Player"
    assert result.last_sync_status == SyncStatus.SUCCESS
    assert len(repository.updates) == 2


@pytest.mark.parametrize(
    ("error", "expected_auth_state"),
    [
        (AuthenticationError("expired"), AuthState.NEEDS_REAUTH),
        (BalanceApiUnavailableError("offline"), AuthState.NOT_AUTHENTICATED),
        (AccessDeniedError("challenge"), AuthState.NOT_AUTHENTICATED),
        (RateLimitedError("throttled"), AuthState.NOT_AUTHENTICATED),
    ],
)
def test_failures_preserve_balance_and_set_failed_status(
    error: Exception, expected_auth_state: AuthState
) -> None:
    account = make_account()
    repository = MemoryRepository([account])
    source = MockBalanceSource((None, None, BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API))
    source.error = error
    service = BalanceCheckService(repository, source)

    result = asyncio.run(service.check_account(1))

    assert result.balance_amount == 14.25
    assert result.balance_currency == "USD"
    assert result.last_sync_status == SyncStatus.FAILED
    assert result.auth_state == expected_auth_state


def test_success_hands_authenticated_account_to_order_history() -> None:
    account = make_account()
    repository = MemoryRepository([account])
    source = MockBalanceSource(
        (22.5, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API),
        session_blob=b"fresh-session",
    )
    orders = RecordingOrderHistory()
    service = BalanceCheckService(repository, source, order_history_service=orders)

    result = asyncio.run(service.check_account(1))

    assert result.last_sync_status == SyncStatus.SUCCESS
    assert orders.accounts == [result]
    assert orders.accounts[0].encrypted_secret_blob == b"fresh-session"
    assert repository.get_by_id(1).encrypted_secret_blob == b"fresh-session"


def test_order_history_failure_does_not_fail_the_balance_check() -> None:
    account = make_account()
    repository = MemoryRepository([account])
    source = MockBalanceSource((22.5, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API))
    orders = RecordingOrderHistory(error=RuntimeError("order API down"))
    service = BalanceCheckService(repository, source, order_history_service=orders)

    result = asyncio.run(service.check_account(1))

    assert result.last_sync_status == SyncStatus.SUCCESS
    assert result.balance_amount == 22.5
    assert len(orders.accounts) == 1


def test_order_history_sync_is_bounded_by_order_concurrency() -> None:
    accounts = [make_account(index) for index in range(1, 13)]
    repository = MemoryRepository(accounts)
    source = MockBalanceSource((10.0, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API))
    orders = RecordingOrderHistory(delay=0.01)
    service = BalanceCheckService(
        repository,
        source,
        fast_concurrency=10,
        order_history_service=orders,
        order_concurrency=3,
    )

    results = asyncio.run(service.check_accounts([account.id for account in accounts]))

    assert len(results) == 12
    assert len(orders.accounts) == 12
    assert orders.maximum_active <= 3
    assert orders.maximum_active >= 2


def test_failed_balance_check_does_not_request_order_history() -> None:
    account = make_account()
    repository = MemoryRepository([account])
    source = MockBalanceSource((None, None, BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API))
    source.error = AuthenticationError("expired")
    orders = RecordingOrderHistory()
    service = BalanceCheckService(repository, source, order_history_service=orders)

    result = asyncio.run(service.check_account(1))

    assert result.last_sync_status == SyncStatus.FAILED
    assert orders.accounts == []


def test_check_accounts_deduplicates_ids_and_limits_fast_tasks() -> None:
    accounts = [make_account(index) for index in range(1, 16)]
    repository = MemoryRepository(accounts)
    source = MockBalanceSource((1.0, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API))
    service = BalanceCheckService(repository, source, fast_concurrency=2)

    results = asyncio.run(service.check_accounts([account.id for account in accounts] * 2))

    assert len(results) == len(accounts)
    assert source.maximum_active <= 2


def test_repeated_failures_open_account_circuit_breaker() -> None:
    account = make_account()
    repository = MemoryRepository([account])
    source = MockBalanceSource((None, None, BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API))
    source.error = AuthenticationError("expired")
    breaker = AccountCircuitBreaker(failure_threshold=2, cooldown_seconds=60)
    service = BalanceCheckService(repository, source, circuit_breaker=breaker)

    asyncio.run(service.check_account(1))
    asyncio.run(service.check_account(1))
    result = asyncio.run(service.check_account(1))

    assert source.calls == 2
    assert breaker.is_open(account.identifier) is True
    assert result.last_sync_status == SyncStatus.FAILED


def test_success_resets_account_circuit_breaker() -> None:
    account = make_account()
    repository = MemoryRepository([account])
    source = MockBalanceSource((None, None, BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API))
    source.error = AuthenticationError("expired")
    breaker = AccountCircuitBreaker(failure_threshold=2, cooldown_seconds=60)
    service = BalanceCheckService(repository, source, circuit_breaker=breaker)

    asyncio.run(service.check_account(1))
    source.error = None
    source.result = (5.0, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API)
    asyncio.run(service.check_account(1))
    source.error = AuthenticationError("expired")
    asyncio.run(service.check_account(1))

    assert breaker.is_open(account.identifier) is False
    assert breaker.failure_count(account.identifier) == 1


def test_check_account_by_identifier_success_and_not_found() -> None:
    account = make_account(42)
    repository = MemoryRepository([account])
    source = MockBalanceSource((19.99, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API))
    service = BalanceCheckService(repository, source)

    result = asyncio.run(service.check_account_by_identifier("player42@example.com"))
    assert result.balance_amount == 19.99
    assert result.last_sync_status == SyncStatus.SUCCESS

    with pytest.raises(RecordNotFoundError):
        asyncio.run(service.check_account_by_identifier("missing@example.com"))


def test_single_check_hybrid_write_immediate() -> None:
    account = make_account(10)
    repository = MemoryRepository([account])
    states_observed: list[SyncStatus] = []

    class StateTrackingSource:
        async def fetch_balance(
            self, acc: Account
        ) -> tuple[float | None, str | None, BalanceSource]:
            persisted = repository.get_by_id(acc.id)
            if persisted is not None:
                states_observed.append(persisted.last_sync_status)
            return (50.0, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API)

    service = BalanceCheckService(repository, StateTrackingSource())
    result = asyncio.run(service.check_account(10))

    assert states_observed == [SyncStatus.SYNCING]
    assert result.last_sync_status == SyncStatus.SUCCESS
    assert repository.get_by_id(10).last_sync_status == SyncStatus.SUCCESS


def test_bulk_check_buffers_and_flushes_remainder() -> None:
    accounts = [make_account(index) for index in range(1, 6)]
    repository = MemoryRepository(accounts)
    source = MockBalanceSource((10.0, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API))
    service = BalanceCheckService(repository, source, chunk_size=2)

    results = asyncio.run(service.check_accounts([account.id for account in accounts]))

    assert len(results) == 5
    assert len(repository.updates) == 5
    assert repository.persisted_statuses == [SyncStatus.SUCCESS] * 5
    assert repository.batches[0].trigger_type == TriggerType.MANUAL_SELECTED
    assert repository.batches[0].status == BatchStatus.COMPLETED
    assert repository.batches[0].success_count == 5
    for account in accounts:
        assert repository.get_by_id(account.id).balance_amount == 10.0


def test_bulk_check_flushes_remainder_on_partial_failure() -> None:
    accounts = [make_account(index) for index in range(1, 4)]
    repository = MemoryRepository(accounts)

    class AbortingSource:
        def __init__(self) -> None:
            self.call_count = 0

        async def fetch_balance(
            self, acc: Account
        ) -> tuple[float | None, str | None, BalanceSource]:
            self.call_count += 1
            if acc.id == 3:
                raise RuntimeError("Abort execution")
            return (99.0, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API)

    service = BalanceCheckService(repository, AbortingSource(), chunk_size=50)

    results = asyncio.run(service.check_accounts([account.id for account in accounts]))

    assert len(results) == 3
    assert repository.get_by_id(1).balance_amount == 99.0
    assert repository.get_by_id(2).balance_amount == 99.0
    assert repository.get_by_id(3).last_sync_status == SyncStatus.FAILED
    assert repository.batches[0].status == BatchStatus.PARTIAL_SUCCESS
    assert repository.batches[0].success_count == 2
    assert repository.batches[0].failed_count == 1
    assert len(repository.sync_errors) == 1
    assert repository.sync_errors[0].account_id == 3


def test_large_batch_uses_chunk_flush_without_persisting_syncing_state() -> None:
    accounts = [make_account(index) for index in range(1, 7)]
    repository = MemoryRepository(accounts)
    source = MockBalanceSource((10.0, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API))
    service = BalanceCheckService(repository, source, chunk_size=2)

    results = asyncio.run(service.check_accounts([account.id for account in accounts]))

    assert len(results) == 6
    assert len(repository.updates) == 6
    assert all(account.last_sync_status == SyncStatus.SUCCESS for account in repository.updates)
    assert repository.batches[0].total_accounts == 6
    assert repository.bulk_update_sizes == [2, 2, 2]


def test_large_batch_flushes_after_timeout() -> None:
    accounts = [make_account(index) for index in range(1, 7)]
    repository = MemoryRepository(accounts)

    class SlowBalanceSource:
        async def fetch_balance(self, _: Account) -> tuple[float | None, str | None, BalanceSource]:
            await asyncio.sleep(0.03)
            return 2.0, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API

    service = BalanceCheckService(
        repository,
        SlowBalanceSource(),
        fast_concurrency=1,
        chunk_size=50,
        flush_interval_seconds=0.01,
    )

    results = asyncio.run(service.check_accounts([account.id for account in accounts]))

    assert len(results) == 6
    assert len(repository.updates) == 6
    assert sum(repository.bulk_update_sizes) == 6

"""Unit tests for OrderHistoryService use cases."""

import asyncio
from datetime import UTC, datetime

import pytest

from xbox_manager.core.dto import OrderTransactionDTO
from xbox_manager.core.entities import Account
from xbox_manager.core.exceptions import RecordNotFoundError
from xbox_manager.core.value_objects import OrderState
from xbox_manager.services.order_history_service import OrderHistoryService


def _order(order_id: str, amount: float = 19.99) -> OrderTransactionDTO:
    return OrderTransactionDTO(
        order_id=order_id,
        ordered_date=datetime(2026, 9, 29, 11, 20, 0, tzinfo=UTC),
        description="2000 Robux",
        amount=amount,
        currency="USD",
        order_state=OrderState.PURCHASED,
    )


class FakeOrderRepository:
    def __init__(self, orders: list[OrderTransactionDTO] | None = None) -> None:
        self.orders = list(orders or [])
        self.save_calls: list[tuple[int, list[OrderTransactionDTO]]] = []
        self.requested_ids: list[int] = []

    def get_order_history(self, account_id: int) -> list[OrderTransactionDTO]:
        self.requested_ids.append(account_id)
        return list(self.orders)

    def save_order_history(self, account_id: int, orders: list[OrderTransactionDTO]) -> int:
        self.save_calls.append((account_id, list(orders)))
        self.orders = list(orders)
        return len(orders)


class FakeAccountReader:
    def __init__(self, account: Account | None) -> None:
        self.account = account
        self.requested_ids: list[int] = []

    def get_by_id(self, account_id: int) -> Account | None:
        self.requested_ids.append(account_id)
        return self.account


class FakeOrderSource:
    def __init__(
        self,
        orders: list[OrderTransactionDTO],
        error: Exception | None = None,
    ) -> None:
        self.orders = orders
        self.error = error
        self.fetched_accounts: list[Account] = []

    async def fetch_order_history(self, account: Account) -> list[OrderTransactionDTO]:
        self.fetched_accounts.append(account)
        if self.error is not None:
            raise self.error
        return self.orders


def _service(
    repo: FakeOrderRepository,
    account: Account | None,
    source: FakeOrderSource,
) -> OrderHistoryService:
    return OrderHistoryService(repo, FakeAccountReader(account), source)


def test_get_order_history_returns_persisted_orders() -> None:
    orders = [_order("order-1"), _order("order-2", amount=4.99)]
    repo = FakeOrderRepository(orders)
    service = _service(repo, Account(identifier="player@outlook.com", id=1), FakeOrderSource([]))

    assert service.get_order_history(1) == orders


def test_save_order_history_delegates_to_repository() -> None:
    orders = [_order("order-1")]
    repo = FakeOrderRepository()
    service = _service(repo, Account(identifier="player@outlook.com", id=1), FakeOrderSource([]))

    saved = service.save_order_history(1, orders)

    assert saved == 1
    assert repo.save_calls == [(1, orders)]
    assert repo.get_order_history(1) == orders


def test_sync_order_history_persists_and_returns_upstream_orders() -> None:
    account = Account(identifier="player@outlook.com", id=5)
    orders = [_order("order-1"), _order("order-2", amount=9.99)]
    repo = FakeOrderRepository()
    source = FakeOrderSource(orders)
    service = _service(repo, account, source)

    result = asyncio.run(service.sync_order_history(5))

    assert result == orders
    assert source.fetched_accounts == [account]
    assert repo.save_calls == [(5, orders)]


def test_sync_order_history_skips_persistence_when_upstream_is_empty() -> None:
    repo = FakeOrderRepository()
    source = FakeOrderSource([])
    service = _service(repo, Account(identifier="player@outlook.com", id=5), source)

    result = asyncio.run(service.sync_order_history(5))

    assert result == []
    assert repo.save_calls == []


def test_sync_order_history_raises_when_account_is_missing() -> None:
    repo = FakeOrderRepository()
    source = FakeOrderSource([_order("order-1")])
    service = _service(repo, None, source)

    with pytest.raises(RecordNotFoundError, match=r"Account with id 99 not found\."):
        asyncio.run(service.sync_order_history(99))

    assert source.fetched_accounts == []
    assert repo.save_calls == []


def test_sync_order_history_for_account_uses_in_memory_session_without_lookup() -> None:
    """The authenticated account must be used directly to avoid a second login."""
    account = Account(
        identifier="player@outlook.com",
        id=7,
        encrypted_secret_blob=b"fresh-session",
    )
    orders = [_order("order-1")]
    repo = FakeOrderRepository()
    source = FakeOrderSource(orders)
    reader = FakeAccountReader(Account(identifier="stale@outlook.com", id=7))
    service = OrderHistoryService(repo, reader, source)

    result = asyncio.run(service.sync_order_history_for_account(account))

    assert result == orders
    assert source.fetched_accounts == [account]
    assert source.fetched_accounts[0].encrypted_secret_blob == b"fresh-session"
    assert reader.requested_ids == []
    assert repo.save_calls == [(7, orders)]


def test_sync_order_history_for_account_without_id_skips_upstream() -> None:
    account = Account(identifier="unsaved@outlook.com")
    repo = FakeOrderRepository()
    source = FakeOrderSource([_order("order-1")])
    service = _service(repo, account, source)

    result = asyncio.run(service.sync_order_history_for_account(account))

    assert result == []
    assert source.fetched_accounts == []
    assert repo.save_calls == []


def test_sync_order_history_propagates_upstream_errors_without_saving() -> None:
    repo = FakeOrderRepository()
    source = FakeOrderSource([_order("order-1")], error=RuntimeError("upstream down"))
    service = _service(repo, Account(identifier="player@outlook.com", id=5), source)

    with pytest.raises(RuntimeError, match="upstream down"):
        asyncio.run(service.sync_order_history(5))

    assert repo.save_calls == []

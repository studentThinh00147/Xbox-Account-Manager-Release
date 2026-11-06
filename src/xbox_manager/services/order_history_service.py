"""Use cases for querying and synchronizing account order transaction history."""

from xbox_manager.core.dto import OrderTransactionDTO
from xbox_manager.core.exceptions import RecordNotFoundError
from xbox_manager.core.protocols import (
    AccountLookupProtocol,
    OrderHistoryRepositoryProtocol,
    OrderHistorySourceProtocol,
)


class OrderHistoryService:
    """Coordinate order transaction persistence, caching, and upstream synchronization."""

    def __init__(
        self,
        repository: OrderHistoryRepositoryProtocol,
        account_reader: AccountLookupProtocol,
        order_source: OrderHistorySourceProtocol,
    ) -> None:
        self._repo = repository
        self._account_reader = account_reader
        self._order_source = order_source

    def get_order_history(self, account_id: int) -> list[OrderTransactionDTO]:
        """Query persisted order history for an account."""
        return self._repo.get_order_history(account_id)

    def save_order_history(self, account_id: int, orders: list[OrderTransactionDTO]) -> int:
        """Persist order transaction history for an account."""
        return self._repo.save_order_history(account_id, orders)

    async def sync_order_history(self, account_id: int) -> list[OrderTransactionDTO]:
        """Fetch transactions from upstream provider, persist them, and return results."""
        account = self._account_reader.get_by_id(account_id)
        if account is None:
            raise RecordNotFoundError(f"Account with id {account_id} not found.")
        orders = await self._order_source.fetch_order_history(account)
        if orders:
            self._repo.save_order_history(account_id, orders)
        return orders

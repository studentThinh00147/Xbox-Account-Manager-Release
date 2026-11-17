"""Use cases for querying and synchronizing account order transaction history."""

from xbox_manager.core.dto import OrderTransactionDTO
from xbox_manager.core.entities import Account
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
        """Load an account and synchronize its order history from upstream."""
        account = self._account_reader.get_by_id(account_id)
        if account is None:
            raise RecordNotFoundError(f"Account with id {account_id} not found.")
        return await self.sync_order_history_for_account(account)

    async def sync_order_history_for_account(self, account: Account) -> list[OrderTransactionDTO]:
        """Synchronize orders using the caller's in-memory account session.

        Passing the already-authenticated account avoids re-reading a stale row
        from the database and therefore prevents a second full login / OTP
        challenge after a successful balance check.
        """
        if account.id is None:
            return []
        orders = await self._order_source.fetch_order_history(account)
        if orders:
            self._repo.save_order_history(account.id, orders)
        return orders

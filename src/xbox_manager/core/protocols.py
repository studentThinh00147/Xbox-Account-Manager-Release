"""Core Domain Protocols (Ports & Interfaces).

Pure Python with zero external framework dependencies.
Uses typing.Protocol and @runtime_checkable for dependency inversion.
"""

from datetime import datetime
from typing import Protocol, runtime_checkable

from xbox_manager.core.entities import (
    Account,
    AccountBalanceUpdateDTO,
    SyncAccountError,
    SyncBatch,
)
from xbox_manager.core.value_objects import BalanceSource, SyncStatus


@runtime_checkable
class AccountRepositoryProtocol(Protocol):
    """Repository port for Account, SyncBatch, and SyncAccountError persistence."""

    def get_by_id(self, account_id: int) -> Account | None:
        """Fetch an account by primary ID."""
        ...

    def get_by_identifier(self, identifier: str) -> Account | None:
        """Fetch an account by normalized identifier (case-insensitive email)."""
        ...

    def list_all(self) -> list[Account]:
        """Fetch all accounts ordered by ID."""
        ...

    def create(self, account: Account) -> Account:
        """Persist a new account. Raises AccountDuplicateError if identifier exists."""
        ...

    def update(self, account: Account) -> Account:
        """Update mutable details of an existing account."""
        ...

    def delete(self, account_id: int) -> bool:
        """Delete an account by ID with cascading deletion of related errors."""
        ...

    def delete_bulk(self, account_ids: list[int]) -> int:
        """Delete multiple accounts by IDs with cascading deletion of related errors."""
        ...

    def update_balance_and_status(
        self,
        account_id: int,
        amount: float | None,
        currency: str | None,
        updated_at: datetime | None,
        source: BalanceSource | None,
        status: SyncStatus,
    ) -> None:
        """Update balance and sync status for a single account."""
        ...

    def batch_update_balances(self, updates: list[AccountBalanceUpdateDTO]) -> None:
        """Batch update balance and sync status in a single transaction."""
        ...

    def create_sync_batch(self, batch: SyncBatch) -> SyncBatch:
        """Create a new sync batch record in RUNNING status."""
        ...

    def update_sync_batch(self, batch: SyncBatch) -> None:
        """Update summary metrics and completion status of a sync batch."""
        ...

    def get_sync_batch(self, batch_id: int) -> SyncBatch | None:
        """Fetch a sync batch by primary ID."""
        ...

    def list_sync_batches(self, limit: int = 50) -> list[SyncBatch]:
        """Fetch recent sync batches ordered by started_at DESC."""
        ...

    def record_sync_error(self, error: SyncAccountError) -> None:
        """Record an error occurred for an account during a sync batch."""
        ...

    def record_sync_errors_bulk(self, errors: list[SyncAccountError]) -> None:
        """Batch record errors occurred during a sync batch."""
        ...

    def get_recent_errors(self, batch_id: int) -> list[SyncAccountError]:
        """Retrieve all account errors associated with a specific sync batch."""
        ...

    def prune_old_batches(self, days: int = 60) -> int:
        """Delete sync batches older than specified days and cascade errors."""
        ...


@runtime_checkable
class SecretStoreProtocol(Protocol):
    """Port for encrypting and decrypting sensitive credentials."""

    def encrypt(self, plaintext: bytes) -> bytes:
        """Encrypt plaintext bytes into ciphertext blob."""
        ...

    def decrypt(self, ciphertext: bytes) -> bytes:
        """Decrypt ciphertext blob back into plaintext bytes."""
        ...

    def is_available(self) -> bool:
        """Check if encryption backend is operational on the current platform."""
        ...


@runtime_checkable
class BalanceSourceProtocol(Protocol):
    """Port for retrieving balance information from an external provider."""

    async def fetch_balance(
        self, account: Account
    ) -> tuple[float | None, str | None, BalanceSource]:
        """Retrieve balance amount, 3-char currency, and source for account."""
        ...

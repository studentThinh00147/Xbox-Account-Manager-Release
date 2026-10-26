"""Coordinate manual balance checks for individual and multiple accounts."""

import asyncio
from datetime import UTC, datetime
from typing import Protocol

from xbox_manager.core.entities import Account
from xbox_manager.core.exceptions import (
    AccessDeniedError,
    AuthenticationError,
    BalanceApiUnavailableError,
    RateLimitedError,
    RecordNotFoundError,
)
from xbox_manager.core.protocols import AccountRepositoryProtocol, BalanceSourceProtocol
from xbox_manager.core.value_objects import AuthState, SyncStatus
from xbox_manager.infrastructure.microsoft.circuit_breaker import AccountCircuitBreaker


class ConcurrentBalanceSourceProtocol(BalanceSourceProtocol, Protocol):
    slow_semaphore: asyncio.Semaphore | None


class BalanceCheckService:
    """Run bounded balance checks and persist each account result."""

    def __init__(
        self,
        repository: AccountRepositoryProtocol,
        balance_source: ConcurrentBalanceSourceProtocol,
        fast_concurrency: int = 10,
        slow_concurrency: int = 3,
        circuit_breaker: AccountCircuitBreaker | None = None,
        chunk_size: int = 25,
    ) -> None:
        self._repo = repository
        self._balance_source = balance_source
        self._fast_semaphore = asyncio.Semaphore(max(1, fast_concurrency))
        self._slow_semaphore = asyncio.Semaphore(max(1, slow_concurrency))
        self._balance_source.slow_semaphore = self._slow_semaphore
        self._circuit_breaker = circuit_breaker or AccountCircuitBreaker()
        self._chunk_size = max(1, chunk_size)

    def _flush_buffer(self, buffer: list[Account]) -> None:
        if not buffer:
            return
        for account in buffer:
            self._repo.update(account)
        buffer.clear()

    def _record_failure(self, account: Account, write_through: bool = True) -> Account:
        self._circuit_breaker.record_failure(account.identifier)
        account.last_sync_status = SyncStatus.FAILED
        if write_through:
            self._repo.update(account)
        return account

    async def _execute_check(self, account_id: int, write_through: bool = True) -> Account:
        account = self._repo.get_by_id(account_id)
        if account is None:
            raise RecordNotFoundError(f"Account with id {account_id} not found.")
        if self._circuit_breaker.is_open(account.identifier):
            account.last_sync_status = SyncStatus.FAILED
            if write_through:
                self._repo.update(account)
            return account
        account.last_sync_status = SyncStatus.SYNCING
        if write_through:
            self._repo.update(account)
        async with self._fast_semaphore:
            try:
                amount, currency, source = await self._balance_source.fetch_balance(account)
            except AccessDeniedError:
                return self._record_failure(account, write_through=write_through)
            except AuthenticationError:
                account.auth_state = AuthState.NEEDS_REAUTH
                return self._record_failure(account, write_through=write_through)
            except (BalanceApiUnavailableError, RateLimitedError, OSError, TimeoutError):
                return self._record_failure(account, write_through=write_through)
            except Exception:
                return self._record_failure(account, write_through=write_through)
            self._circuit_breaker.record_success(account.identifier)
        account.balance_amount = amount
        account.balance_currency = currency
        if account.country is not None:
            normalized_country = account.country.strip().upper()
            account.country = (
                normalized_country
                if len(normalized_country) == 2 and normalized_country.isalpha()
                else None
            )
        account.balance_updated_at = datetime.now(UTC)
        account.balance_source = source
        account.last_sync_status = SyncStatus.SUCCESS
        if write_through:
            self._repo.update(account)
        return account

    async def check_account(self, account_id: int) -> Account:
        return await self._execute_check(account_id, write_through=True)

    async def check_accounts(
        self, account_ids: list[int], chunk_size: int | None = None
    ) -> list[Account]:
        unique_ids = list(dict.fromkeys(account_ids))
        if not unique_ids:
            return []
        effective_chunk_size = max(1, chunk_size if chunk_size is not None else self._chunk_size)
        buffer: list[Account] = []
        results_by_id: dict[int, Account] = {}
        tasks = [
            asyncio.create_task(self._execute_check(account_id, write_through=False))
            for account_id in unique_ids
        ]
        try:
            for future in asyncio.as_completed(tasks):
                account = await future
                if account.id is not None:
                    results_by_id[account.id] = account
                buffer.append(account)
                if len(buffer) >= effective_chunk_size:
                    self._flush_buffer(buffer)
        finally:
            self._flush_buffer(buffer)
        return [results_by_id[aid] for aid in unique_ids if aid in results_by_id]

    async def check_account_by_identifier(self, identifier: str) -> Account:
        account = self._repo.get_by_identifier(identifier)
        if account is None or account.id is None:
            raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
        return await self.check_account(account.id)

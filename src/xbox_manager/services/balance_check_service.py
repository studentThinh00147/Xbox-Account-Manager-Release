"""Coordinate manual balance checks for individual and multiple accounts."""

import asyncio
import inspect
import logging
import weakref
from datetime import UTC, datetime
from time import perf_counter
from typing import Self

from xbox_manager.core.circuit_breaker import AccountCircuitBreaker
from xbox_manager.core.dto import OrderTransactionDTO
from xbox_manager.core.entities import Account, SyncAccountError, SyncBatch
from xbox_manager.core.exceptions import (
    AccessDeniedError,
    AccountRestrictedError,
    AuthenticationError,
    BalanceApiUnavailableError,
    OtpTimeoutError,
    RateLimitedError,
    RecordNotFoundError,
    StepUpRequiredError,
    UnsupportedProofTypeError,
)
from xbox_manager.core.protocols import (
    BalanceCheckRepositoryProtocol,
    BalanceSourceProtocol,
    OrderHistoryUseCaseProtocol,
)
from xbox_manager.core.reconciliation import ReconciliationStateMachine
from xbox_manager.core.value_objects import (
    AuthState,
    BatchStatus,
    ReconciliationStatus,
    SyncStatus,
    TriggerType,
)

logger = logging.getLogger(__name__)


class BalanceCheckService:
    """Run bounded balance checks and persist each account result."""

    IMMEDIATE_WRITE_LIMIT = 5
    DEFAULT_CHUNK_SIZE = 50
    DEFAULT_FLUSH_INTERVAL_SECONDS = 1.0
    DEFAULT_ORDER_CONCURRENCY = 3

    def __init__(
        self,
        repository: BalanceCheckRepositoryProtocol,
        balance_source: BalanceSourceProtocol,
        fast_concurrency: int = 10,
        circuit_breaker: AccountCircuitBreaker | None = None,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        flush_interval_seconds: float = DEFAULT_FLUSH_INTERVAL_SECONDS,
        order_history_service: OrderHistoryUseCaseProtocol | None = None,
        order_concurrency: int = DEFAULT_ORDER_CONCURRENCY,
    ) -> None:
        self._repo = repository
        self._balance_source = balance_source
        self._order_history_service = order_history_service
        self._fast_concurrency = max(1, fast_concurrency)
        self._fast_semaphores: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Semaphore
        ] = weakref.WeakKeyDictionary()
        self._order_concurrency = max(1, order_concurrency)
        self._order_semaphores: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Semaphore
        ] = weakref.WeakKeyDictionary()
        self._circuit_breaker = circuit_breaker or AccountCircuitBreaker()
        self._chunk_size = max(1, chunk_size)
        self._flush_interval_seconds = max(0.01, flush_interval_seconds)

    @property
    def _fast_semaphore(self) -> asyncio.Semaphore:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is None:
            return asyncio.Semaphore(self._fast_concurrency)
        sem = self._fast_semaphores.get(loop)
        if sem is None:
            sem = asyncio.Semaphore(self._fast_concurrency)
            self._fast_semaphores[loop] = sem
        return sem

    @property
    def _order_semaphore(self) -> asyncio.Semaphore:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is None:
            return asyncio.Semaphore(self._order_concurrency)
        sem = self._order_semaphores.get(loop)
        if sem is None:
            sem = asyncio.Semaphore(self._order_concurrency)
            self._order_semaphores[loop] = sem
        return sem

    async def close(self) -> None:
        close_method = getattr(self._balance_source, "close", None)
        if close_method is not None:
            await close_method()

    async def close_session(self) -> None:
        """Release per-batch browser sessions without disposing the HTTP client."""
        close_session = getattr(self._balance_source, "close_session", None)
        if close_session is None:
            return
        result = close_session()
        if inspect.isawaitable(result):
            await result

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        await self.close()

    async def _flush_buffer(self, buffer: list[Account]) -> None:
        if not buffer:
            return
        self._repo.update_many(buffer)
        buffer.clear()

    def _record_failure(
        self,
        account: Account,
        error: Exception,
        failures: list[tuple[int, Exception]] | None,
        write_through: bool,
    ) -> Account:
        self._circuit_breaker.record_failure(account.identifier)
        account.last_sync_status = SyncStatus.FAILED
        if isinstance(error, RateLimitedError):
            account.last_error_code = "IP_RATE_LIMITED"
            account.last_error_message = "Bị giới hạn tần suất từ IP này (Smart Lockout)."
        elif isinstance(error, AccountRestrictedError):
            account.last_error_code = "ACCOUNT_LOCKED"
            account.last_error_message = "Tài khoản bị Microsoft khóa (/recover hoặc /abuse)."
        elif isinstance(error, OtpTimeoutError):
            account.last_error_code = "OTP_TIMEOUT"
            account.last_error_message = str(error) or "Quá thời gian nhận mã OTP từ hòm thư phụ."
        elif isinstance(error, StepUpRequiredError):
            account.last_error_code = "REQUIRES_2FA"
            account.last_error_message = str(error) or "Yêu cầu xác thực 2 lớp (2FA/OTP)."
        elif isinstance(error, UnsupportedProofTypeError):
            account.last_error_code = "UNSUPPORTED_2FA"
            account.last_error_message = str(error) or "Phương thức 2FA không được hỗ trợ tự động."
        elif isinstance(error, AuthenticationError):
            account.last_error_code = "INVALID_CREDENTIALS"
            account.last_error_message = "Mật khẩu Microsoft không chính xác."
        else:
            account.last_error_code = type(error).__name__
            account.last_error_message = str(error)
        if account.id is not None and failures is not None:
            failures.append((account.id, error))
        if write_through:
            self._repo.update(account)
        return account

    async def _execute_check(
        self,
        account_id: int,
        write_through: bool,
        failures: list[tuple[int, Exception]] | None = None,
    ) -> Account:
        account = self._repo.get_by_id(account_id)
        if account is None:
            raise RecordNotFoundError(f"Account with id {account_id} not found.")
        if self._circuit_breaker.is_open(account.identifier):
            return self._record_failure(
                account,
                RuntimeError("Account circuit breaker is open."),
                failures,
                write_through,
            )
        account.last_sync_status = SyncStatus.SYNCING
        if write_through:
            self._repo.update(account)
        async with self._fast_semaphore:
            try:
                async with asyncio.timeout(120.0):
                    amount, currency, source = await self._balance_source.fetch_balance(account)
            except TimeoutError:
                return self._record_failure(
                    account,
                    TimeoutError("Quá thời gian kiểm tra tài khoản (timeout 120s)."),
                    failures,
                    write_through,
                )
            except AccessDeniedError as error:
                return self._record_failure(account, error, failures, write_through)
            except AuthenticationError as error:
                account.auth_state = AuthState.NEEDS_REAUTH
                return self._record_failure(account, error, failures, write_through)
            except (BalanceApiUnavailableError, RateLimitedError, OSError) as error:
                return self._record_failure(account, error, failures, write_through)
            except Exception as error:
                return self._record_failure(account, error, failures, write_through)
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
        account.last_error_code = None
        account.last_error_message = None
        first_reconciliation = (
            account.reconciliation_status == ReconciliationStatus.PENDING
            and account.initial_balance is not None
        )
        if write_through:
            self._repo.update(account)
        orders: list[OrderTransactionDTO] = []
        order_history_service = self._order_history_service
        persisted_account_id: int | None = account.id
        order_sync_succeeded = order_history_service is None
        should_sync_order_history = (
            order_history_service is not None
            and persisted_account_id is not None
            and (first_reconciliation or account.initial_balance is None)
        )
        if (
            should_sync_order_history
            and order_history_service is not None
            and persisted_account_id is not None
        ):
            try:
                async with self._order_semaphore:
                    sync_for_account = getattr(
                        order_history_service,
                        "sync_order_history_for_account",
                        None,
                    )
                    if callable(sync_for_account):
                        orders = await sync_for_account(account)
                    else:
                        orders = await order_history_service.sync_order_history(
                            persisted_account_id
                        )
                    order_sync_succeeded = True
            except Exception:
                logger.warning(
                    "Could not sync order history for account id %s after balance check.",
                    account.id,
                    exc_info=True,
                )
        if first_reconciliation and order_sync_succeeded:
            account.reconciliation_status = ReconciliationStateMachine.reconcile_first_check(
                account.reconciliation_status,
                account.initial_balance,
                account.balance_amount,
                account.imported_at,
                account.balance_updated_at or datetime.now(UTC),
                account.received_at,
                orders,
            )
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
        started = perf_counter()
        immediate_write = len(unique_ids) <= self.IMMEDIATE_WRITE_LIMIT
        effective_chunk_size = max(1, chunk_size if chunk_size is not None else self._chunk_size)
        batch = self._repo.create_sync_batch(
            SyncBatch(
                trigger_type=(
                    TriggerType.MANUAL_SINGLE
                    if len(unique_ids) == 1
                    else TriggerType.MANUAL_SELECTED
                ),
                total_accounts=len(unique_ids),
            )
        )
        failures: list[tuple[int, Exception]] = []
        errors: list[SyncAccountError] = []
        buffer: list[Account] = []
        results_by_id: dict[int, Account] = {}
        task_to_id = {
            asyncio.create_task(
                self._execute_check(
                    account_id,
                    write_through=False,
                    failures=failures,
                )
            ): account_id
            for account_id in unique_ids
        }
        pending = set(task_to_id)
        loop = asyncio.get_running_loop()
        last_flush = loop.time()
        uncaught_error: Exception | None = None
        cancelled_count = 0
        try:
            while pending:
                timeout = max(
                    0.0,
                    self._flush_interval_seconds - (loop.time() - last_flush),
                )
                completed, pending = await asyncio.wait(
                    pending,
                    timeout=timeout,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not completed:
                    if not immediate_write:
                        await self._flush_buffer(buffer)
                        last_flush = loop.time()
                    continue
                for task in completed:
                    try:
                        account = task.result()
                    except asyncio.CancelledError:
                        cancelled_count += 1
                        continue
                    except Exception as error:
                        if uncaught_error is None:
                            uncaught_error = error
                        continue
                    if account.id is not None:
                        results_by_id[account.id] = account
                        if not immediate_write:
                            buffer.append(account)
                    if not immediate_write and len(buffer) >= effective_chunk_size:
                        await self._flush_buffer(buffer)
                        last_flush = loop.time()
                    elif immediate_write and account.id is not None:
                        self._repo.update(account)
                if (
                    not immediate_write
                    and buffer
                    and loop.time() - last_flush >= self._flush_interval_seconds
                ):
                    await self._flush_buffer(buffer)
                    last_flush = loop.time()
        finally:
            for task in pending:
                task.cancel()
            if pending:
                task_results = await asyncio.gather(*pending, return_exceptions=True)
                cancelled_count += sum(
                    isinstance(result, asyncio.CancelledError) for result in task_results
                )
            await self._flush_buffer(buffer)
            if batch.id is not None:
                errors.extend(
                    SyncAccountError(
                        batch_id=batch.id,
                        account_id=account_id,
                        error_code=type(error).__name__,
                        error_message=type(error).__name__,
                    )
                    for account_id, error in failures
                )
            failed_count = sum(
                account.last_sync_status == SyncStatus.FAILED for account in results_by_id.values()
            )
            failed_count += sum(
                account_id not in results_by_id for account_id in task_to_id.values()
            )
            if errors:
                self._repo.record_sync_errors_bulk(errors)
            batch.finished_at = datetime.now(UTC)
            batch.duration_ms = max(0, round((perf_counter() - started) * 1000))
            batch.success_count = len(results_by_id) - sum(
                account.last_sync_status == SyncStatus.FAILED for account in results_by_id.values()
            )
            batch.failed_count = failed_count
            batch.cancelled_count = cancelled_count
            if cancelled_count:
                batch.status = BatchStatus.CANCELLED
            elif failed_count == batch.total_accounts:
                batch.status = BatchStatus.FAILED
            elif failed_count:
                batch.status = BatchStatus.PARTIAL_SUCCESS
            else:
                batch.status = BatchStatus.SUCCESS
            self._repo.update_sync_batch(batch)
        if uncaught_error is not None:
            raise uncaught_error
        return [
            results_by_id[account_id] for account_id in unique_ids if account_id in results_by_id
        ]

    async def check_account_by_identifier(self, identifier: str) -> Account:
        account = self._repo.get_by_identifier(identifier)
        if account is None or account.id is None:
            raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
        return await self.check_account(account.id)

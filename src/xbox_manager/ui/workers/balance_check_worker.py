"""Background balance check execution using a dedicated worker thread.

The worker owns exactly one asyncio event loop for the whole batch and keeps a
fixed-size sliding window of ``W`` independent consumer coroutines.  A slot is
released in a ``finally`` block for every account, regardless of whether the
check succeeded, failed with a domain error, or raised unexpectedly.
"""

import asyncio
import contextlib
import inspect
import logging
import time
from collections.abc import Sequence
from typing import Final

from PySide6.QtCore import QObject, QThread, Signal

from xbox_manager.core.entities import Account
from xbox_manager.core.value_objects import SyncStatus
from xbox_manager.services.balance_check_service import BalanceCheckService

logger = logging.getLogger(__name__)


class BalanceCheckWorkerSignals(QObject):
    """Qt signals emitted by :class:`BalanceCheckWorker`."""

    account_started = Signal(int)
    progress = Signal(int, int)
    batch_progress = Signal(list, int, int)
    finished = Signal(int, int, int)
    failed = Signal(str)


class BalanceCheckWorker(QThread):
    """Dedicated QThread running one event loop and a sliding window queue.

    ``finished`` reports ``(total, success, failed)``.  ``failed`` is reserved
    for fatal worker-level errors (for example an event loop that cannot be
    created); per-account failures are contained inside the consumers and are
    reported through the counters instead of aborting the whole batch.
    """

    DEFAULT_CONCURRENCY: Final[int] = 5

    def __init__(
        self,
        service: BalanceCheckService,
        account_ids: Sequence[int],
        concurrency: int = DEFAULT_CONCURRENCY,
        valve_interval_seconds: float = 0.15,
        valve_buffer_limit: int = 25,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._account_ids = list(dict.fromkeys(account_ids))
        self._concurrency = max(1, concurrency)
        self._valve_interval_seconds = max(0.0, valve_interval_seconds)
        self._valve_buffer_limit = max(1, valve_buffer_limit)
        self.signals = BalanceCheckWorkerSignals(self)

        self._loop: asyncio.AbstractEventLoop | None = None
        self._queue: asyncio.Queue[int] | None = None
        self._consumer_tasks: list[asyncio.Task[None]] = []
        self._is_running = True
        self._cancelled = False

    @property
    def concurrency(self) -> int:
        """Effective consumer width used for this batch, at least 1."""
        return self._concurrency

    def run(self) -> None:
        """Create the single event loop and execute the sliding window."""
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._execute())
        except asyncio.CancelledError:
            logger.debug("Balance check worker cancelled before completion.")
        except Exception as error:  # pragma: no cover - fatal worker boundary
            logger.exception("Balance check worker crashed unexpectedly.")
            self.signals.failed.emit(str(error) or type(error).__name__)
        finally:
            try:
                loop.run_until_complete(self._close_service_session())
            except Exception:
                logger.debug("Session cleanup failed.", exc_info=True)
            self._shutdown_loop(loop)
            self._loop = None

    async def _close_service_session(self) -> None:
        """Best-effort browser teardown while the worker loop is still alive."""
        close_session = getattr(self._service, "close_session", None)
        if close_session is None:
            return
        try:
            result = close_session()
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.debug("Failed to close the balance session cleanly.", exc_info=True)

    def cancel(self) -> None:
        """Request a cooperative stop from any thread.

        Consumers are cancelled on the worker loop so their ``finally`` blocks
        still release queue slots and close browser/IMAP resources.
        """
        self._is_running = False
        self._cancelled = True
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(self._cancel_consumers)

    def _cancel_consumers(self) -> None:
        for task in self._consumer_tasks:
            if not task.done():
                task.cancel()

    def _shutdown_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Cancel leftover tasks, drain async generators, and close the loop."""
        try:
            pending = [task for task in asyncio.all_tasks(loop) if not task.done()]
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
        except Exception:  # pragma: no cover - defensive teardown
            logger.debug("Failed to shut down balance worker loop cleanly.", exc_info=True)
        finally:
            asyncio.set_event_loop(None)
            loop.close()

    async def _execute(self) -> None:
        total = len(self._account_ids)
        if total == 0:
            self.signals.finished.emit(0, 0, 0)
            return

        queue: asyncio.Queue[int] = asyncio.Queue()
        for account_id in self._account_ids:
            queue.put_nowait(account_id)
        self._queue = queue

        processed_count = 0
        success_count = 0
        failed_count = 0
        results_buffer: list[Account] = []
        last_flush_time = time.perf_counter()

        def _flush_valve(force: bool = False) -> None:
            nonlocal last_flush_time
            now = time.perf_counter()
            due = (
                force
                or len(results_buffer) >= self._valve_buffer_limit
                or now - last_flush_time >= self._valve_interval_seconds
            )
            if not due:
                return
            if results_buffer:
                batch = list(results_buffer)
                results_buffer.clear()
                self.signals.batch_progress.emit(batch, processed_count, total)
            self.signals.progress.emit(processed_count, total)
            last_flush_time = now

        async def _consumer() -> None:
            nonlocal processed_count, success_count, failed_count
            while self._is_running:
                try:
                    account_id = queue.get_nowait()
                except asyncio.QueueEmpty:
                    break

                self.signals.account_started.emit(account_id)
                try:
                    account = await self._service.check_account(account_id)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.warning(
                        "Balance check raised for account id %s.", account_id, exc_info=True
                    )
                    failed_count += 1
                else:
                    if account.last_sync_status == SyncStatus.SUCCESS:
                        success_count += 1
                    else:
                        failed_count += 1
                    results_buffer.append(account)
                finally:
                    processed_count += 1
                    queue.task_done()
                    _flush_valve(force=False)

        worker_count = min(self._concurrency, total)
        self._consumer_tasks = [
            asyncio.create_task(_consumer(), name=f"balance-consumer-{index}")
            for index in range(worker_count)
        ]
        try:
            await asyncio.gather(*self._consumer_tasks, return_exceptions=True)
        finally:
            self._consumer_tasks = []
            _flush_valve(force=True)
            self.signals.finished.emit(total, success_count, failed_count)

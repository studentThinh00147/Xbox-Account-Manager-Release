"""Background balance check execution for Qt applications."""

import asyncio
import time

from PySide6.QtCore import QObject, QRunnable, Signal

from xbox_manager.core.entities import Account
from xbox_manager.services.balance_check_service import BalanceCheckService


class BalanceCheckWorkerSignals(QObject):
    progress = Signal(int, int)
    batch_progress = Signal(list, int, int)
    finished = Signal(int, int, int)
    failed = Signal(str)


class BalanceCheckWorker(QRunnable):
    """Run a balance check batch on a worker thread with an adaptive valve."""

    def __init__(
        self,
        service: BalanceCheckService,
        account_ids: list[int],
        valve_interval_seconds: float = 0.15,
        valve_buffer_limit: int = 25,
    ) -> None:
        super().__init__()
        self._service = service
        self._account_ids = account_ids
        self._valve_interval_seconds = valve_interval_seconds
        self._valve_buffer_limit = valve_buffer_limit
        self.signals = BalanceCheckWorkerSignals()

    def run(self) -> None:
        try:
            results = asyncio.run(self._execute())
            failed = sum(account.last_sync_status.value == "FAILED" for account in results)
            self.signals.finished.emit(len(self._account_ids), len(results) - failed, failed)
        except Exception as error:
            self.signals.failed.emit(str(error))

    async def _execute(self) -> list[Account]:
        total = len(self._account_ids)
        if total == 0:
            return []
        results: list[Account] = []
        buffer: list[Account] = []
        last_valve_time = time.perf_counter()

        def _flush_valve(force: bool = False) -> None:
            nonlocal last_valve_time, buffer
            now = time.perf_counter()
            if not buffer:
                return
            should_flush = (
                force
                or (now - last_valve_time >= self._valve_interval_seconds)
                or (len(buffer) >= self._valve_buffer_limit)
            )
            if should_flush:
                batch_copy = list(buffer)
                buffer.clear()
                last_valve_time = now
                self.signals.batch_progress.emit(batch_copy, len(results), total)
                self.signals.progress.emit(len(results), total)

        tasks = [self._service.check_account(account_id) for account_id in self._account_ids]
        for coro in asyncio.as_completed(tasks):
            account = await coro
            results.append(account)
            buffer.append(account)
            _flush_valve(force=False)

        _flush_valve(force=True)
        return results

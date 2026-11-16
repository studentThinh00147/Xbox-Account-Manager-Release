"""Unit tests for BalanceCheckWorker execution, sliding window, and slot release."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

from pytestqt.qtbot import QtBot

from xbox_manager.core.entities import Account
from xbox_manager.core.value_objects import SyncStatus
from xbox_manager.services.balance_check_service import BalanceCheckService
from xbox_manager.ui.workers.balance_check_worker import BalanceCheckWorker


def _success_account(account_id: int) -> Account:
    account = Account(
        identifier=f"user{account_id}@outlook.com",
        balance_amount=float(account_id),
        balance_currency="USD",
        last_sync_status=SyncStatus.SUCCESS,
    )
    account.id = account_id
    return account


def _failed_account(account_id: int) -> Account:
    account = Account(
        identifier=f"user{account_id}@outlook.com",
        last_sync_status=SyncStatus.FAILED,
        last_error_code="INVALID_CREDENTIALS",
        last_error_message="Mật khẩu Microsoft không chính xác.",
    )
    account.id = account_id
    return account


def test_balance_check_worker_empty_account_ids(qtbot: QtBot) -> None:
    qtbot.wait(0)
    service = MagicMock(spec=BalanceCheckService)
    worker = BalanceCheckWorker(service, [])

    finished_events: list[tuple[int, int, int]] = []
    worker.signals.finished.connect(
        lambda total, success, failed: finished_events.append((total, success, failed))
    )

    worker.run()
    assert finished_events == [(0, 0, 0)]


def test_balance_check_worker_batches_and_emits_progress(qtbot: QtBot) -> None:
    qtbot.wait(0)
    service = MagicMock(spec=BalanceCheckService)
    accounts = [_success_account(index) for index in range(5)]

    async def _mock_check(account_id: int) -> Account:
        return accounts[account_id]

    service.check_account = AsyncMock(side_effect=_mock_check)
    worker = BalanceCheckWorker(
        service,
        list(range(5)),
        valve_interval_seconds=0.001,
        valve_buffer_limit=2,
    )

    batches: list[list[Account]] = []
    progress_calls: list[tuple[int, int]] = []
    finished_calls: list[tuple[int, int, int]] = []

    worker.signals.batch_progress.connect(lambda batch, _cur, _tot: batches.append(batch))
    worker.signals.progress.connect(lambda cur, tot: progress_calls.append((cur, tot)))
    worker.signals.finished.connect(
        lambda tot, succ, fail: finished_calls.append((tot, succ, fail))
    )

    worker.run()

    assert sum(len(batch) for batch in batches) == 5
    assert finished_calls == [(5, 5, 0)]
    assert len(progress_calls) > 0


def test_balance_check_worker_contains_per_account_exceptions(qtbot: QtBot) -> None:
    """A raising account must not become a fatal worker failure or stall the queue."""
    qtbot.wait(0)
    service = MagicMock(spec=BalanceCheckService)
    service.check_account = AsyncMock(side_effect=RuntimeError("Network exploded"))

    worker = BalanceCheckWorker(service, [1, 2], concurrency=1)
    fatal_messages: list[str] = []
    finished_calls: list[tuple[int, int, int]] = []
    worker.signals.failed.connect(fatal_messages.append)
    worker.signals.finished.connect(
        lambda total, success, failed: finished_calls.append((total, success, failed))
    )

    worker.run()

    assert fatal_messages == []
    assert finished_calls == [(2, 0, 2)]
    assert service.check_account.await_count == 2


def test_balance_check_worker_failure_releases_slot_immediately(qtbot: QtBot) -> None:
    """Failed accounts must release their consumer slot and let the queue drain."""
    qtbot.wait(0)
    service = MagicMock(spec=BalanceCheckService)

    active = 0
    max_active = 0

    async def _mixed_check(account_id: int) -> Account:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        try:
            await asyncio.sleep(0.005)
            if account_id % 2:
                return _failed_account(account_id)
            return _success_account(account_id)
        finally:
            active -= 1

    service.check_account = AsyncMock(side_effect=_mixed_check)
    worker = BalanceCheckWorker(service, list(range(30)), concurrency=5)

    finished_calls: list[tuple[int, int, int]] = []
    worker.signals.finished.connect(
        lambda total, success, failed: finished_calls.append((total, success, failed))
    )

    worker.run()

    assert finished_calls == [(30, 15, 15)]
    assert service.check_account.await_count == 30
    assert max_active <= 5
    assert max_active >= 2


def test_balance_check_worker_does_not_leave_slot_held_after_exception(qtbot: QtBot) -> None:
    """When a consumer raises, the remaining accounts still run at full width."""
    qtbot.wait(0)
    service = MagicMock(spec=BalanceCheckService)

    active = 0
    max_active = 0

    async def _raising_check(account_id: int) -> Account:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        try:
            await asyncio.sleep(0.005)
            raise RuntimeError(f"boom {account_id}")
        finally:
            active -= 1

    service.check_account = AsyncMock(side_effect=_raising_check)
    worker = BalanceCheckWorker(service, list(range(10)), concurrency=5)

    finished_calls: list[tuple[int, int, int]] = []
    worker.signals.finished.connect(
        lambda total, success, failed: finished_calls.append((total, success, failed))
    )

    worker.run()

    assert finished_calls == [(10, 0, 10)]
    assert max_active == 5


def test_balance_check_worker_sliding_window_concurrency_limit(qtbot: QtBot) -> None:
    qtbot.wait(0)
    service = MagicMock(spec=BalanceCheckService)

    active_concurrent = 0
    max_concurrent_seen = 0

    async def _mock_slow_check(account_id: int) -> Account:
        nonlocal active_concurrent, max_concurrent_seen
        active_concurrent += 1
        max_concurrent_seen = max(max_concurrent_seen, active_concurrent)
        await asyncio.sleep(0.01)
        active_concurrent -= 1
        return _success_account(account_id)

    service.check_account = AsyncMock(side_effect=_mock_slow_check)
    worker = BalanceCheckWorker(service, list(range(20)), concurrency=5)

    worker.run()

    assert max_concurrent_seen <= 5
    assert max_concurrent_seen >= 2


def test_balance_check_worker_runs_as_qthread(qtbot: QtBot) -> None:
    """The worker must emit signals across the real Qt thread boundary."""
    service = MagicMock(spec=BalanceCheckService)

    async def _mock_check(account_id: int) -> Account:
        return _success_account(account_id)

    service.check_account = AsyncMock(side_effect=_mock_check)
    worker = BalanceCheckWorker(service, [1, 2, 3], concurrency=3)

    with qtbot.waitSignal(worker.signals.finished, timeout=5000) as blocker:
        worker.start()

    assert blocker.args == [3, 3, 0]
    assert worker.wait(5000) is True

"""Unit tests for BalanceCheckWorker execution and throttling."""

from unittest.mock import AsyncMock, MagicMock

from pytestqt.qtbot import QtBot

from xbox_manager.core.entities import Account
from xbox_manager.core.value_objects import SyncStatus
from xbox_manager.services.balance_check_service import BalanceCheckService
from xbox_manager.ui.workers.balance_check_worker import BalanceCheckWorker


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

    accounts: list[Account] = []
    for index in range(5):
        acc = Account(
            identifier=f"test{index}@outlook.com",
            balance_amount=float(index * 10),
            balance_currency="USD",
            last_sync_status=SyncStatus.SUCCESS,
        )
        acc.id = index
        accounts.append(acc)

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

    total_batched = sum(len(b) for b in batches)
    assert total_batched == 5
    assert len(finished_calls) == 1
    assert finished_calls[0] == (5, 5, 0)
    assert len(progress_calls) > 0


def test_balance_check_worker_emits_failed_on_error(qtbot: QtBot) -> None:
    qtbot.wait(0)
    service = MagicMock(spec=BalanceCheckService)
    service.check_account = AsyncMock(side_effect=RuntimeError("Network exploded"))

    worker = BalanceCheckWorker(service, [1, 2])
    failed_messages: list[str] = []
    worker.signals.failed.connect(failed_messages.append)

    worker.run()
    assert len(failed_messages) == 1
    assert "Network exploded" in failed_messages[0]

"""Performance benchmarks for UI rendering and fine-grained model updates at 1,000 accounts."""

import statistics
import time
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QStyleOptionViewItem
from pytestqt.qtbot import QtBot

from xbox_manager.core.dto import AccountListItemDTO
from xbox_manager.core.entities import Account
from xbox_manager.core.value_objects import AuthState, SyncStatus, ViewState
from xbox_manager.ui.models.account_table_model import AccountTableModel
from xbox_manager.ui.views.account_window import AccountWindow, ActionItemDelegate

BENCHMARK_ACCOUNT_COUNT = 1000
VISIBLE_ROW_COUNT = 40


def _median_milliseconds(operation: Callable[[], object], rounds: int = 7) -> float:
    operation()
    samples: list[float] = []
    for _ in range(rounds):
        started_at = time.perf_counter()
        operation()
        samples.append((time.perf_counter() - started_at) * 1000.0)
    return statistics.median(samples)


@pytest.fixture
def populated_large_model(qtbot: QtBot) -> AccountTableModel:
    qtbot.wait(0)
    model = AccountTableModel()
    now = datetime.now(UTC)
    items = [
        AccountListItemDTO(
            id=index,
            identifier=f"perf.user{index:04d}@outlook.com",
            display_name=f"Player {index}",
            tags="VIP,US" if index % 5 == 0 else "DEFAULT",
            auth_state=AuthState.AUTHENTICATED if index % 2 == 0 else AuthState.NOT_AUTHENTICATED,
            balance_amount=float(index * 1.5) if index % 4 != 0 else None,
            balance_currency="USD" if index % 4 != 0 else None,
            balance_updated_at=now if index % 4 != 0 else None,
            last_sync_status=SyncStatus.SUCCESS if index % 3 == 0 else SyncStatus.IDLE,
            created_at=now,
            updated_at=now,
            has_password=True,
            has_token=True,
            country="US",
        )
        for index in range(BENCHMARK_ACCOUNT_COUNT)
    ]
    model.set_items(items)
    return model


@pytest.mark.perf
class TestUIPerformanceBenchmarks:
    """Verify 60+ FPS frame budget (<= 16.67ms) and smooth model operations at 1,000 accounts."""

    def test_visible_viewport_frame_paint_budget_under_16ms(
        self,
        populated_large_model: AccountTableModel,
    ) -> None:
        delegate = ActionItemDelegate()
        image = QImage(1280, 720, QImage.Format.Format_RGB32)
        painter = QPainter(image)
        option = QStyleOptionViewItem()
        option.rect = QRect(0, 0, 200, 30)

        def _render_frame() -> None:
            for row in range(VISIBLE_ROW_COUNT):
                for column in range(6):
                    index = populated_large_model.index(row, column)
                    populated_large_model.data(index, Qt.ItemDataRole.DisplayRole)
                    if column == 5:
                        populated_large_model.data(index, Qt.ItemDataRole.ForegroundRole)
                        populated_large_model.data(index, Qt.ItemDataRole.DecorationRole)
                action_index = populated_large_model.index(row, 7)
                delegate.paint(painter, option, action_index)

        elapsed = _median_milliseconds(_render_frame, rounds=9)
        painter.end()

        assert elapsed < 16.67, f"Frame paint took {elapsed:.2f}ms, exceeding 16.67ms"

    def test_flyweight_cache_returns_identical_instances(
        self,
        populated_large_model: AccountTableModel,
    ) -> None:
        first_color = populated_large_model.data(
            populated_large_model.index(0, 6), Qt.ItemDataRole.ForegroundRole
        )
        second_color = populated_large_model.data(
            populated_large_model.index(0, 6), Qt.ItemDataRole.ForegroundRole
        )
        assert first_color is second_color

        first_icon = populated_large_model.data(
            populated_large_model.index(0, 6), Qt.ItemDataRole.DecorationRole
        )
        second_icon = populated_large_model.data(
            populated_large_model.index(0, 6), Qt.ItemDataRole.DecorationRole
        )
        assert first_icon is second_icon

        for state in ViewState:
            assert state in AccountTableModel.STATE_QCOLORS
            assert state in AccountTableModel.STATE_BRUSHES
            assert state in AccountTableModel.STATE_PENS
            assert state in AccountTableModel.STATE_ICONS

    def test_fine_grained_batch_update_latency_under_5ms(
        self,
        populated_large_model: AccountTableModel,
    ) -> None:
        accounts = [
            Account(
                identifier=f"perf.user{index:04d}@outlook.com",
                display_name=f"Updated Player {index}",
                balance_amount=99.99,
                balance_currency="USD",
                last_sync_status=SyncStatus.SUCCESS,
            )
            for index in range(50)
        ]
        for index, account in enumerate(accounts):
            account.id = index

        elapsed = _median_milliseconds(
            lambda: populated_large_model.update_items_batch(accounts),
            rounds=7,
        )

        assert elapsed < 5.0, f"Batch update of 50 accounts took {elapsed:.2f}ms"
        assert populated_large_model.data(populated_large_model.index(0, 5)) == "99.99 USD"

    def test_debounced_search_timer_interaction(
        self,
        qtbot: QtBot,
    ) -> None:
        window = AccountWindow()
        qtbot.addWidget(window)

        assert hasattr(window, "_search_timer")
        assert window._search_timer.interval() == 200
        assert window._search_timer.isSingleShot()

        window.search_input.setText("gamer")
        assert window._search_timer.isActive()

        window.search_input.setText("gamer_pro")
        assert window._search_timer.isActive()

        qtbot.wait(250)
        assert not window._search_timer.isActive()

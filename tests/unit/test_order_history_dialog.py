"""Unit tests for OrderHistoryDialog and OrderHistoryTableModel."""

from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from xbox_manager.core.dto import OrderLineItemDTO, OrderTransactionDTO
from xbox_manager.core.value_objects import OrderState, TransactionProductType
from xbox_manager.ui.views.order_history_dialog import (
    OrderHistoryDialog,
    OrderHistorySyncWorker,
    OrderHistoryTableModel,
)


def _sample_orders() -> list[OrderTransactionDTO]:
    item1 = OrderLineItemDTO(
        line_item_id="item-1",
        product_id="9NH6SMMZQHM9",
        sku_id="0010",
        product_type="Consumable",
        description="80 Robux:Roblox - Windows",
        quantity=1,
        total_amount=0.99,
        tax=0.0,
        classified_type=TransactionProductType.ROBUX,
        robux_amount=80,
    )
    item2 = OrderLineItemDTO(
        line_item_id="item-2",
        product_id="9NH22L8775FQ",
        sku_id="0010",
        product_type="Consumable",
        description="2000 Robux:Roblox - Windows",
        quantity=1,
        total_amount=19.99,
        tax=0.0,
        classified_type=TransactionProductType.ROBUX,
        robux_amount=2000,
    )
    item3 = OrderLineItemDTO(
        line_item_id="item-3",
        product_id="POSA1",
        sku_id="0001",
        product_type="Durable",
        description="Xbox Variable Load POSA Gift Card",
        quantity=1,
        total_amount=50.00,
        tax=0.0,
        classified_type=TransactionProductType.GIFTCARD_REDEEM,
        robux_amount=None,
    )

    date1 = datetime(2026, 9, 29, 11, 10, 0, tzinfo=UTC)
    date2 = datetime(2026, 9, 29, 11, 20, 0, tzinfo=UTC)
    date3 = datetime(2026, 9, 25, 10, 0, 0, tzinfo=UTC)

    return [
        OrderTransactionDTO(
            order_id="order-2000",
            ordered_date=date2,
            description="2000 Robux",
            amount=19.99,
            currency="USD",
            order_state=OrderState.PURCHASED,
            line_items=(item2,),
        ),
        OrderTransactionDTO(
            order_id="order-80",
            ordered_date=date1,
            description="80 Robux",
            amount=0.99,
            currency="USD",
            order_state=OrderState.PURCHASED,
            line_items=(item1,),
        ),
        OrderTransactionDTO(
            order_id="order-gift",
            ordered_date=date3,
            description="Xbox Gift Card",
            amount=50.00,
            currency="USD",
            order_state=OrderState.REDEEMED,
            line_items=(item3,),
        ),
    ]


def test_order_history_table_model_columns_and_data() -> None:
    orders = _sample_orders()
    model = OrderHistoryTableModel(orders)

    assert model.rowCount() == 3
    assert model.columnCount() == 5

    assert model.headerData(0, Qt.Orientation.Horizontal) == "Thời gian"
    assert model.headerData(1, Qt.Orientation.Horizontal) == "Phân loại"
    assert model.headerData(2, Qt.Orientation.Horizontal) == "Mô tả sản phẩm"
    assert model.headerData(3, Qt.Orientation.Horizontal) == "Trạng thái"
    assert model.headerData(4, Qt.Orientation.Horizontal) == "Số tiền"

    assert "[Robux] 2,000" in model.data(model.index(0, 1))
    assert model.data(model.index(0, 3)) == "PURCHASED"
    assert model.data(model.index(0, 4)) == "19.99 USD"

    assert "[Gift Card / Nạp]" in model.data(model.index(2, 1))
    assert model.data(model.index(2, 3)) == "REDEEMED"


def test_order_history_table_model_filtering() -> None:
    orders = _sample_orders()
    model = OrderHistoryTableModel(orders)

    model.filter_orders("80", "ALL")
    assert model.rowCount() == 1
    assert "[Robux] 80" in model.data(model.index(0, 1))

    model.filter_orders("", "ROBUX")
    assert model.rowCount() == 2

    model.filter_orders("", "GIFTCARD")
    assert model.rowCount() == 1
    assert "[Gift Card / Nạp]" in model.data(model.index(0, 1))

    model.filter_orders("", "ALL")
    assert model.rowCount() == 3


def test_order_history_currency_totals_are_grouped() -> None:
    orders = _sample_orders()
    eur_order = replace(orders[0], currency="EUR")
    totals = OrderHistoryDialog._format_currency_totals([eur_order, *orders[1:]])
    assert totals == "19.99 EUR, 50.99 USD"

    assert OrderHistoryDialog._format_currency_totals([]) == "0.00 USD"


def test_order_history_dialog_creation_and_stats(qtbot: QtBot) -> None:
    order_service = MagicMock()
    order_service.get_order_history.return_value = _sample_orders()

    dialog = OrderHistoryDialog(
        account_id=42,
        identifier="dialog_tester@outlook.com",
        order_service=order_service,
    )
    qtbot.addWidget(dialog)

    order_service.get_order_history.assert_called_once_with(42)
    assert "dialog_tester@outlook.com" in dialog.windowTitle()
    assert "3" in dialog.lbl_total_orders.text()
    assert "2,080" in dialog.lbl_total_robux.text()
    assert dialog.table_view.model().rowCount() == 3


def test_order_history_sync_worker_emits_orders(qtbot: QtBot) -> None:
    orders = _sample_orders()
    order_service = MagicMock()
    order_service.sync_order_history = AsyncMock(return_value=orders)
    received: list[list[OrderTransactionDTO]] = []

    worker = OrderHistorySyncWorker(order_service, 7)
    worker.signals.finished.connect(received.append)
    worker.run()
    qtbot.wait(10)

    order_service.sync_order_history.assert_awaited_once_with(7)
    assert received == [orders]


def test_order_history_sync_worker_emits_failure(qtbot: QtBot) -> None:
    order_service = MagicMock()
    order_service.sync_order_history = AsyncMock(side_effect=RuntimeError("upstream down"))
    failures: list[str] = []

    worker = OrderHistorySyncWorker(order_service, 9)
    worker.signals.failed.connect(failures.append)
    worker.run()
    qtbot.wait(10)

    assert failures == ["upstream down"]


def test_order_history_dialog_applies_synced_orders_without_persisting(qtbot: QtBot) -> None:
    order_service = MagicMock()
    order_service.get_order_history.return_value = []

    dialog = OrderHistoryDialog(
        account_id=11,
        identifier="sync_tester@outlook.com",
        order_service=order_service,
    )
    qtbot.addWidget(dialog)

    dialog._on_sync_finished(_sample_orders())

    assert dialog.table_view.model().rowCount() == 3
    order_service.save_order_history.assert_not_called()

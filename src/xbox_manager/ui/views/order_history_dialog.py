"""Order history modal dialog for inspecting account transactions."""

import asyncio
from collections.abc import Sequence
from typing import Any, override

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QRunnable,
    Qt,
    QThreadPool,
    Signal,
)
from PySide6.QtCore import QObject as QCoreObject
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from xbox_manager.core.dto import OrderTransactionDTO
from xbox_manager.core.protocols import OrderHistoryUseCaseProtocol
from xbox_manager.core.value_objects import TransactionProductType

DIALOG_STYLE = """
QDialog { background: #f8fafc; color: #0f172a; font-family: "Segoe UI"; }
QWidget#card { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; }
QPushButton {
    min-height: 32px; padding: 0 14px; border: 1px solid #cbd5e1;
    border-radius: 6px; background: #ffffff; color: #334155; font-weight: 500;
}
QPushButton:hover {
    background: #f1f5f9; border-color: #94a3b8;
}
QPushButton#primary {
    background: #6366f1; border-color: #6366f1; color: #ffffff; font-weight: 600;
}
QPushButton#purple {
    background: #7f56d9; border-color: #7f56d9; color: #ffffff; font-weight: 600;
}
QPushButton#purple:hover {
    background: #6941c6; border-color: #6941c6;
}
QTableView {
    background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px;
    gridline-color: #f1f5f9; selection-background-color: #e0e7ff;
    selection-color: #1e1b4b;
}
QHeaderView::section {
    background: #f1f5f9; color: #475569; font-weight: 600;
    padding: 6px; border: none; border-bottom: 1px solid #cbd5e1;
}
"""

_ROOT_INDEX = QModelIndex()


class OrderHistoryWorkerSignals(QCoreObject):
    finished = Signal(list)
    failed = Signal(str)


class OrderHistorySyncWorker(QRunnable):
    """Background worker to synchronize order history through the service layer."""

    def __init__(self, order_service: OrderHistoryUseCaseProtocol, account_id: int) -> None:
        super().__init__()
        self._order_service = order_service
        self._account_id = account_id
        self.signals = OrderHistoryWorkerSignals()

    def run(self) -> None:
        try:
            orders = asyncio.run(self._order_service.sync_order_history(self._account_id))
            self.signals.finished.emit(orders)
        except Exception as error:
            self.signals.failed.emit(str(error))


class OrderHistoryTableModel(QAbstractTableModel):
    """Table model displaying account order transactions."""

    HEADERS: Sequence[str] = (
        "Thời gian",
        "Phân loại",
        "Mô tả sản phẩm",
        "Trạng thái",
        "Số tiền",
    )

    def __init__(self, orders: list[OrderTransactionDTO] | None = None) -> None:
        super().__init__()
        self._all_orders: list[OrderTransactionDTO] = list(orders or [])
        self._filtered_orders: list[OrderTransactionDTO] = list(self._all_orders)

    def set_orders(self, orders: list[OrderTransactionDTO]) -> None:
        self.beginResetModel()
        self._all_orders = list(orders)
        self._filtered_orders = list(self._all_orders)
        self.endResetModel()

    def filter_orders(self, query: str, filter_type: str) -> None:
        self.beginResetModel()
        q = query.strip().lower()
        results: list[OrderTransactionDTO] = []
        for order in self._all_orders:
            if filter_type == "ROBUX":
                is_robux = (
                    any(
                        item.classified_type == TransactionProductType.ROBUX
                        for item in order.line_items
                    )
                    or "robux" in order.description.lower()
                )
                if not is_robux:
                    continue
            elif filter_type == "GIFTCARD":
                is_gc = any(
                    item.classified_type == TransactionProductType.GIFTCARD_REDEEM
                    for item in order.line_items
                ) or any(k in order.description.lower() for k in ("gift", "posa", "csv"))
                if not is_gc:
                    continue

            if q:
                match = (
                    q in order.order_id.lower()
                    or q in order.description.lower()
                    or any(q in item.description.lower() for item in order.line_items)
                )
                if not match:
                    continue
            results.append(order)
        self._filtered_orders = results
        self.endResetModel()

    @override
    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT_INDEX) -> int:
        if parent.isValid():
            return 0
        return len(self._filtered_orders)

    @override
    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT_INDEX) -> int:
        if parent.isValid():
            return 0
        return len(self.HEADERS)

    @override
    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if (
            orientation == Qt.Orientation.Horizontal
            and role == Qt.ItemDataRole.DisplayRole
            and 0 <= section < len(self.HEADERS)
        ):
            return self.HEADERS[section]
        return None

    @override
    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if not index.isValid() or not (0 <= index.row() < len(self._filtered_orders)):
            return None

        order = self._filtered_orders[index.row()]
        col = index.column()

        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return order.ordered_date.astimezone().strftime("%Y-%m-%d %H:%M:%S")
            if col == 1:
                robux_items = [
                    item.robux_amount
                    for item in order.line_items
                    if item.classified_type == TransactionProductType.ROBUX
                    and item.robux_amount is not None
                ]
                if robux_items:
                    total_r = sum(robux_items)
                    return f"[Robux] {total_r:,}"
                if any(
                    item.classified_type == TransactionProductType.GIFTCARD_REDEEM
                    for item in order.line_items
                ):
                    return "[Gift Card / Nạp]"
                if "robux" in order.description.lower():
                    return "[Robux]"
                return "[Khác]"
            if col == 2:
                if order.line_items:
                    return "; ".join(item.description for item in order.line_items)
                return order.description
            if col == 3:
                return order.order_state.value
            if col == 4:
                return f"{order.amount:.2f} {order.currency}"

        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col in (0, 1, 3):
                return Qt.AlignmentFlag.AlignCenter
            if col == 4:
                return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter

        if role == Qt.ItemDataRole.ToolTipRole:
            tip_lines = [
                f"Mã đơn: {order.order_id}",
                f"Phương thức thanh toán: {order.piid or 'N/A'}",
            ]
            if order.line_items:
                details = [
                    (
                        f"- {item.description} "
                        f"(SL: {item.quantity}, Giá: {item.total_amount} {order.currency})"
                    )
                    for item in order.line_items
                ]
                tip_lines.append("\nChi tiết dòng hàng:\n" + "\n".join(details))
            return "\n".join(tip_lines)

        return None


class OrderHistoryDialog(QDialog):
    """Dialog displaying Microsoft transaction history for an account."""

    def __init__(
        self,
        account_id: int,
        identifier: str,
        order_service: OrderHistoryUseCaseProtocol,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Lịch sử đơn hàng: {identifier}")
        self.resize(960, 560)
        self.setMinimumSize(780, 420)
        self.setStyleSheet(DIALOG_STYLE)

        self._account_id = account_id
        self._identifier = identifier
        self._order_service = order_service
        self._thread_pool = QThreadPool.globalInstance()

        self._table_model = OrderHistoryTableModel()
        self._build_ui()
        self._load_cached_data()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        summary_card = QWidget()
        summary_card.setObjectName("card")
        summary_layout = QHBoxLayout(summary_card)
        summary_layout.setContentsMargins(14, 10, 14, 10)

        self.lbl_email = QLabel(f"Tài khoản: <b>{self._identifier}</b>")
        self.lbl_total_orders = QLabel("Đơn hàng: <b>0</b>")
        self.lbl_total_spent = QLabel("Tổng chi tiêu: <b>$0.00</b>")
        self.lbl_total_robux = QLabel("Tổng Robux: <b>0</b>")

        summary_layout.addWidget(self.lbl_email)
        summary_layout.addStretch()
        summary_layout.addWidget(self.lbl_total_orders)
        summary_layout.addSpacing(16)
        summary_layout.addWidget(self.lbl_total_spent)
        summary_layout.addSpacing(16)
        summary_layout.addWidget(self.lbl_total_robux)
        summary_layout.addSpacing(20)

        self.btn_sync = QPushButton("Đồng bộ")
        self.btn_sync.setObjectName("purple")
        self.btn_sync.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sync.setToolTip("Đồng bộ lịch sử giao dịch mới nhất từ Microsoft")
        self.btn_sync.clicked.connect(self._sync_from_microsoft)
        summary_layout.addWidget(self.btn_sync)

        layout.addWidget(summary_card)

        self.table_view = QTableView()
        self.table_view.setModel(self._table_model)
        self.table_view.setAlternatingRowColors(True)
        self.table_view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table_view.setSelectionMode(QTableView.SelectionMode.SingleSelection)

        header = self.table_view.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table_view)

        bottom_bar = QHBoxLayout()
        self.status_label = QLabel("")
        bottom_bar.addWidget(self.status_label)
        bottom_bar.addStretch()

        btn_close = QPushButton("Đóng")
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.clicked.connect(self.accept)
        bottom_bar.addWidget(btn_close)
        layout.addLayout(bottom_bar)

    def _load_cached_data(self) -> None:
        orders = self._order_service.get_order_history(self._account_id)
        self._table_model.set_orders(orders)
        self._update_summary(orders)
        self.status_label.setText(f"Đã tải {len(orders)} đơn hàng từ bộ nhớ cục bộ.")

    @staticmethod
    def _format_currency_totals(orders: list[OrderTransactionDTO]) -> str:
        totals: dict[str, float] = {}
        for order in orders:
            currency = order.currency.strip().upper() or "USD"
            totals[currency] = totals.get(currency, 0.0) + order.amount
        if not totals:
            return "0.00 USD"
        return ", ".join(f"{amount:.2f} {currency}" for currency, amount in sorted(totals.items()))

    def _update_summary(self, orders: list[OrderTransactionDTO]) -> None:
        total_orders = len(orders)
        total_robux = 0
        for order in orders:
            for item in order.line_items:
                if (
                    item.classified_type == TransactionProductType.ROBUX
                    and item.robux_amount is not None
                ):
                    total_robux += item.robux_amount * item.quantity

        self.lbl_total_orders.setText(f"Đơn hàng: <b>{total_orders}</b>")
        self.lbl_total_spent.setText(
            f"Tổng chi tiêu: <b>{self._format_currency_totals(orders)}</b>"
        )
        self.lbl_total_robux.setText(f"Tổng Robux: <b>{total_robux:,}</b>")

    def _sync_from_microsoft(self) -> None:
        self.btn_sync.setEnabled(False)
        self.status_label.setText("Đang đồng bộ giao dịch từ máy chủ Microsoft...")

        worker = OrderHistorySyncWorker(self._order_service, self._account_id)
        worker.signals.finished.connect(self._on_sync_finished)
        worker.signals.failed.connect(self._on_sync_failed)
        self._thread_pool.start(worker)

    def _on_sync_finished(self, orders: list[OrderTransactionDTO]) -> None:
        self.btn_sync.setEnabled(True)
        self._table_model.set_orders(orders)
        self._update_summary(orders)
        self.status_label.setText(f"Đồng bộ thành công! Nhận được {len(orders)} giao dịch từ MS.")

    def _on_sync_failed(self, error_message: str) -> None:
        self.btn_sync.setEnabled(True)
        self.status_label.setText("Đồng bộ thất bại.")
        QMessageBox.warning(
            self,
            "Đồng bộ thất bại",
            f"Không thể lấy lịch sử giao dịch từ Microsoft:\n{error_message}",
        )

"""Virtualized account table model."""

from collections.abc import Sequence
from typing import override

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
)

from xbox_manager.core.dto import AccountListItemDTO


class AccountTableModel(QAbstractTableModel):
    """Present one paginated account page to a QTableView."""

    HEADERS = (
        "Tên Tài khoản",
        "Quốc gia",
        "Số dư / Giới hạn",
        "Thuộc tính",
        "Thao tác",
    )

    def __init__(self) -> None:
        super().__init__()
        self._items: list[AccountListItemDTO] = []

    @override
    def rowCount(
        self,
        parent: QModelIndex | QPersistentModelIndex | None = None,
    ) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self._items)

    @override
    def columnCount(
        self,
        parent: QModelIndex | QPersistentModelIndex | None = None,
    ) -> int:
        if parent is not None and parent.isValid():
            return 0
        return len(self.HEADERS)

    @override
    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> str | None:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    @override
    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object | None:
        if not index.isValid() or not (0 <= index.row() < len(self._items)):
            return None
        item = self._items[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return self._display_value(item, index.column())
        if role == Qt.ItemDataRole.UserRole:
            return item
        if role == Qt.ItemDataRole.TextAlignmentRole and index.column() == 2:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        return None

    def set_items(self, items: Sequence[AccountListItemDTO]) -> None:
        self.beginResetModel()
        self._items = list(items)
        self.endResetModel()

    def item_at(self, row: int) -> AccountListItemDTO:
        return self._items[row]

    @staticmethod
    def _display_value(item: AccountListItemDTO, column: int) -> str:
        if column == 0:
            return item.display_name or item.identifier
        if column == 1:
            return item.country or "—"
        if column == 2:
            amount = "—" if item.balance_amount is None else f"{item.balance_amount:g}"
            return f"{amount} / 1000 {item.balance_currency or ''}".strip()
        if column == 3:
            return item.updated_at.astimezone().strftime("%Y-%m-%d %H:%M")
        return "Xóa"

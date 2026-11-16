"""Qt table model for mail server configuration rows."""

from collections.abc import Sequence
from typing import Any, override

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt

from xbox_manager.core.dto import (
    MailConnectionTestResult,
    MailServerConfigListItemDTO,
)

_ROOT_INDEX = QModelIndex()


class MailServerConfigTableModel(QAbstractTableModel):
    """Display mail server configurations with in-session connection results."""

    HEADERS: Sequence[str] = (
        "Domain",
        "IMAP Host",
        "Port",
        "SSL",
        "Trạng thái",
        "Thao tác",
    )

    ConfigIdRole = Qt.ItemDataRole.UserRole + 1
    EnabledRole = Qt.ItemDataRole.UserRole + 2
    TestStateRole = Qt.ItemDataRole.UserRole + 3
    TestResultRole = Qt.ItemDataRole.UserRole + 4
    CredentialCountRole = Qt.ItemDataRole.UserRole + 5

    def __init__(
        self,
        items: Sequence[MailServerConfigListItemDTO] | None = None,
    ) -> None:
        super().__init__()
        self._items: list[MailServerConfigListItemDTO] = list(items or [])
        self._test_states: dict[int, str] = {}
        self._test_results: dict[int, MailConnectionTestResult] = {}

    def set_items(self, items: Sequence[MailServerConfigListItemDTO]) -> None:
        self.beginResetModel()
        self._items = list(items)
        valid_ids = {item.id for item in self._items}
        self._test_states = {
            key: state for key, state in self._test_states.items() if key in valid_ids
        }
        self._test_results = {
            key: result for key, result in self._test_results.items() if key in valid_ids
        }
        self.endResetModel()

    def item_at(self, row: int) -> MailServerConfigListItemDTO:
        return self._items[row]

    def set_testing(self, config_id: int) -> None:
        self._test_states[config_id] = "running"
        self._test_results.pop(config_id, None)
        self._touch_row(config_id)

    def set_test_result(self, config_id: int, result: MailConnectionTestResult) -> None:
        self._test_states[config_id] = "success" if result.ok else "failed"
        self._test_results[config_id] = result
        self._touch_row(config_id)

    def clear_test(self, config_id: int) -> None:
        self._test_states.pop(config_id, None)
        self._test_results.pop(config_id, None)
        self._touch_row(config_id)

    def _row_for(self, config_id: int) -> int | None:
        return next(
            (row for row, item in enumerate(self._items) if item.id == config_id),
            None,
        )

    def _touch_row(self, config_id: int) -> None:
        row = self._row_for(config_id)
        if row is None:
            return
        self.dataChanged.emit(
            self.index(row, 4),
            self.index(row, 5),
            [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole],
        )

    @override
    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = _ROOT_INDEX) -> int:
        if parent.isValid():
            return 0
        return len(self._items)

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
    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def _status_text(self, item: MailServerConfigListItemDTO) -> str:
        base = "● Bật" if item.enabled else "○ Tắt"
        state = self._test_states.get(item.id)
        result = self._test_results.get(item.id)
        if state == "running":
            return f"{base}\nĐang kiểm tra..."
        if state == "success" and result is not None:
            latency = result.latency_ms if result.latency_ms is not None else 0
            return f"{base}\n✓ {latency} ms"
        if state == "failed" and result is not None:
            code = result.error_code.value.upper() if result.error_code is not None else "LỖI"
            return f"{base}\n✗ {code}"
        return base

    def _status_tooltip(self, item: MailServerConfigListItemDTO) -> str:
        result = self._test_results.get(item.id)
        if self._test_states.get(item.id) == "running":
            return "Đang kiểm tra kết nối tới máy chủ IMAP."
        if result is None:
            return "Bật hoặc tắt cấu hình này bằng cách nhấp vào ô trạng thái."
        if result.ok:
            latency = result.latency_ms if result.latency_ms is not None else 0
            return f"Kết nối thành công · {latency} ms"
        return result.error_message or "Kết nối thất bại."

    @override
    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if not index.isValid() or not 0 <= index.row() < len(self._items):
            return None
        item = self._items[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return item.domain
            if column == 1:
                return item.mail_host
            if column == 2:
                return str(item.port)
            if column == 3:
                return "🔒 Có"
            if column == 4:
                return self._status_text(item)
            if column == 5:
                return ""
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if column == 2:
                return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            if column == 3:
                return Qt.AlignmentFlag.AlignCenter
            return Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == 0 and item.credential_count > 0:
                return f"{item.credential_count} tài khoản đang dùng miền này."
            if column == 4:
                return self._status_tooltip(item)
            if column == 5:
                return "Kiểm tra kết nối, sửa hoặc xóa cấu hình."
            return None
        if role == self.ConfigIdRole:
            return item.id
        if role == self.EnabledRole:
            return item.enabled
        if role == self.TestStateRole:
            return self._test_states.get(item.id)
        if role == self.TestResultRole:
            return self._test_results.get(item.id)
        if role == self.CredentialCountRole:
            return item.credential_count
        return None

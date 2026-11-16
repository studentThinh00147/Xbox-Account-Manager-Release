"""Virtualized account table model."""

from collections.abc import Sequence
from dataclasses import replace
from typing import ClassVar, override

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QPen, QPixmap

from xbox_manager.core.dto import AccountListItemDTO
from xbox_manager.core.entities import Account
from xbox_manager.core.value_objects import SyncStatus, ViewState


class _LazyIconDict(dict[ViewState, QIcon]):
    """Flyweight cache for ViewState QIcon instances."""

    def __init__(self, color_map: dict[ViewState, QColor]) -> None:
        super().__init__()
        self._color_map = color_map

    def __missing__(self, key: ViewState) -> QIcon:
        pixmap = QPixmap(10, 10)
        pixmap.fill(self._color_map[key])
        icon = QIcon(pixmap)
        self[key] = icon
        return icon

    def __contains__(self, key: object) -> bool:
        if isinstance(key, ViewState) and key in self._color_map:
            _ = self[key]
            return True
        return super().__contains__(key)


class AccountTableModel(QAbstractTableModel):
    """Present one paginated account page to a QTableView."""

    selection_changed = Signal(object)
    HEADERS = (
        "",
        "Email",
        "Mail Khôi phục / 2FA",
        "Tên hiển thị",
        "Quốc gia",
        "Số dư",
        "Trạng thái",
        "Thao tác",
    )
    STATE_LABELS: ClassVar[dict[ViewState, str]] = {
        ViewState.FRESH: "TỐT",
        ViewState.STALE: "CŨ",
        ViewState.NEEDS_REAUTH: "CẦN XÁC THỰC",
        ViewState.ERROR: "LỖI",
        ViewState.NO_DATA: "CHƯA CHECK",
        ViewState.SYNCING: "ĐANG CHECK",
        ViewState.REQUIRES_2FA: "2FA",
        ViewState.OTP_TIMEOUT: "LỖI OTP",
        ViewState.IP_RATE_LIMITED: "IP BAN",
        ViewState.ACCOUNT_LOCKED: "BLOCK",
        ViewState.INVALID_CREDENTIALS: "SAI PASS",
    }
    STATE_COLORS: ClassVar[dict[ViewState, str]] = {
        ViewState.FRESH: "#18794e",
        ViewState.STALE: "#8a5a00",
        ViewState.NEEDS_REAUTH: "#a64b00",
        ViewState.ERROR: "#b42318",
        ViewState.NO_DATA: "#667085",
        ViewState.SYNCING: "#175cd3",
        ViewState.REQUIRES_2FA: "#b54708",
        ViewState.OTP_TIMEOUT: "#d92d20",
        ViewState.IP_RATE_LIMITED: "#c4320a",
        ViewState.ACCOUNT_LOCKED: "#b42318",
        ViewState.INVALID_CREDENTIALS: "#d92d20",
    }
    STATE_QCOLORS: ClassVar[dict[ViewState, QColor]] = {
        state: QColor(hex_code) for state, hex_code in STATE_COLORS.items()
    }
    STATE_BRUSHES: ClassVar[dict[ViewState, QBrush]] = {
        state: QBrush(color) for state, color in STATE_QCOLORS.items()
    }
    STATE_PENS: ClassVar[dict[ViewState, QPen]] = {
        state: QPen(color) for state, color in STATE_QCOLORS.items()
    }
    STATE_ICONS: ClassVar[dict[ViewState, QIcon]] = _LazyIconDict(STATE_QCOLORS)

    def __init__(self) -> None:
        super().__init__()
        self._items: list[AccountListItemDTO] = []
        self._id_to_row: dict[int, int] = {}
        self._selected_ids: set[int] = set()

    @override
    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self._items)

    @override
    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.HEADERS)

    @override
    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object | None:
        if orientation == Qt.Orientation.Horizontal and section == 0:
            if role == Qt.ItemDataRole.CheckStateRole:
                return self.visible_check_state
            if role == Qt.ItemDataRole.ToolTipRole:
                return "Chọn hoặc bỏ chọn tất cả tài khoản trên trang hiện tại"
        if (
            orientation == Qt.Orientation.Horizontal
            and role == Qt.ItemDataRole.DisplayRole
            and 0 <= section < len(self.HEADERS)
        ):
            return self.HEADERS[section]
        return None

    @property
    def visible_check_state(self) -> Qt.CheckState:
        selected = sum(item.id in self._selected_ids for item in self._items)
        if selected == 0:
            return Qt.CheckState.Unchecked
        if selected == len(self._items):
            return Qt.CheckState.Checked
        return Qt.CheckState.PartiallyChecked

    def toggle_visible_selection(self) -> None:
        select_all = self.visible_check_state != Qt.CheckState.Checked
        for item in self._items:
            if select_all:
                self._selected_ids.add(item.id)
            else:
                self._selected_ids.discard(item.id)
        if self._items:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._items) - 1, 0),
                [Qt.ItemDataRole.CheckStateRole],
            )
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, 0)
        self.selection_changed.emit(self.selected_account_ids)

    @override
    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object | None:
        if not index.isValid() or not 0 <= index.row() < len(self._items):
            return None
        item = self._items[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.UserRole:
            return item
        if role == Qt.ItemDataRole.CheckStateRole and column == 0:
            return (
                Qt.CheckState.Checked if item.id in self._selected_ids else Qt.CheckState.Unchecked
            )
        if role == Qt.ItemDataRole.DisplayRole:
            return self._display_value(item, column)
        if column == 6 and role == Qt.ItemDataRole.ForegroundRole:
            return self.STATE_QCOLORS[item.view_state]
        if column == 6 and role == Qt.ItemDataRole.DecorationRole:
            return self.STATE_ICONS[item.view_state]
        if column == 6 and role == Qt.ItemDataRole.ToolTipRole:
            return self._tooltip_value(item)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if column == 0 or column == 4:
                return Qt.AlignmentFlag.AlignCenter
            if column == 5:
                return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        return None

    @override
    def setData(
        self,
        index: QModelIndex | QPersistentModelIndex,
        value: object,
        role: int = Qt.ItemDataRole.EditRole,
    ) -> bool:
        if not index.isValid() or index.column() != 0 or role != Qt.ItemDataRole.CheckStateRole:
            return False
        account_id = self._items[index.row()].id
        if self._is_checked_state(value):
            self._selected_ids.add(account_id)
        else:
            self._selected_ids.discard(account_id)
        self.dataChanged.emit(index, index, [Qt.ItemDataRole.CheckStateRole])
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, 0)
        self.selection_changed.emit(self.selected_account_ids)
        return True

    @staticmethod
    def _is_checked_state(value: object) -> bool:
        if isinstance(value, Qt.CheckState):
            return value == Qt.CheckState.Checked
        if isinstance(value, int):
            return value == int(Qt.CheckState.Checked.value)
        return False

    @override
    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        flags = super().flags(index)
        if index.isValid() and index.column() == 0:
            return flags | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
        return flags

    def set_items(self, items: Sequence[AccountListItemDTO]) -> None:
        self.beginResetModel()
        self._items = list(items)
        self._id_to_row = {item.id: idx for idx, item in enumerate(self._items)}
        valid_ids = set(self._id_to_row.keys())
        self._selected_ids.intersection_update(valid_ids)
        self.endResetModel()
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, 0)
        self.selection_changed.emit(self.selected_account_ids)

    def item_at(self, row: int) -> AccountListItemDTO:
        return self._items[row]

    @property
    def selected_account_ids(self) -> set[int]:
        return set(self._selected_ids)

    def clear_selection(self) -> None:
        if not self._selected_ids:
            return
        self._selected_ids.clear()
        if self._items:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._items) - 1, 0),
                [Qt.ItemDataRole.CheckStateRole],
            )
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, 0)
        self.selection_changed.emit(set())

    def update_item(self, item: AccountListItemDTO) -> None:
        row = self._id_to_row.get(item.id)
        if row is None:
            for idx, current in enumerate(self._items):
                if current.id == item.id:
                    row = idx
                    self._id_to_row[item.id] = idx
                    break
        if row is not None:
            self._items[row] = item
            left = self.index(row, 0)
            right = self.index(row, len(self.HEADERS) - 1)
            self.dataChanged.emit(left, right)

    def mark_syncing(self, account_ids: Sequence[int]) -> None:
        if not account_ids:
            return
        affected_rows: list[int] = []
        for account_id in set(account_ids):
            row = self._id_to_row.get(account_id)
            if row is None:
                continue
            item = self._items[row]
            if item.last_sync_status == SyncStatus.SYNCING:
                continue
            self._items[row] = replace(item, last_sync_status=SyncStatus.SYNCING)
            affected_rows.append(row)
        if not affected_rows:
            return
        left = self.index(min(affected_rows), 5)
        right = self.index(max(affected_rows), 7)
        self.dataChanged.emit(
            left,
            right,
            [
                Qt.ItemDataRole.DisplayRole,
                Qt.ItemDataRole.DecorationRole,
                Qt.ItemDataRole.ForegroundRole,
                Qt.ItemDataRole.ToolTipRole,
                Qt.ItemDataRole.UserRole,
            ],
        )

    def update_items_batch(self, items: Sequence[AccountListItemDTO | Account]) -> None:
        if not items:
            return
        affected_rows: list[int] = []
        for item in items:
            account_id = item.id if item.id is not None else -1
            row = self._id_to_row.get(account_id)
            if row is not None:
                if isinstance(item, AccountListItemDTO):
                    self._items[row] = item
                else:
                    existing = self._items[row]
                    self._items[row] = AccountListItemDTO(
                        id=existing.id,
                        identifier=item.identifier or existing.identifier,
                        display_name=item.display_name
                        if item.display_name is not None
                        else existing.display_name,
                        tags=item.tags if item.tags is not None else existing.tags,
                        auth_state=item.auth_state,
                        balance_amount=item.balance_amount,
                        balance_currency=item.balance_currency,
                        balance_updated_at=item.balance_updated_at,
                        last_sync_status=item.last_sync_status,
                        created_at=existing.created_at,
                        updated_at=item.updated_at,
                        has_password=existing.has_password,
                        has_token=existing.has_token,
                        country=item.country if item.country is not None else existing.country,
                        last_error_code=item.last_error_code,
                        last_error_message=item.last_error_message,
                        mailbox_address=existing.mailbox_address,
                    )
                affected_rows.append(row)
        if not affected_rows:
            return
        min_row = min(affected_rows)
        max_row = max(affected_rows)
        left = self.index(min_row, 1)
        right = self.index(max_row, 6)
        self.dataChanged.emit(
            left,
            right,
            [
                Qt.ItemDataRole.DisplayRole,
                Qt.ItemDataRole.DecorationRole,
                Qt.ItemDataRole.ForegroundRole,
                Qt.ItemDataRole.ToolTipRole,
                Qt.ItemDataRole.UserRole,
            ],
        )

    @staticmethod
    def _tooltip_value(item: AccountListItemDTO) -> str:
        updated = item.balance_updated_at or item.updated_at
        state = item.view_state
        updated_text = updated.astimezone().strftime("%Y-%m-%d %H:%M")
        lines = [
            f"Trạng thái: {AccountTableModel.STATE_LABELS[state]}",
            f"Lần cập nhật: {updated_text}",
        ]
        if item.balance_amount is not None:
            lines.append(
                f"Số dư gần nhất: {item.balance_amount:,.2f} {item.balance_currency or ''}".rstrip()
            )
        guidance = {
            ViewState.FRESH: "Số dư đã được cập nhật gần đây.",
            ViewState.STALE: "Số dư đã cũ hoặc lần kiểm tra gần nhất thất bại. Hãy kiểm tra lại.",
            ViewState.NEEDS_REAUTH: "Phiên đăng nhập hết hạn. Hãy đăng nhập lại tài khoản.",
            ViewState.ERROR: "Không thể kiểm tra tài khoản. Hãy thử lại sau.",
            ViewState.NO_DATA: "Chưa có dữ liệu số dư. Hãy chạy kiểm tra tài khoản.",
            ViewState.SYNCING: "Đang kiểm tra số dư, vui lòng chờ.",
            ViewState.REQUIRES_2FA: "Cần xác thực 2 lớp. Cấu hình email nhận mã OTP rồi thử lại.",
            ViewState.OTP_TIMEOUT: (
                "Không nhận được mã OTP từ hòm thư phụ hoặc mail phụ bị lệch/sai mật khẩu."
            ),
            ViewState.IP_RATE_LIMITED: "IP bị giới hạn đăng nhập. Hãy chờ rồi thử lại sau.",
            ViewState.ACCOUNT_LOCKED: "Microsoft đã khóa hoặc yêu cầu khôi phục tài khoản.",
            ViewState.INVALID_CREDENTIALS: (
                "Mật khẩu không chính xác. Hãy cập nhật mật khẩu đã lưu."
            ),
        }
        lines.append(guidance[state])
        if item.last_error_message:
            lines.append(f"Chi tiết: {item.last_error_message}")
        return "\n".join(lines)

    @staticmethod
    def _display_value(item: AccountListItemDTO, column: int) -> str:
        if column == 1:
            return item.identifier
        if column == 2:
            return item.mailbox_address or "—"
        if column == 3:
            return item.display_name or "—"
        if column == 4:
            return item.country or "—"
        if column == 5:
            return (
                "—"
                if item.balance_amount is None
                else f"{item.balance_amount:,.2f} {item.balance_currency or ''}".strip()
            )
        if column == 6:
            return AccountTableModel.STATE_LABELS[item.view_state]
        return "" if column in (0, 7) else "—"

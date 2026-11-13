"""Main account management window and its dialogs."""

from collections.abc import Iterable
from functools import partial
from pathlib import Path
from typing import Any, ClassVar, override

from PySide6.QtCore import (
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    QRect,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QCloseEvent,
    QColor,
    QFont,
    QFontMetrics,
    QHelpEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionButton,
    QStyleOptionViewItem,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from xbox_manager.core.dto import UNSET, AccountCreateDTO, AccountListItemDTO, AccountUpdateDTO
from xbox_manager.core.entities import Account
from xbox_manager.core.exceptions import (
    AccountDuplicateError,
    AccountLimitExceededError,
    ValidationError,
)
from xbox_manager.core.protocols import OrderHistoryUseCaseProtocol
from xbox_manager.core.value_objects import AccountSortField, ViewState
from xbox_manager.services.account_service import AccountService
from xbox_manager.services.balance_check_service import BalanceCheckService
from xbox_manager.ui.viewmodels.account_view_model import AccountViewModel
from xbox_manager.ui.views.order_history_dialog import OrderHistoryDialog
from xbox_manager.ui.workers.balance_check_worker import BalanceCheckWorker

STYLE = """
QMainWindow, QWidget { background: #f3f5f8; color: #1d2939; font-family: "Segoe UI"; }
QWidget#card { background: #ffffff; border: 1px solid #e4e7ec; border-radius: 8px; }
QLineEdit, QComboBox, QPlainTextEdit {
    min-height: 34px; border: 1px solid #d0d5dd; border-radius: 5px;
    padding: 4px 9px; background: #ffffff; color: #1d2939;
}
QPushButton {
    min-height: 34px; padding: 0 14px; border: 1px solid #d0d5dd;
    border-radius: 5px; background: #ffffff; color: #1d2939;
}
QPushButton#primary {
    background: #155eef; border-color: #155eef; color: #ffffff;
    font-weight: 600;
}
QPushButton#danger {
    background: #b42318; border-color: #b42318; color: #ffffff;
    font-weight: 600;
}
QPushButton#success {
    background: #067647; border-color: #067647; color: #ffffff;
    font-weight: 600;
}
QPushButton#purple {
    background: #7f56d9; border-color: #7f56d9; color: #ffffff;
    font-weight: 600;
}
QPushButton#teal {
    background: #0e9384; border-color: #0e9384; color: #ffffff;
    font-weight: 600;
}
QPushButton#secondary {
    background: #ffffff; border-color: #d0d5dd; color: #344054;
    font-weight: 600;
}
QPushButton:hover { border-color: #98a2b3; background: #f9fafb; }
QPushButton#primary:hover { background: #004eeb; border-color: #004eeb; }
QPushButton#danger:hover { background: #912018; border-color: #912018; }
QPushButton#success:hover { background: #05603a; border-color: #05603a; }
QPushButton#purple:hover { background: #6941c6; border-color: #6941c6; }
QPushButton#teal:hover { background: #0b7a6d; border-color: #0b7a6d; }
QPushButton#secondary:hover { background: #f9fafb; border-color: #98a2b3; }
QPushButton:pressed { background: #e4e7ec; }
QPushButton#primary:pressed { background: #003fbe; }
QPushButton#danger:pressed { background: #7a271a; }
QPushButton#success:pressed { background: #044e2e; }
QPushButton#purple:pressed { background: #53389e; }
QPushButton#teal:pressed { background: #0a6e62; }
QPushButton#secondary:pressed { background: #f2f4f7; border-color: #98a2b3; }
QPushButton:disabled { color: #98a2b3; background: #f2f4f7; border-color: #eaecf0; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus, QPlainTextEdit:focus {
    border: 2px solid #2e90fa;
}
QTableView {
    background: #ffffff; border: 0; gridline-color: #eaecf0;
    selection-background-color: #dbeafe; selection-color: #0f172a;
    alternate-background-color: #f9fafb;
}
QHeaderView::section {
    background: #f9fafb; color: #475467; font-weight: 600;
    padding: 10px 8px; border: 0; border-bottom: 1px solid #eaecf0;
}
QTableView::item { padding: 8px; border-bottom: 1px solid #f2f4f7; }
QTableView::item:selected { background-color: #dbeafe; color: #0f172a; }
QTableView::item:selected:hover { background-color: #bfdbfe; color: #0f172a; }
QDialog { background: #ffffff; }
"""


class AccountDialog(QDialog):
    """Validated account editor."""

    def __init__(self, parent: QWidget | None = None, title: str = "Thêm tài khoản") -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(360)
        self.identifier = QLineEdit()
        self.display_name = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.identifier.setPlaceholderText("name@example.com")
        self.identifier.setToolTip("Địa chỉ email bắt buộc để định danh tài khoản")
        self.display_name.setPlaceholderText("Tên hiển thị (không bắt buộc)")
        self.password.setPlaceholderText(
            "Để trống để giữ mật khẩu đã lưu"
            if title.startswith("Sửa")
            else "Nhập mật khẩu tài khoản"
        )
        email_label = QLabel('Email <span style="color: #d92d20;">*</span>')
        email_label.setToolTip("Địa chỉ email bắt buộc để định danh tài khoản")
        form = QFormLayout(self)
        form.setContentsMargins(24, 20, 24, 20)
        form.addRow(email_label, self.identifier)
        form.addRow("Mật khẩu", self.password)
        form.addRow("Tên hiển thị", self.display_name)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save
        )
        buttons.accepted.connect(self._validate)
        buttons.rejected.connect(self.reject)
        for button in buttons.buttons():
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        form.addRow(buttons)

    def _validate(self) -> None:
        identifier = self.identifier.text().strip()
        if not identifier:
            QMessageBox.warning(self, "Thiếu email", "Vui lòng nhập địa chỉ email bắt buộc.")
            self.identifier.setFocus()
            return
        local_part, separator, domain = identifier.partition("@")
        if (
            separator != "@"
            or not local_part
            or not domain
            or any(character.isspace() for character in identifier)
            or len(identifier) > 320
        ):
            QMessageBox.warning(self, "Email không hợp lệ", "Nhập địa chỉ email hợp lệ.")
            self.identifier.setFocus()
            return
        if self.password.text() and len(self.password.text()) > 1024:
            QMessageBox.warning(self, "Mật khẩu không hợp lệ", "Mật khẩu vượt quá 1024 ký tự.")
            self.password.setFocus()
            return
        self.accept()


class BulkImportDialog(QDialog):
    """Collect credentials from pasted text or a text/CSV file."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Nhập tài khoản hàng loạt")
        self.resize(620, 440)
        layout = QVBoxLayout(self)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText(
            "email:mật khẩu, mỗi tài khoản một dòng\nVí dụ: name@example.com:password"
        )
        self.file_button = QPushButton("Chọn tệp .txt hoặc .csv")
        self.file_button.setToolTip("Chọn tệp có định dạng email:mật khẩu, mỗi tài khoản một dòng")
        self.file_button.setCursor(Qt.CursorShape.PointingHandCursor)
        delimiter_layout = QHBoxLayout()
        delimiter_label = QLabel("Dấu phân cách:")
        self.delimiter_combo = QComboBox()
        self.delimiter_combo.addItems(
            (
                "Dấu phẩy (,)",
                "Dấu chấm phẩy (;)",
                "Dấu gạch đứng (|)",
                "Tab",
                "4 dấu gạch ngang (----)",
                "Dấu gạch chéo (/)",
            )
        )
        self.delimiter_combo.setCurrentIndex(-1)
        self.delimiter_combo.setPlaceholderText("Tự động (khoảng trắng)")
        self.delimiter_combo.setToolTip("Chọn ký tự phân cách giữa các trường dữ liệu")
        self.delimiter_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        delimiter_layout.addWidget(delimiter_label)
        delimiter_layout.addWidget(self.delimiter_combo)
        delimiter_layout.addStretch()
        self.result_label = QLabel("")
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Ok
        )
        self.file_button.clicked.connect(self._choose_file)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        for button in buttons.buttons():
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        delimiter_layout.addWidget(buttons)
        layout.addWidget(self.file_button)
        layout.addWidget(self.text, 1)
        layout.addWidget(self.result_label)
        layout.addLayout(delimiter_layout)

    def lines(self) -> list[str]:
        return self.text.toPlainText().splitlines()

    def selected_delimiter(self) -> str | None:
        mapping = {
            0: ",",
            1: ";",
            2: "|",
            3: "\t",
            4: "----",
            5: "/",
        }
        return mapping.get(self.delimiter_combo.currentIndex())

    def _choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Chọn danh sách tài khoản", "", "Text/CSV (*.txt *.csv)"
        )
        if path:
            try:
                with Path(path).open(encoding="utf-8-sig") as file:
                    self.text.setPlainText(file.read())
            except OSError as error:
                QMessageBox.warning(self, "Không thể đọc tệp", str(error))


class ActionItemDelegate(QStyledItemDelegate):
    """Paint compact row actions and emit the activated action."""

    action_triggered = Signal(int, str)
    ACTIONS = (
        ("Số dư", "check", "Kiểm tra số dư tài khoản", "#067647"),
        ("Lịch sử", "history", "Xem lịch sử đơn hàng", "#7f56d9"),
        ("Sửa", "edit", "Sửa thông tin tài khoản", "#3538cd"),
        ("Xóa", "delete", "Xóa tài khoản", "#dc2626"),
    )
    NORMAL_COLORS: ClassVar[tuple[QColor, ...]] = (
        QColor("#067647"),
        QColor("#7f56d9"),
        QColor("#3538cd"),
        QColor("#dc2626"),
    )
    NORMAL_BRUSHES: ClassVar[tuple[QBrush, ...]] = (
        QBrush(NORMAL_COLORS[0]),
        QBrush(NORMAL_COLORS[1]),
        QBrush(NORMAL_COLORS[2]),
        QBrush(NORMAL_COLORS[3]),
    )
    HOVER_COLORS: ClassVar[tuple[QColor, ...]] = (
        QColor("#1849a9"),
        QColor("#6941c6"),
        QColor("#292b9f"),
        QColor("#b91c1c"),
    )
    HOVER_BRUSHES: ClassVar[tuple[QBrush, ...]] = (
        QBrush(HOVER_COLORS[0]),
        QBrush(HOVER_COLORS[1]),
        QBrush(HOVER_COLORS[2]),
        QBrush(HOVER_COLORS[3]),
    )
    PRESSED_COLOR: ClassVar[QColor] = QColor("#101828")
    PRESSED_BRUSH: ClassVar[QBrush] = QBrush(PRESSED_COLOR)
    TEXT_COLOR: ClassVar[QColor] = QColor("#ffffff")
    TEXT_PEN: ClassVar[QPen] = QPen(TEXT_COLOR)
    NO_PEN: ClassVar[QPen] = QPen(Qt.PenStyle.NoPen)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._hovered: tuple[int, int] | None = None
        self._pressed: tuple[int, int] | None = None
        self._font = QFont("Segoe UI", 9)
        self._cached_font_metrics: QFontMetrics | None = None

    @property
    def font_metrics(self) -> QFontMetrics:
        if self._cached_font_metrics is None:
            self._cached_font_metrics = QFontMetrics(self._font)
        return self._cached_font_metrics

    @classmethod
    def _button_rects(cls, rect: QRect) -> list[QRect]:
        gap = 4
        margin = 4
        count = len(cls.ACTIONS)
        available = max(0, rect.width() - margin * 2 - gap * (count - 1))
        width = available // count
        return [
            QRect(
                rect.x() + margin + position * (width + gap),
                rect.y() + 7,
                width,
                rect.height() - 14,
            )
            for position in range(count)
        ]

    @override
    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        painter.save()
        rect = option.rect
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self._font)
        row = index.row()
        button_rects = self._button_rects(rect)
        for position, (label, _, _, _) in enumerate(self.ACTIONS):
            button_rect = button_rects[position]
            if self._pressed == (row, position):
                brush = self.PRESSED_BRUSH
            elif self._hovered == (row, position):
                brush = self.HOVER_BRUSHES[position]
            else:
                brush = self.NORMAL_BRUSHES[position]
            painter.setPen(self.NO_PEN)
            painter.setBrush(brush)
            painter.drawRoundedRect(button_rect, 6, 6)
            painter.setPen(self.TEXT_PEN)
            painter.drawText(button_rect, Qt.AlignmentFlag.AlignCenter, label)
        painter.restore()

    @override
    def editorEvent(
        self,
        event: object,
        model: object,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        if isinstance(event, QHelpEvent):
            position = next(
                (
                    n
                    for n, rect in enumerate(self._button_rects(option.rect))
                    if rect.contains(event.pos())
                ),
                None,
            )
            if position is not None:
                from PySide6.QtWidgets import QToolTip

                QToolTip.showText(event.globalPos(), self.ACTIONS[position][2])
                return True
        if isinstance(event, QMouseEvent):
            position = next(
                (
                    n
                    for n, rect in enumerate(self._button_rects(option.rect))
                    if rect.contains(event.position().toPoint())
                ),
                None,
            )
            if event.type() == QMouseEvent.Type.MouseMove:
                self._hovered = (index.row(), position) if position is not None else None
                if option.widget is not None:
                    option.widget.setCursor(
                        Qt.CursorShape.PointingHandCursor
                        if position is not None
                        else Qt.CursorShape.ArrowCursor
                    )
                    option.widget.update(option.rect)
                return position is not None
            if (
                event.type() == QMouseEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self._pressed = (index.row(), position) if position is not None else None
                if option.widget is not None:
                    option.widget.update(option.rect)
                return position is not None
            if event.type() == QMouseEvent.Type.MouseButtonRelease:
                pressed = self._pressed
                self._pressed = None
                if option.widget is not None:
                    option.widget.update(option.rect)
                if (
                    position is not None
                    and pressed == (index.row(), position)
                    and event.button() == Qt.MouseButton.LeftButton
                ):
                    self.action_triggered.emit(index.row(), self.ACTIONS[position][1])
                    return True
        return False


class SelectAllHeader(QHeaderView):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setSectionsClickable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    @override
    def paintSection(self, painter: QPainter, rect: QRect, logical_index: int) -> None:
        super().paintSection(painter, rect, logical_index)
        if logical_index != 0 or self.model() is None:
            return
        state = self.model().headerData(
            0, Qt.Orientation.Horizontal, Qt.ItemDataRole.CheckStateRole
        )
        option = QStyleOptionButton()
        option.rect = QRect(rect.center().x() - 8, rect.center().y() - 8, 16, 16)
        option.state = QStyle.StateFlag.State_Enabled
        if state == Qt.CheckState.Checked:
            option.state |= QStyle.StateFlag.State_On
        elif state == Qt.CheckState.PartiallyChecked:
            option.state |= QStyle.StateFlag.State_NoChange
        else:
            option.state |= QStyle.StateFlag.State_Off
        self.style().drawControl(QStyle.ControlElement.CE_CheckBox, option, painter, self)

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if (
            self.logicalIndexAt(event.position().toPoint()) == 0
            and event.button() == Qt.MouseButton.LeftButton
        ):
            model = self.model()
            if model is not None and hasattr(model, "toggle_visible_selection"):
                model.toggle_visible_selection()
            return
        super().mousePressEvent(event)

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return) and self.currentIndex() == 0:
            model = self.model()
            if model is not None and hasattr(model, "toggle_visible_selection"):
                model.toggle_visible_selection()
            return
        super().keyPressEvent(event)


class AccountWindow(QMainWindow):
    """Account list backed by injected application services."""

    def __init__(
        self,
        service: AccountService | None = None,
        parent: QWidget | None = None,
        balance_check_service: BalanceCheckService | None = None,
        order_history_service: OrderHistoryUseCaseProtocol | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Quản lý tài khoản")
        self.resize(1280, 760)
        self.setMinimumSize(900, 580)
        self.setStyleSheet(STYLE)
        self._service = service
        self._balance_service = balance_check_service
        self._order_history_service = order_history_service
        self.view_model = AccountViewModel(service)
        self._pressed_check_state: tuple[int, bool] | None = None
        self._checking_account_ids: set[int] = set()
        self._build_ui()
        self._connect_signals()
        self._load_countries()
        self.view_model.refresh()

    def _build_ui(self) -> None:
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        filters = QWidget()
        filters.setObjectName("card")
        filter_layout = QHBoxLayout(filters)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Tìm email, tên hoặc ghi chú...")
        self.search_input.setMinimumWidth(260)
        self.country_combo = QComboBox()
        self.country_combo.setToolTip("Lọc theo quốc gia")
        self.search_button = QPushButton("Tìm kiếm")
        self.search_button.setObjectName("primary")
        self.reset_button = QPushButton("Đặt lại")
        self.reload_button = QPushButton("Làm mới")
        self.reload_button.setObjectName("secondary")
        filter_widgets: tuple[QWidget, ...] = (
            QLabel("Tìm kiếm"),
            self.search_input,
            QLabel("Quốc gia"),
            self.country_combo,
            self.search_button,
            self.reset_button,
        )
        for widget in filter_widgets:
            filter_layout.addWidget(widget)
        filter_layout.addStretch()
        filter_layout.addWidget(self.reload_button)
        layout.addWidget(filters)
        card = QWidget()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        header = QHBoxLayout()
        header.addWidget(QLabel("Danh sách tài khoản"))
        header.addStretch()
        self.add_button = QPushButton("+ Thêm")
        self.add_button.setObjectName("primary")
        self.add_button.hide()
        self.import_button = QPushButton("Nhập hàng loạt")
        self.import_button.setObjectName("purple")
        self.bulk_delete_button = QPushButton("Xóa đã chọn")
        self.bulk_delete_button.setObjectName("danger")
        self.export_button = QPushButton("Xuất CSV")
        self.export_button.setObjectName("teal")
        self.balance_button = QPushButton("Kiểm tra số dư")
        self.balance_button.setObjectName("success")
        for button in (
            self.add_button,
            self.import_button,
            self.balance_button,
            self.bulk_delete_button,
            self.export_button,
        ):
            header.addWidget(button)
        card_layout.addLayout(header)
        self.table = QTableView()
        self.table.setModel(self.view_model.model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        header_view = SelectAllHeader(self.table)
        self.table.setHorizontalHeader(header_view)
        header_view.setMinimumSectionSize(40)
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header_view.resizeSection(0, 40)
        for column in (1, 2, 3, 4):
            header_view.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header_view.resizeSection(5, 140)
        header_view.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        header_view.resizeSection(6, 250)
        header_view.setStretchLastSection(False)
        self.table.setHorizontalScrollMode(QTableView.ScrollMode.ScrollPerPixel)
        self.table.viewport().setMouseTracking(True)
        self.table.setSortingEnabled(True)
        self.table.setColumnHidden(2, True)
        self.action_delegate = ActionItemDelegate(self.table)
        self.table.setItemDelegateForColumn(6, self.action_delegate)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.status_label = QLabel("Sẵn sàng")
        card_layout.addWidget(self.table, 1)
        card_layout.addWidget(self.progress)
        card_layout.addWidget(self.status_label)
        pager = QHBoxLayout()
        self.total_label = QLabel("Tổng 0")
        self.previous_button = QPushButton("<")
        self.page_label = QLabel("1 / 1")
        self.next_button = QPushButton(">")
        self.page_size = QComboBox()
        for size in (20, 50, 100, 200):
            self.page_size.addItem(f"{size} / trang", size)
        self.page_size.setCurrentIndex(0)
        self.search_input.setToolTip("Tìm theo email, tên hiển thị hoặc ghi chú")
        self.search_button.setToolTip("Áp dụng tìm kiếm và bộ lọc")
        self.reset_button.setToolTip("Xóa nội dung tìm kiếm và bộ lọc")
        self.reload_button.setToolTip("Làm mới danh sách tài khoản và quốc gia")
        self.add_button.setToolTip("Thêm một tài khoản")
        self.import_button.setToolTip("Nhập nhiều tài khoản từ văn bản hoặc tệp CSV")
        self.export_button.setToolTip("Xuất các tài khoản đang hiển thị ra CSV")
        self.previous_button.setAccessibleName("Trang trước")
        self.previous_button.setToolTip("Trang trước")
        self.next_button.setAccessibleName("Trang tiếp theo")
        self.next_button.setToolTip("Trang tiếp theo")
        self.page_size.setToolTip("Số tài khoản hiển thị trên mỗi trang")
        for button in (
            self.search_button,
            self.reset_button,
            self.reload_button,
            self.add_button,
            self.import_button,
            self.balance_button,
            self.bulk_delete_button,
            self.export_button,
            self.previous_button,
            self.next_button,
        ):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.country_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.page_size.setCursor(Qt.CursorShape.PointingHandCursor)
        for widget in (
            self.total_label,
            self.previous_button,
            self.page_label,
            self.next_button,
        ):
            pager.addWidget(widget)
        pager.addStretch()
        pager.addWidget(self.page_size)
        card_layout.addLayout(pager)
        layout.addWidget(card, 1)
        self.setCentralWidget(root)

    def _connect_signals(self) -> None:
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(200)
        self._search_timer.timeout.connect(self._trigger_search)
        self.search_input.textChanged.connect(self._on_search_text_changed)
        self.search_button.clicked.connect(self._search)
        self.reset_button.clicked.connect(self._reset)
        self.reload_button.clicked.connect(self._reload)
        self.previous_button.clicked.connect(self.view_model.previous_page)
        self.next_button.clicked.connect(self.view_model.next_page)
        self.page_size.currentIndexChanged.connect(self._page_size_changed)
        self.add_button.clicked.connect(self._add_account)
        self.import_button.clicked.connect(self._import_accounts)
        self.view_model.import_requested.connect(self.view_model.import_accounts)
        self.view_model.import_finished.connect(self._handle_import_finished)
        self.view_model.import_failed.connect(self._handle_import_failed)
        self.balance_button.clicked.connect(self._check_selected)
        self.bulk_delete_button.clicked.connect(self._delete_selected)
        self.export_button.clicked.connect(self._export)
        self.table.doubleClicked.connect(self._edit_selected)
        self.table.pressed.connect(self._remember_row_check_state)
        self.table.clicked.connect(self._toggle_row_checkbox)
        self.table.horizontalHeader().sortIndicatorChanged.connect(self._sort_changed)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.action_delegate.action_triggered.connect(self._row_action)
        self.view_model.total_changed.connect(
            lambda total: self.total_label.setText(f"Tổng {total}")
        )
        self.view_model.page_changed.connect(self._page_changed)
        self.view_model.selection_changed.connect(self._update_bulk_actions)
        self.table.selectionModel().selectionChanged.connect(self._update_bulk_actions)
        self._update_bulk_actions()

    def _page_size_changed(self) -> None:
        size = self.page_size.currentData()
        if isinstance(size, int):
            self.view_model.set_page_size(size)

    def _page_changed(self, page: int, pages: int) -> None:
        self.page_label.setText(f"{page} / {pages}")
        self.previous_button.setEnabled(page > 1)
        self.next_button.setEnabled(page < pages)

    def _effective_selected_ids(self) -> set[int]:
        checked = self.view_model.model.selected_account_ids
        if checked:
            return checked
        return {
            self.view_model.model.item_at(index.row()).id
            for index in self.table.selectionModel().selectedRows()
        }

    def _remember_row_check_state(self, index: QModelIndex) -> None:
        if not index.isValid() or index.column() != 0:
            self._pressed_check_state = None
            return
        self._pressed_check_state = (index.row(), self._row_is_checked(index))

    def _toggle_row_checkbox(self, index: QModelIndex) -> None:
        if not index.isValid() or index.column() != 0:
            return
        pressed_state = self._pressed_check_state
        self._pressed_check_state = None
        current_state = self._row_is_checked(index)
        if pressed_state != (index.row(), current_state):
            return
        target = Qt.CheckState.Unchecked if current_state else Qt.CheckState.Checked
        self.view_model.model.setData(index, target, Qt.ItemDataRole.CheckStateRole)

    def _row_is_checked(self, index: QModelIndex) -> bool:
        value = self.view_model.model.data(index, Qt.ItemDataRole.CheckStateRole)
        if isinstance(value, Qt.CheckState):
            return value == Qt.CheckState.Checked
        if isinstance(value, int):
            return value == int(Qt.CheckState.Checked.value)
        return False

    def _update_bulk_actions(self) -> None:
        count = len(self._effective_selected_ids())
        self.balance_button.setText(f"Kiểm tra số dư ({count})")
        self.bulk_delete_button.setText(f"Xóa đã chọn ({count})")
        self.balance_button.setEnabled(count > 0)
        self.bulk_delete_button.setEnabled(count > 0)
        self.balance_button.setToolTip(f"Kiểm tra số dư cho {count} tài khoản đã chọn")
        self.bulk_delete_button.setToolTip(f"Xóa {count} tài khoản đã chọn")

    def _reload(self) -> None:
        self._load_countries()
        self.view_model.refresh_current_page()

    def _load_countries(self) -> None:
        selected_country = str(self.country_combo.currentData() or "")
        self.country_combo.blockSignals(True)
        try:
            self.country_combo.clear()
            self.country_combo.addItem("Tất cả", "")
            for country, count in self.view_model.load_countries():
                self.country_combo.addItem(f"{country} ({count})", country)
            selected_index = (
                self.country_combo.findData(selected_country) if selected_country else 0
            )
            self.country_combo.setCurrentIndex(max(0, selected_index))
        finally:
            self.country_combo.blockSignals(False)

    def _on_search_text_changed(self, _text: str) -> None:
        self._search_timer.start(200)

    def _trigger_search(self) -> None:
        self._search()

    def _search(self) -> None:
        if hasattr(self, "_search_timer") and self._search_timer.isActive():
            self._search_timer.stop()
        self.view_model.set_filters(
            self.search_input.text(), str(self.country_combo.currentData() or "")
        )

    def _sort_changed(self, column: int, order: Qt.SortOrder) -> None:
        fields = {
            1: AccountSortField.IDENTIFIER,
            2: AccountSortField.DISPLAY_NAME,
            3: AccountSortField.COUNTRY,
            4: AccountSortField.BALANCE_AMOUNT,
            5: AccountSortField.LAST_SYNC_STATUS,
        }
        field = fields.get(column)
        if field is not None:
            self.view_model.sort(field, order == Qt.SortOrder.DescendingOrder)

    def _reset(self) -> None:
        if hasattr(self, "_search_timer") and self._search_timer.isActive():
            self._search_timer.stop()
        self.search_input.clear()
        self.country_combo.setCurrentIndex(0)
        self._search()

    def _add_account(self) -> None:
        dialog = AccountDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._save_create(dialog)

    def _save_create(self, dialog: AccountDialog) -> None:
        if self._service is None:
            return
        try:
            self._service.create_account(
                AccountCreateDTO(
                    identifier=dialog.identifier.text(),
                    password=dialog.password.text() or None,
                    display_name=dialog.display_name.text() or None,
                )
            )
            self.view_model.refresh()
        except AccountDuplicateError:
            QMessageBox.warning(self, "Trùng lặp", "Email này đã tồn tại trong danh sách.")
        except AccountLimitExceededError:
            QMessageBox.critical(self, "Đạt giới hạn", "Hệ thống đã đạt giới hạn 50.000 tài khoản.")
        except ValidationError as error:
            QMessageBox.warning(self, "Dữ liệu không hợp lệ", error.message)

    def _edit_selected(self, index: QModelIndex) -> None:
        self._edit_row(index.row())

    def _edit_row(self, row: int) -> None:
        item = self.view_model.model.item_at(row)
        dialog = AccountDialog(self, "Sửa tài khoản")
        dialog.identifier.setText(item.identifier)
        dialog.identifier.setReadOnly(True)
        dialog.display_name.setText(item.display_name or "")
        if dialog.exec() != QDialog.DialogCode.Accepted or self._service is None:
            return
        password = dialog.password.text()
        self._service.update_by_identifier(
            item.identifier,
            AccountUpdateDTO(
                display_name=dialog.display_name.text() or None,
                password=password if password else UNSET,
            ),
        )
        self.view_model.refresh()

    def _import_accounts(self) -> None:
        if self._service is None:
            return
        dialog = BulkImportDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.status_label.setText("Đang nhập hàng loạt...")
        self.view_model.import_requested.emit(dialog.lines(), dialog.selected_delimiter())

    def _handle_import_finished(self, inserted: int, duplicates: int, errors: list[str]) -> None:
        details = "\n".join(errors[:20])
        QMessageBox.information(
            self,
            "Kết quả nhập",
            f"Thành công: {inserted}\nTrùng lặp: {duplicates}\nLỗi: {len(errors)}\n{details}",
        )
        self.status_label.setText(f"Hoàn tất nhập: {inserted} thành công, {duplicates} trùng lặp")
        self.view_model.refresh()

    def _handle_import_failed(self, message: str) -> None:
        self.status_label.setText(message)
        if "giới hạn" in message.lower() or "limit" in message.lower():
            QMessageBox.warning(self, "Đạt giới hạn", message)
        else:
            QMessageBox.critical(self, "Lỗi nhập tài khoản", message)

    def _check_selected(self) -> None:
        self._start_balance_check(sorted(self._effective_selected_ids()))

    def _start_balance_check(self, account_ids: list[int]) -> None:
        if self._balance_service is None or not account_ids:
            return
        pending_ids = [
            account_id for account_id in account_ids if account_id not in self._checking_account_ids
        ]
        if not pending_ids:
            return
        self._checking_account_ids.update(pending_ids)
        self.progress.setValue(0)
        self.progress.setMaximum(len(pending_ids))
        self.status_label.setText(f"Kiểm tra 0 / {len(pending_ids)}")
        self.view_model.model.mark_syncing(pending_ids)
        worker = BalanceCheckWorker(self._balance_service, pending_ids)
        worker.signals.batch_progress.connect(self._batch_progress_update)
        worker.signals.progress.connect(
            lambda current, total: self._progress_update(current, total)
        )
        batch_ids = frozenset(pending_ids)
        worker.signals.finished.connect(partial(self._balance_finished, account_ids=batch_ids))
        worker.signals.failed.connect(partial(self._balance_failed, account_ids=batch_ids))
        from PySide6.QtCore import QThreadPool

        QThreadPool.globalInstance().start(worker)

    def _batch_progress_update(self, accounts: list[Account], current: int, total: int) -> None:
        self._checking_account_ids.difference_update(
            account.id for account in accounts if account.id is not None
        )
        self.progress.setMaximum(max(1, total))
        self.progress.setValue(current)
        self.status_label.setText(f"Kiểm tra {current} / {total}")
        self.view_model.model.update_items_batch(accounts)

    def _progress_update(self, current: int, total: int) -> None:
        self.progress.setMaximum(max(1, total))
        self.progress.setValue(current)
        self.status_label.setText(f"Kiểm tra {current} / {total}")

    def _balance_finished(
        self,
        total: int,
        success: int,
        failed: int,
        account_ids: Iterable[int] = (),
    ) -> None:
        self._checking_account_ids.difference_update(account_ids)
        self.progress.setValue(total)
        self.status_label.setText(f"Hoàn tất: {success} thành công, {failed} lỗi")

    def _balance_failed(
        self,
        message: str,
        account_ids: Iterable[int] = (),
    ) -> None:
        self._checking_account_ids.difference_update(account_ids)
        self.status_label.setText(message)
        self.view_model.refresh_current_page()

    def _row_action(self, row: int, action: str) -> None:
        if action == "check":
            item = self.view_model.model.item_at(row)
            if item.id in self._checking_account_ids or item.view_state == ViewState.SYNCING:
                return
            self._start_balance_check([item.id])
        elif action == "history":
            self._show_order_history(row)
        elif action == "edit":
            self._edit_row(row)
        elif action == "delete":
            self._delete_rows([row])

    def _show_order_history(self, row: int) -> None:
        if self._order_history_service is None:
            return
        item = self.view_model.model.item_at(row)

        dialog = OrderHistoryDialog(
            account_id=item.id,
            identifier=item.identifier,
            order_service=self._order_history_service,
            parent=self,
        )
        dialog.exec()

    def _context_menu(self, position: QPoint) -> None:
        index = self.table.indexAt(position)
        if not index.isValid():
            return
        row = index.row()
        item = self.view_model.model.item_at(row)
        menu = QMenu(self)
        check = menu.addAction("Kiểm tra số dư")
        history = menu.addAction("Lịch sử đơn hàng")
        copy_email = menu.addAction("Sao chép email")
        copy_password = menu.addAction("Sao chép mật khẩu")
        edit = menu.addAction("Chỉnh sửa")
        delete = menu.addAction("Xóa tài khoản")
        chosen = menu.exec(self.table.viewport().mapToGlobal(position))
        if chosen == check:
            if item.id not in self._checking_account_ids and item.view_state != ViewState.SYNCING:
                self._start_balance_check([item.id])
        elif chosen == history:
            self._show_order_history(row)
        elif chosen == copy_email:
            from PySide6.QtWidgets import QApplication

            QApplication.clipboard().setText(item.identifier)
        elif chosen == copy_password and self._service is not None:
            password = self._service.get_account_password(item.id)
            if password is not None:
                from PySide6.QtWidgets import QApplication

                QApplication.clipboard().setText(password)
        elif chosen == edit:
            self._edit_row(row)
        elif chosen == delete:
            self._delete_rows([row])

    def _delete_selected(self) -> None:
        ids = self._effective_selected_ids()
        if not ids or self._service is None:
            return
        answer = QMessageBox.question(self, "Xóa tài khoản", f"Xóa {len(ids)} tài khoản đã chọn?")
        if answer == QMessageBox.StandardButton.Yes:
            self._service.delete_accounts_bulk(sorted(ids))
            self.view_model.model.clear_selection()
            self.view_model.refresh()

    def _delete_rows(self, rows: list[int]) -> None:
        if self._service is None:
            return
        item = self.view_model.model.item_at(rows[0])
        if (
            QMessageBox.question(self, "Xóa tài khoản", f"Xóa {item.identifier}?")
            == QMessageBox.StandardButton.Yes
        ):
            self._service.delete_account(item.id)
            self.view_model.refresh()

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Xuất CSV", "accounts.csv", "CSV (*.csv)")
        if not path:
            return
        import csv

        with Path(path).open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.writer(file)
            writer.writerow(
                ("Email", "Password", "Tên hiển thị", "Quốc gia", "Số dư", "Trạng thái")
            )
            if self._service is not None:
                filter_dto = self.view_model.current_filter
                offset = 0
                chunk_size = 1000
                while True:
                    page = self._service.search_accounts_page(
                        filter_dto,
                        offset=offset,
                        limit=chunk_size,
                        sort_field=self.view_model.sort_field,
                        sort_desc=self.view_model.sort_desc,
                    )
                    if not page.items:
                        break
                    for item in page.items:
                        self._write_account_csv_row(writer, item)
                    offset += len(page.items)
                    if offset >= page.total:
                        break
                if offset == 0 and self.view_model.model.rowCount() > 0:
                    for row in range(self.view_model.model.rowCount()):
                        self._write_account_csv_row(writer, self.view_model.model.item_at(row))
            else:
                for row in range(self.view_model.model.rowCount()):
                    self._write_account_csv_row(writer, self.view_model.model.item_at(row))

    def _write_account_csv_row(self, writer: Any, item: AccountListItemDTO) -> None:
        password = ""
        if self._service is not None:
            try:
                password = self._service.get_account_password(item.id) or ""
            except Exception:
                password = ""
        writer.writerow(
            (
                item.identifier,
                password,
                item.display_name or "",
                item.country or "",
                item.balance_amount if item.balance_amount is not None else "",
                item.view_state.value,
            )
        )

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        if hasattr(self, "_search_timer") and self._search_timer.isActive():
            self._search_timer.stop()
        from PySide6.QtCore import QThreadPool

        QThreadPool.globalInstance().waitForDone(1000)
        event.accept()

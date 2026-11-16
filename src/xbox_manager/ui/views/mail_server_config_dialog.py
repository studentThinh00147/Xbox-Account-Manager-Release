"""Dialog for managing IMAP server configurations per mailbox domain."""

from typing import ClassVar, override

from PySide6.QtCore import (
    QModelIndex,
    QPersistentModelIndex,
    QRect,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QCloseEvent,
    QColor,
    QFont,
    QHelpEvent,
    QMouseEvent,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from xbox_manager.core.dto import (
    MailConnectionTestResult,
    MailServerConfigInputDTO,
    MailServerConfigListItemDTO,
)
from xbox_manager.core.exceptions import AppError
from xbox_manager.core.protocols import MailServerConfigUseCaseProtocol
from xbox_manager.ui.models.mail_server_config_table_model import (
    MailServerConfigTableModel,
)
from xbox_manager.ui.viewmodels.mail_server_config_view_model import (
    MailServerConfigViewModel,
)
from xbox_manager.ui.views.mail_server_config_form_dialog import (
    MailServerConfigFormDialog,
)
from xbox_manager.ui.workers.mail_connection_test_worker import (
    MailConnectionTestWorker,
)

DIALOG_STYLE = """
QDialog { background: #f8fafc; color: #0f172a; font-family: "Segoe UI"; }
QWidget#card { background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; }
QLabel#title { font-size: 18px; font-weight: 700; color: #101828; }
QLabel#subtitle { color: #667085; font-size: 12px; }
QLabel#muted { color: #667085; font-size: 12px; }
QLabel#success { color: #027a48; font-weight: 600; font-size: 12px; }
QLabel#warning { color: #b54708; font-weight: 600; font-size: 12px; }
QLabel#errorText { color: #b42318; font-weight: 600; font-size: 12px; }
QFrame#errorBanner {
    background: #fef3f2; border: 1px solid #fecdca; border-radius: 6px;
}
QLineEdit {
    min-height: 32px; border: 1px solid #d0d5dd; border-radius: 6px;
    padding: 3px 9px; background: #ffffff; color: #101828;
}
QLineEdit:focus { border: 2px solid #2e90fa; }
QPushButton {
    min-height: 32px; padding: 0 14px; border: 1px solid #d0d5dd;
    border-radius: 6px; background: #ffffff; color: #344054; font-weight: 600;
}
QPushButton:hover { background: #f9fafb; border-color: #98a2b3; }
QPushButton#primary { background: #155eef; border-color: #155eef; color: #ffffff; }
QPushButton#primary:hover { background: #004eeb; border-color: #004eeb; }
QPushButton:disabled { background: #f2f4f7; border-color: #eaecf0; color: #98a2b3; }
QTableView {
    background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px;
    gridline-color: #f2f4f7; selection-background-color: #dbeafe;
    selection-color: #0f172a; alternate-background-color: #f9fafb;
}
QHeaderView::section {
    background: #f9fafb; color: #475467; font-weight: 600;
    padding: 8px; border: 0; border-bottom: 1px solid #eaecf0;
}
QTableView::item { padding: 6px; border-bottom: 1px solid #f2f4f7; }
"""


class MailConfigActionDelegate(QStyledItemDelegate):
    """Paint compact row actions for mail server configuration rows."""

    action_triggered = Signal(int, str)
    ACTIONS: ClassVar[tuple[tuple[str, str, str], ...]] = (
        ("⚡ Test", "test", "#0e9384"),
        ("✏ Sửa", "edit", "#3538cd"),
        ("🗑 Xóa", "delete", "#dc2626"),
    )
    NORMAL_BRUSHES: ClassVar[tuple[QBrush, ...]] = tuple(
        QBrush(QColor(color)) for _, _, color in ACTIONS
    )
    HOVER_BRUSHES: ClassVar[tuple[QBrush, ...]] = (
        QBrush(QColor("#0b7a6d")),
        QBrush(QColor("#292b9f")),
        QBrush(QColor("#b91c1c")),
    )
    DISABLED_BRUSH: ClassVar[QBrush] = QBrush(QColor("#d0d5dd"))
    TEXT_PEN: ClassVar[QPen] = QPen(QColor("#ffffff"))
    NO_PEN: ClassVar[QPen] = QPen(Qt.PenStyle.NoPen)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._hovered: tuple[int, int] | None = None
        self._pressed: tuple[int, int] | None = None
        self._font = QFont("Segoe UI", 9)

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
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self._font)
        row = index.row()
        button_rects = self._button_rects(option.rect)
        running = index.data(MailServerConfigTableModel.TestStateRole) == "running"
        for position, (label, action, _) in enumerate(self.ACTIONS):
            button_rect = button_rects[position]
            if action == "test" and running:
                brush = self.DISABLED_BRUSH
            elif self._pressed == (row, position) or self._hovered == (row, position):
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
                    number
                    for number, rect in enumerate(self._button_rects(option.rect))
                    if rect.contains(event.pos())
                ),
                None,
            )
            if position is not None:
                from PySide6.QtWidgets import QToolTip

                labels = {
                    "test": "Kiểm tra kết nối tới máy chủ IMAP",
                    "edit": "Sửa cấu hình miền",
                    "delete": "Xóa cấu hình miền",
                }
                QToolTip.showText(event.globalPos(), labels[self.ACTIONS[position][1]])
                return True
        if isinstance(event, QMouseEvent):
            position = next(
                (
                    number
                    for number, rect in enumerate(self._button_rects(option.rect))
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
                    action = self.ACTIONS[position][1]
                    if action == "test" and (
                        index.data(MailServerConfigTableModel.TestStateRole) == "running"
                    ):
                        return True
                    self.action_triggered.emit(index.row(), action)
                    return True
        return False


class MailServerConfigDialog(QDialog):
    """Manage IMAP host, port, SSL, and enabled state per mailbox domain."""

    configs_changed = Signal()

    def __init__(
        self,
        service: MailServerConfigUseCaseProtocol,
        parent: QWidget | None = None,
        prefill_domain: str | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._prefill_domain = prefill_domain
        self._thread_pool = QThreadPool.globalInstance()
        self._workers: dict[str, MailConnectionTestWorker] = {}
        self._is_closed = False
        self.view_model = MailServerConfigViewModel(service, self)
        self._model = MailServerConfigTableModel()
        self.setWindowTitle("Cấu hình máy chủ Mail (IMAP)")
        self.resize(980, 620)
        self.setMinimumSize(820, 480)
        self.setStyleSheet(DIALOG_STYLE)
        self._build_ui()
        self._connect_signals()
        self.view_model.refresh()
        if prefill_domain:
            QTimer.singleShot(0, self._open_prefill_form)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        header = QVBoxLayout()
        self.title_label = QLabel("Cấu hình máy chủ Mail (IMAP)")
        self.title_label.setObjectName("title")
        self.subtitle_label = QLabel("Quản lý máy chủ dùng để đọc mã OTP 2FA cho từng miền email.")
        self.subtitle_label.setObjectName("subtitle")
        header.addWidget(self.title_label)
        header.addWidget(self.subtitle_label)
        layout.addLayout(header)

        summary_card = QWidget()
        summary_card.setObjectName("card")
        summary_layout = QVBoxLayout(summary_card)
        summary_layout.setContentsMargins(12, 10, 12, 10)
        summary_layout.setSpacing(8)

        search_row = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Tìm theo domain hoặc host...")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setMinimumWidth(260)
        self.add_button = QPushButton("+ Thêm domain")
        self.add_button.setObjectName("primary")
        self.add_button.setCursor(Qt.CursorShape.PointingHandCursor)
        search_row.addWidget(self.search_input, 1)
        search_row.addWidget(self.add_button)
        summary_layout.addLayout(search_row)

        stats_row = QHBoxLayout()
        self.total_label = QLabel("Tổng: 0")
        self.enabled_label = QLabel("Bật: 0")
        self.enabled_label.setObjectName("success")
        self.disabled_label = QLabel("Tắt: 0")
        self.disabled_label.setObjectName("muted")
        self.unconfigured_label = QLabel("")
        self.unconfigured_label.setObjectName("warning")
        stats_row.addWidget(self.total_label)
        stats_row.addSpacing(14)
        stats_row.addWidget(self.enabled_label)
        stats_row.addSpacing(14)
        stats_row.addWidget(self.disabled_label)
        stats_row.addSpacing(14)
        stats_row.addWidget(self.unconfigured_label)
        stats_row.addStretch()
        summary_layout.addLayout(stats_row)
        layout.addWidget(summary_card)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        self.table = QTableView()
        self.table.setModel(self._model)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        header_view = self.table.horizontalHeader()
        header_view.setMinimumSectionSize(50)
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header_view.resizeSection(2, 70)
        header_view.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header_view.resizeSection(3, 78)
        header_view.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        header_view.resizeSection(4, 150)
        header_view.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        header_view.resizeSection(5, 250)
        header_view.setStretchLastSection(False)
        self.action_delegate = MailConfigActionDelegate(self.table)
        self.table.setItemDelegateForColumn(5, self.action_delegate)
        self.table.doubleClicked.connect(self._on_double_click)
        self.table.clicked.connect(self._on_table_clicked)
        layout.addWidget(self.table, 1)

        self.empty_label = QLabel(
            "Chưa có cấu hình máy chủ Mail.\nThêm miền đầu tiên để bật tính năng đọc OTP qua IMAP."
        )
        self.empty_label.setObjectName("muted")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setWordWrap(True)
        self.empty_label.hide()
        layout.addWidget(self.empty_label, 1)

        bottom = QHBoxLayout()
        self.status_label = QLabel("Sẵn sàng")
        self.status_label.setObjectName("muted")
        bottom.addWidget(self.status_label, 1)
        self.close_button = QPushButton("Đóng")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(self.accept)
        bottom.addWidget(self.close_button)
        layout.addLayout(bottom)

    def _connect_signals(self) -> None:
        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(220)
        self.search_timer.timeout.connect(self._apply_search)
        self.search_input.textChanged.connect(lambda _text: self.search_timer.start())
        self.add_button.clicked.connect(self._open_create_form)
        self.action_delegate.action_triggered.connect(self._on_row_action)
        self.view_model.configs_changed.connect(self._on_configs_changed)
        self.view_model.summary_changed.connect(self._on_summary_changed)
        self.view_model.loading_changed.connect(self._on_loading_changed)
        self.view_model.error_occurred.connect(self._on_error)
        self.view_model.operation_succeeded.connect(self._on_success)
        self.view_model.test_state_changed.connect(self._on_test_state_changed)
        self.view_model.test_result_ready.connect(self._on_test_result_ready)

    def _apply_search(self) -> None:
        self.view_model.set_query(self.search_input.text())

    def _on_configs_changed(self, items: list[MailServerConfigListItemDTO]) -> None:
        self._model.set_items(items)
        has_items = bool(items)
        self.table.setVisible(has_items)
        self.empty_label.setVisible(not has_items)
        self.error_label.hide()

    def _on_summary_changed(
        self, total: int, enabled: int, disabled: int, unconfigured: int
    ) -> None:
        self.total_label.setText(f"Tổng: {total}")
        self.enabled_label.setText(f"Bật: {enabled}")
        self.disabled_label.setText(f"Tắt: {disabled}")
        self.unconfigured_label.setText(
            f"{unconfigured} miền chưa cấu hình" if unconfigured > 0 else ""
        )

    def _on_loading_changed(self, loading: bool) -> None:
        self.search_input.setEnabled(not loading)
        self.add_button.setEnabled(not loading)
        if loading:
            self.status_label.setText("Đang tải cấu hình...")

    def _on_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()
        self.status_label.setText("Thao tác không thành công.")

    def _on_success(self, message: str) -> None:
        self.status_label.setText(message)
        self.error_label.hide()

    def _on_double_click(self, index: QModelIndex) -> None:
        if index.isValid():
            self._edit_row(index.row())

    def _on_table_clicked(self, index: QModelIndex) -> None:
        if index.isValid() and index.column() == 4:
            self._toggle_row(index.row())

    def _on_row_action(self, row: int, action: str) -> None:
        if action == "test":
            self._test_row(row)
        elif action == "edit":
            self._edit_row(row)
        elif action == "delete":
            self._delete_row(row)

    def _open_prefill_form(self) -> None:
        if self._prefill_domain:
            self._open_create_form(self._prefill_domain)
            self._prefill_domain = None

    def _open_create_form(self, prefill_domain: str | None = None) -> None:
        domain = prefill_domain if isinstance(prefill_domain, str) else None
        form = MailServerConfigFormDialog(
            self._service,
            self,
            prefill_domain=domain,
        )
        if form.exec() == QDialog.DialogCode.Accepted:
            self.view_model.refresh()
            self.configs_changed.emit()
            if form.saved_config is not None:
                self.status_label.setText(f"Đã lưu cấu hình cho miền {form.saved_config.domain}.")

    def _selected_row(self) -> int | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return rows[0].row()

    def _edit_row(self, row: int) -> None:
        try:
            item = self._model.item_at(row)
        except IndexError:
            return
        try:
            config = self._service.get_config(item.id)
        except AppError:
            self._on_error("Cấu hình không còn tồn tại. Đã làm mới danh sách.")
            self.view_model.refresh()
            return
        form = MailServerConfigFormDialog(
            self._service,
            self,
            config=config,
            credential_count=item.credential_count,
        )
        if form.exec() == QDialog.DialogCode.Accepted:
            self.view_model.refresh()
            self.configs_changed.emit()
            if form.saved_config is not None:
                self.status_label.setText(f"Đã lưu cấu hình cho miền {form.saved_config.domain}.")

    def _toggle_row(self, row: int) -> None:
        try:
            item = self._model.item_at(row)
        except IndexError:
            return
        target = not item.enabled
        updated = self.view_model.toggle(item.id, target)
        if updated is None:
            return
        self.configs_changed.emit()
        if not updated.enabled and item.credential_count > 0:
            self.status_label.setText(
                f"Đã tắt cấu hình. OTP cho {item.credential_count} tài khoản "
                f"thuộc miền {updated.domain} sẽ không chạy."
            )

    def _delete_row(self, row: int) -> None:
        try:
            item = self._model.item_at(row)
        except IndexError:
            return
        message = (
            f"Bạn có chắc muốn xóa cấu hình cho miền {item.domain}?\n"
            "Hành động này không xóa mật khẩu hộp thư."
        )
        if item.credential_count > 0:
            message += (
                f"\n\nCó {item.credential_count} tài khoản đang dùng miền này. "
                "OTP sẽ không chạy cho đến khi cấu hình lại."
            )
        answer = QMessageBox.question(
            self,
            "Xóa cấu hình miền?",
            message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self.view_model.delete(item.id):
            self.configs_changed.emit()

    def _test_row(self, row: int) -> None:
        try:
            item = self._model.item_at(row)
        except IndexError:
            return
        key = str(item.id)
        if key in self._workers:
            return
        sequence = self.view_model.next_test_request(key)
        input_dto = MailServerConfigInputDTO(
            domain=item.domain,
            mail_host=item.mail_host,
            port=item.port,
            use_ssl=item.use_ssl,
            enabled=item.enabled,
        )
        worker = MailConnectionTestWorker(self._service, key, input_dto, sequence)
        worker.signals.finished.connect(self._on_test_finished)
        worker.signals.failed.connect(self._on_test_failed)
        self._workers[key] = worker
        self._thread_pool.start(worker)

    def _on_test_state_changed(self, key: str, state: str) -> None:
        if state != "running":
            return
        try:
            self._model.set_testing(int(key))
        except ValueError:
            return
        self.status_label.setText("Đang kiểm tra kết nối...")

    def _on_test_result_ready(self, key: str, result: object) -> None:
        if self._is_closed or not isinstance(result, MailConnectionTestResult):
            return
        try:
            config_id = int(key)
        except ValueError:
            return
        self._model.set_test_result(config_id, result)
        if result.ok:
            latency = result.latency_ms if result.latency_ms is not None else 0
            self.status_label.setText(f"Kết nối thành công · {latency} ms")
        else:
            self.status_label.setText(
                f"Kết nối thất bại: {result.error_message or 'lỗi không xác định'}"
            )

    def _on_test_finished(self, key: str, sequence: int, result: object) -> None:
        self._workers.pop(key, None)
        if self._is_closed:
            return
        if isinstance(result, MailConnectionTestResult):
            self.view_model.apply_test_result(key, sequence, result)

    def _on_test_failed(self, key: str, sequence: int, message: str) -> None:
        self._workers.pop(key, None)
        if self._is_closed:
            return
        self.view_model.apply_test_failure(key, sequence, message)

    @override
    def accept(self) -> None:
        self._is_closed = True
        super().accept()

    @override
    def reject(self) -> None:
        self._is_closed = True
        super().reject()

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        self._is_closed = True
        super().closeEvent(event)

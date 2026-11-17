"""Create and edit dialog for a single IMAP server configuration."""

from typing import override

from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from xbox_manager.core.dto import (
    MailConnectionTestResult,
    MailServerConfig,
    MailServerConfigInputDTO,
)
from xbox_manager.core.exceptions import (
    AppError,
    MailConfigConflictError,
    ValidationError,
)
from xbox_manager.core.mail_validation import (
    DEFAULT_IMAP_PORT,
    default_host_for_domain,
    normalize_domain,
    normalize_host,
    validate_domain,
    validate_host,
    validate_port,
)
from xbox_manager.core.protocols import MailServerConfigUseCaseProtocol
from xbox_manager.ui.workers.mail_connection_test_worker import (
    MailConnectionTestWorker,
)

FORM_STYLE = """
QDialog { background: #ffffff; color: #0f172a; font-family: "Segoe UI"; }
QLabel#title { font-size: 17px; font-weight: 700; color: #101828; }
QLabel#muted { color: #667085; font-size: 12px; }
QLabel#errorText { color: #b42318; font-size: 12px; font-weight: 600; }
QLabel#successText { color: #027a48; font-size: 12px; font-weight: 600; }
QLabel#preview { color: #3538cd; font-size: 12px; font-family: Consolas, monospace; }
QLineEdit, QSpinBox {
    min-height: 32px; border: 1px solid #d0d5dd; border-radius: 6px;
    padding: 3px 8px; background: #ffffff; color: #101828;
}
QLineEdit:focus, QSpinBox:focus { border: 2px solid #2e90fa; }
QPushButton {
    min-height: 32px; padding: 0 14px; border: 1px solid #d0d5dd;
    border-radius: 6px; background: #ffffff; color: #344054; font-weight: 600;
}
QPushButton:hover { background: #f9fafb; border-color: #98a2b3; }
QPushButton#primary { background: #155eef; border-color: #155eef; color: #ffffff; }
QPushButton#primary:hover { background: #004eeb; border-color: #004eeb; }
QPushButton#test { background: #0e9384; border-color: #0e9384; color: #ffffff; }
QPushButton#test:hover { background: #0b7a6d; border-color: #0b7a6d; }
QPushButton:disabled { background: #f2f4f7; border-color: #eaecf0; color: #98a2b3; }
"""


class MailServerConfigFormDialog(QDialog):
    """Validated form for creating or updating one mail server configuration."""

    def __init__(
        self,
        service: MailServerConfigUseCaseProtocol,
        parent: QWidget | None = None,
        config: MailServerConfig | None = None,
        prefill_domain: str | None = None,
        credential_count: int = 0,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._config = config
        self._credential_count = credential_count
        self._thread_pool = QThreadPool.globalInstance()
        self._active_worker: MailConnectionTestWorker | None = None
        self._is_closed = False
        self._test_sequence = 0
        self._last_auto_host = ""
        self._host_manually_edited = config is not None
        self.saved_config: MailServerConfig | None = None

        self.setWindowTitle("Sửa cấu hình miền" if config else "Thêm miền email")
        self.resize(560, 500)
        self.setMinimumSize(520, 440)
        self.setStyleSheet(FORM_STYLE)
        self._build_ui()
        self._connect_signals()
        self._populate(config=config, prefill_domain=prefill_domain)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)

        self.title_label = QLabel("Sửa cấu hình miền" if self._config else "Thêm miền email")
        self.title_label.setObjectName("title")
        layout.addWidget(self.title_label)
        subtitle = QLabel("Miền lấy từ địa chỉ hộp thư khôi phục, không bao gồm ký tự @.")
        subtitle.setObjectName("muted")
        subtitle.setWordWrap(True)
        layout.addWidget(subtitle)

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.domain_input = QLineEdit()
        self.domain_input.setPlaceholderText("example.com")
        self.domain_input.setToolTip("Tên miền email, ví dụ hc0210.top")
        form.addRow("Domain *", self.domain_input)
        self.domain_hint = QLabel("Không nhập @ và không bao gồm phần người dùng.")
        self.domain_hint.setObjectName("muted")
        form.addRow("", self.domain_hint)

        self.host_input = QLineEdit()
        self.host_input.setPlaceholderText("mail.example.com")
        self.host_input.setToolTip("Có thể nhập hostname hoặc địa chỉ IP.")
        form.addRow("IMAP Host *", self.host_input)
        self.host_hint = QLabel("Tự động điền mail.{domain}; sửa nếu máy chủ dùng host khác.")
        self.host_hint.setObjectName("muted")
        form.addRow("", self.host_hint)

        port_security = QWidget()
        port_security_layout = QHBoxLayout(port_security)
        port_security_layout.setContentsMargins(0, 0, 0, 0)
        port_security_layout.setSpacing(16)
        self.port_input = QSpinBox()
        self.port_input.setRange(1, 65535)
        self.port_input.setValue(DEFAULT_IMAP_PORT)
        self.port_input.setToolTip("Cổng IMAPS, mặc định 993")
        self.port_input.setMinimumWidth(110)
        self.ssl_checkbox = QCheckBox("Dùng SSL (implicit TLS)")
        self.ssl_checkbox.setChecked(True)
        self.ssl_checkbox.setEnabled(False)
        self.ssl_checkbox.setToolTip(
            "Phiên bản này chỉ hỗ trợ IMAP SSL. STARTTLS sẽ được bổ sung sau."
        )
        port_security_layout.addWidget(self.port_input)
        port_security_layout.addWidget(self.ssl_checkbox)
        port_security_layout.addStretch()
        form.addRow("Cổng * / SSL", port_security)

        self.port_hint = QLabel("Giá trị hợp lệ từ 1 đến 65535. Cổng 993 là mặc định.")
        self.port_hint.setObjectName("muted")
        self.port_hint.setWordWrap(True)
        form.addRow("", self.port_hint)

        self.enabled_checkbox = QCheckBox("Bật cấu hình này")
        self.enabled_checkbox.setChecked(True)
        form.addRow("", self.enabled_checkbox)

        self.credential_label = QLabel("")
        self.credential_label.setObjectName("muted")
        self.credential_label.setWordWrap(True)
        form.addRow("", self.credential_label)

        layout.addLayout(form)

        self.preview_label = QLabel("")
        self.preview_label.setObjectName("preview")
        self.preview_label.setWordWrap(True)
        layout.addWidget(self.preview_label)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        layout.addWidget(self.error_label)

        test_row = QHBoxLayout()
        self.test_button = QPushButton("⚡ Kiểm tra kết nối")
        self.test_button.setObjectName("test")
        self.test_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_button.setToolTip("Kiểm tra DNS, TCP, TLS và lời chào IMAP")
        self.test_status_label = QLabel("Chưa kiểm tra")
        self.test_status_label.setObjectName("muted")
        self.test_status_label.setWordWrap(True)
        test_row.addWidget(self.test_button)
        test_row.addWidget(self.test_status_label, 1)
        layout.addLayout(test_row)
        layout.addStretch()

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save
        )
        self.cancel_button = self.buttons.button(QDialogButtonBox.StandardButton.Cancel)
        self.save_button = self.buttons.button(QDialogButtonBox.StandardButton.Save)
        self.cancel_button.setText("Hủy")
        self.save_button.setText("Lưu thay đổi" if self._config else "Thêm")
        self.save_button.setObjectName("primary")
        self.save_button.setDefault(True)
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.buttons)

    def _connect_signals(self) -> None:
        self.domain_input.textChanged.connect(self._on_domain_changed)
        self.host_input.textEdited.connect(self._on_host_edited)
        self.host_input.textChanged.connect(self._update_preview)
        self.port_input.valueChanged.connect(self._on_port_changed)
        self.test_button.clicked.connect(self._test_connection)
        self.buttons.accepted.connect(self._save)
        self.buttons.rejected.connect(self.reject)

    def _populate(self, config: MailServerConfig | None, prefill_domain: str | None) -> None:
        if config is not None:
            self.domain_input.setText(config.domain)
            self.host_input.setText(config.mail_host)
            self.port_input.setValue(config.port)
            self.enabled_checkbox.setChecked(config.enabled)
            self._last_auto_host = config.mail_host
            if self._credential_count > 0:
                self.credential_label.setText(
                    f"{self._credential_count} tài khoản đang dùng miền này."
                )
        else:
            domain = normalize_domain(prefill_domain) if prefill_domain else ""
            if domain:
                self.domain_input.setText(domain)
                auto_host = default_host_for_domain(domain)
                self.host_input.setText(auto_host)
                self._last_auto_host = auto_host
                self.host_hint.setText(
                    "Miền này được phát hiện từ hộp thư đã import. "
                    "Hãy kiểm tra kết nối trước khi lưu."
                )
        self._update_preview()
        self.domain_input.setFocus()

    def _on_domain_changed(self, _text: str) -> None:
        if self._host_manually_edited:
            return
        raw_domain = self.domain_input.text().strip()
        try:
            domain = normalize_domain(raw_domain) if raw_domain else ""
        except ValidationError:
            return
        current_host = self.host_input.text().strip()
        if current_host and current_host != self._last_auto_host:
            return
        auto_host = default_host_for_domain(domain) if domain else ""
        self.host_input.blockSignals(True)
        try:
            self.host_input.setText(auto_host)
        finally:
            self.host_input.blockSignals(False)
        self._last_auto_host = auto_host
        self._update_preview()

    def _on_host_edited(self, _text: str) -> None:
        self._host_manually_edited = True
        self._last_auto_host = ""

    def _on_port_changed(self, value: int) -> None:
        if value == 993:
            self.port_hint.setText("Giá trị hợp lệ từ 1 đến 65535. Cổng 993 là mặc định.")
        elif value == 143:
            self.port_hint.setText(
                "Cổng 143 thường là IMAP không mã hóa hoặc STARTTLS. "
                "Phiên bản này chỉ hỗ trợ implicit TLS; kết nối có thể thất bại."
            )
        else:
            self.port_hint.setText(
                "Cổng 993 là mặc định an toàn. Chỉ đổi nếu máy chủ công bố cổng IMAPS khác."
            )
        self._update_preview()

    def _update_preview(self) -> None:
        host = self.host_input.text().strip()
        if not host:
            self.preview_label.setText("Nhập domain và host để xem chuỗi kết nối.")
            return
        self.preview_label.setText(f"imaps://{host}:{self.port_input.value()}")

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()

    def _clear_error(self) -> None:
        self.error_label.clear()
        self.error_label.hide()

    def _collect_input(self) -> MailServerConfigInputDTO | None:
        self._clear_error()
        domain = normalize_domain(self.domain_input.text())
        try:
            validate_domain(domain)
        except ValidationError as error:
            self._show_error(error.message)
            self.domain_input.setFocus()
            return None
        host = normalize_host(self.host_input.text())
        try:
            validate_host(host)
        except ValidationError as error:
            self._show_error(error.message)
            self.host_input.setFocus()
            return None
        port = self.port_input.value()
        try:
            validate_port(port)
        except ValidationError as error:
            self._show_error(error.message)
            self.port_input.setFocus()
            return None
        self.domain_input.blockSignals(True)
        self.host_input.blockSignals(True)
        try:
            self.domain_input.setText(domain)
            self.host_input.setText(host)
        finally:
            self.domain_input.blockSignals(False)
            self.host_input.blockSignals(False)
        self._update_preview()
        return MailServerConfigInputDTO(
            domain=domain,
            mail_host=host,
            port=port,
            use_ssl=True,
            enabled=self.enabled_checkbox.isChecked(),
        )

    def _save(self) -> None:
        input_dto = self._collect_input()
        if input_dto is None:
            return
        try:
            if self._config is not None and self._config.id is not None:
                self.saved_config = self._service.update_config(self._config.id, input_dto)
            else:
                self.saved_config = self._service.create_config(input_dto)
        except MailConfigConflictError:
            self._show_error(
                "Miền này đã có cấu hình. Hãy đóng form và mở cấu hình hiện có để sửa."
            )
            return
        except ValidationError as error:
            self._show_error(error.message)
            return
        except AppError:
            self._show_error("Không lưu được cấu hình. Vui lòng thử lại.")
            return
        self.accept()

    def _set_busy(self, busy: bool) -> None:
        for widget in (
            self.domain_input,
            self.host_input,
            self.port_input,
            self.enabled_checkbox,
            self.save_button,
        ):
            widget.setEnabled(not busy)
        self.test_button.setEnabled(not busy)
        self.test_button.setText("Đang kiểm tra..." if busy else "⚡ Kiểm tra kết nối")

    def _test_connection(self) -> None:
        input_dto = self._collect_input()
        if input_dto is None:
            return
        self._test_sequence += 1
        sequence = self._test_sequence
        self._set_busy(True)
        self.test_status_label.setObjectName("muted")
        self.test_status_label.setText("Đang kiểm tra kết nối...")
        self.test_status_label.style().unpolish(self.test_status_label)
        self.test_status_label.style().polish(self.test_status_label)
        worker = MailConnectionTestWorker(self._service, "draft", input_dto, sequence)
        worker.signals.finished.connect(self._on_test_finished)
        worker.signals.failed.connect(self._on_test_failed)
        self._active_worker = worker
        self._thread_pool.start(worker)

    def _on_test_finished(self, _key: str, _sequence: int, result: object) -> None:
        self._active_worker = None
        if self._is_closed:
            return
        self._set_busy(False)
        if not isinstance(result, MailConnectionTestResult):
            self.test_status_label.setText("Không nhận được kết quả kiểm tra.")
            return
        if result.ok:
            latency = result.latency_ms if result.latency_ms is not None else 0
            self.test_status_label.setObjectName("successText")
            self.test_status_label.setText(f"Kết nối thành công · {latency} ms")
        else:
            self.test_status_label.setObjectName("errorText")
            self.test_status_label.setText(
                f"Không kết nối được: {result.error_message or 'lỗi không xác định'}"
            )
        self.test_status_label.style().unpolish(self.test_status_label)
        self.test_status_label.style().polish(self.test_status_label)

    def _on_test_failed(self, _key: str, _sequence: int, message: str) -> None:
        self._active_worker = None
        if self._is_closed:
            return
        self._set_busy(False)
        self.test_status_label.setObjectName("errorText")
        self.test_status_label.setText(f"Không kết nối được: {message}")
        self.test_status_label.style().unpolish(self.test_status_label)
        self.test_status_label.style().polish(self.test_status_label)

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

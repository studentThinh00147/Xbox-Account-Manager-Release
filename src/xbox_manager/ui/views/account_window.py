"""Main account management window."""

from typing import override

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtGui import QCloseEvent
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
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from xbox_manager.core.dto import AccountCreateDTO, AccountUpdateDTO
from xbox_manager.core.value_objects import AccountSortField
from xbox_manager.services.account_service import AccountService
from xbox_manager.ui.viewmodels.account_view_model import AccountViewModel

STYLE = """
QMainWindow, QWidget { background: #f0f1f5; color: #222; font: 14px "Segoe UI"; }
QWidget#card { background: #fff; }
QFrame, QGroupBox { background: #fff; border: 0; }
QLineEdit, QComboBox, QDateEdit, QSpinBox {
    height: 34px; border: 1px solid #dcdfe6; border-radius: 4px;
    padding: 0 12px; background: #fff; color: #222;
}
QPushButton {
    height: 34px; padding: 0 18px; border: 1px solid #dcdfe6;
    border-radius: 4px; background: #fff; color: #222;
}
QPushButton#primary { background: #409eff; border-color: #409eff; color: #fff; }
QPushButton#danger { background: #f8b4b4; border-color: #f8b4b4; color: #fff; font-weight: 600; }
QTableView {
    background: #fff; border: 0; gridline-color: #ebeef5;
    selection-background-color: #ecf5ff;
}
QHeaderView::section {
    background: #fff; color: #888; font-weight: 600;
    padding: 14px 10px; border: 0; border-bottom: 1px solid #ebeef5;
}
QTableView::item { padding: 14px 10px; border-bottom: 1px solid #ebeef5; }
QDialog { background: #fff; }
"""


class AccountDialog(QDialog):
    """Dialog for creating or editing an account."""

    def __init__(self, parent: QWidget | None = None, title: str = "Thêm tài khoản") -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(440)
        self.identifier = QLineEdit()
        self.display_name = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        form = QFormLayout(self)
        form.setContentsMargins(24, 20, 24, 20)
        form.addRow("Email", self.identifier)
        form.addRow("Tên Hiển Thị", self.display_name)
        form.addRow("Mật khẩu", self.password)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)


class AccountWindow(QMainWindow):
    """Customer-approved account list layout backed by AccountViewModel."""

    def __init__(
        self,
        service: AccountService | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Quản lý tài khoản")
        self.resize(1180, 700)
        self.setStyleSheet(STYLE)
        self.view_model = AccountViewModel(service)
        self._service = service
        self._build_ui()
        self._connect_signals()
        self._load_countries()
        self.view_model.refresh()

    def _build_ui(self) -> None:
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        layout.addWidget(self._build_filters())
        layout.addWidget(self._build_table_card(), 1)
        self.setCentralWidget(root)

    def _build_filters(self) -> QWidget:
        card = QWidget()
        card.setObjectName("card")
        layout = QHBoxLayout(card)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)
        layout.addWidget(QLabel("Email"))
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Nhập Email...")
        self.search_input.setMinimumWidth(220)
        layout.addWidget(self.search_input)
        layout.addWidget(QLabel("Quốc gia"))
        self.country_combo = QComboBox()
        self.country_combo.setMinimumWidth(190)
        layout.addWidget(self.country_combo)
        self.search_button = QPushButton("Tìm kiếm")
        self.search_button.setObjectName("primary")
        self.reset_button = QPushButton("Đặt lại")
        layout.addWidget(self.search_button)
        layout.addWidget(self.reset_button)
        layout.addStretch()
        return card

    def _build_table_card(self) -> QWidget:
        card = QWidget()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 20, 20, 20)
        header = QHBoxLayout()
        title = QLabel("Danh sách dữ liệu")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        header.addWidget(title)
        header.addStretch()
        self.add_button = QPushButton("+ Thêm mới")
        self.add_button.setObjectName("primary")
        self.bulk_delete_button = QPushButton("Xóa hàng loạt")
        self.bulk_delete_button.setObjectName("danger")
        self.export_button = QPushButton("Xuất Excel")
        self.balance_button = QPushButton("Xem số dư")
        for button in (
            self.add_button,
            self.bulk_delete_button,
            self.export_button,
            self.balance_button,
        ):
            header.addWidget(button)
        layout.addLayout(header)
        self.table = QTableView()
        self.table.setModel(self.view_model.model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(False)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSortingEnabled(True)
        layout.addWidget(self.table, 1)
        pager = QHBoxLayout()
        self.total_label = QLabel("Tổng 0")
        pager.addStretch()
        self.previous_button = QPushButton("<")
        self.page_label = QLabel("1")
        self.next_button = QPushButton(">")
        self.page_size = QSpinBox()
        self.page_size.setRange(1, 1000)
        self.page_size.setValue(20)
        self.page_size.setPrefix("Hiển thị ")
        pager.addWidget(self.total_label)
        pager.addWidget(self.previous_button)
        pager.addWidget(self.page_label)
        pager.addWidget(self.next_button)
        pager.addWidget(self.page_size)
        layout.addLayout(pager)
        return card

    def _connect_signals(self) -> None:
        self.search_button.clicked.connect(self._search)
        self.reset_button.clicked.connect(self._reset)
        self.previous_button.clicked.connect(self.view_model.previous_page)
        self.next_button.clicked.connect(self.view_model.next_page)
        self.add_button.clicked.connect(self._add_account)
        self.export_button.clicked.connect(self._export)
        self.table.doubleClicked.connect(self._edit_selected)
        self.page_size.valueChanged.connect(self._page_size_changed)
        self.table.horizontalHeader().sortIndicatorChanged.connect(self._sort_changed)
        self.view_model.total_changed.connect(
            lambda total: self.total_label.setText(f"Tổng {total}")
        )
        self.view_model.page_changed.connect(
            lambda page, pages: self.page_label.setText(f"{page} / {pages}")
        )

    def _load_countries(self) -> None:
        self.country_combo.addItem("Tất cả", "")
        for country, count in self.view_model.load_countries():
            self.country_combo.addItem(f"{country} ({count})", country)

    def _search(self) -> None:
        self.view_model.set_filters(
            self.search_input.text(),
            str(self.country_combo.currentData() or ""),
        )

    def _reset(self) -> None:
        self.search_input.clear()
        self.country_combo.setCurrentIndex(0)
        self._search()

    def _sort_changed(self, column: int, order: Qt.SortOrder) -> None:
        fields = (
            AccountSortField.DISPLAY_NAME,
            AccountSortField.COUNTRY,
            AccountSortField.BALANCE_AMOUNT,
            AccountSortField.UPDATED_AT,
            AccountSortField.ID,
        )
        if column < len(fields):
            self.view_model.sort(fields[column], order == Qt.SortOrder.DescendingOrder)

    def _page_size_changed(self, value: int) -> None:
        self.view_model.set_page_size(value)

    def _add_account(self) -> None:
        dialog = AccountDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if self._service is None:
            QMessageBox.information(self, "Chế độ xem", "Kết nối service để lưu tài khoản.")
            return
        self._service.create_account(
            AccountCreateDTO(
                identifier=dialog.identifier.text(),
                display_name=dialog.display_name.text() or None,
                password=dialog.password.text() or None,
            )
        )
        self.view_model.refresh()

    def _edit_selected(self, index: QModelIndex) -> None:
        row = index.row()
        item = self.view_model.model.item_at(row)
        dialog = AccountDialog(self, "Sửa tài khoản")
        dialog.identifier.setText(item.identifier)
        dialog.identifier.setReadOnly(True)
        dialog.display_name.setText(item.display_name or "")
        if dialog.exec() != QDialog.DialogCode.Accepted or self._service is None:
            return
        self._service.update_by_identifier(
            item.identifier,
            AccountUpdateDTO(
                display_name=dialog.display_name.text() or None,
                password=dialog.password.text() or None,
            ),
        )
        self.view_model.refresh()

    def _export(self) -> None:
        QFileDialog.getSaveFileName(self, "Xuất Excel", "", "Excel (*.xlsx)")

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        event.accept()

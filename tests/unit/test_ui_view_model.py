from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

import pytest
from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import (
    QApplication,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
)
from pytestqt.qtbot import QtBot

from tests.unit.mail_config_fakes import FakeMailProbe, FakeMailRepository
from xbox_manager.core.dto import AccountListItemDTO, AccountPageDTO
from xbox_manager.core.value_objects import AuthState, SyncStatus, ViewState
from xbox_manager.services.mail_server_config_service import MailServerConfigService
from xbox_manager.ui.viewmodels.account_view_model import AccountViewModel
from xbox_manager.ui.views import account_window as account_window_module
from xbox_manager.ui.views.account_window import AccountDialog, AccountWindow, BulkImportDialog


def make_item(account_id: int = 1) -> AccountListItemDTO:
    now = datetime.now(UTC)
    return AccountListItemDTO(
        id=account_id,
        identifier=f"account{account_id}@outlook.com",
        display_name="Player",
        tags=None,
        auth_state=AuthState.NOT_AUTHENTICATED,
        balance_amount=None,
        balance_currency=None,
        balance_updated_at=None,
        last_sync_status=SyncStatus.IDLE,
        created_at=now,
        updated_at=now,
        has_password=False,
        has_token=False,
        country="US",
    )


def test_view_model_starts_with_empty_page(qtbot: QtBot) -> None:
    qtbot.wait(0)
    view_model = AccountViewModel()

    assert view_model.page == 1
    assert view_model.page_size == 20
    assert view_model.total == 0
    assert view_model.model.rowCount() == 0


def test_view_model_refresh_without_service_resets_projection(qtbot: QtBot) -> None:
    qtbot.wait(0)
    view_model = AccountViewModel()

    view_model.refresh()
    view_model.set_filters(" player@example.com ", " US ")

    assert view_model.page == 1
    assert view_model.total == 0
    assert view_model.model.rowCount() == 0


def test_view_model_clamps_page_size(qtbot: QtBot) -> None:
    qtbot.wait(0)
    view_model = AccountViewModel()

    view_model.set_page_size(5000)

    assert view_model.page_size == 1000


def test_view_model_import_requested_dispatches_to_worker(qtbot: QtBot) -> None:
    qtbot.wait(0)

    class FakeService:
        def __init__(self) -> None:
            self.calls: list[tuple[list[str], str | None]] = []

        def import_credentials_bulk(self, lines: list[str], delimiter: str | None = None):
            self.calls.append((lines, delimiter))
            return 4, 1, ["Row 3: bad line"]

    service = FakeService()
    view_model = AccountViewModel(service)
    results: list[tuple[int, int, list[str]]] = []
    view_model.import_finished.connect(
        lambda inserted, duplicates, errors: results.append((inserted, duplicates, errors))
    )

    view_model.import_accounts(["a@example.com:secret"], ",")
    qtbot.waitUntil(lambda: results == [(4, 1, ["Row 3: bad line"])], timeout=2000)

    assert service.calls == [(["a@example.com:secret"], ",")]
    assert results[-1] == (4, 1, ["Row 3: bad line"])


def test_window_shows_mail_config_button_only_with_service(qtbot: QtBot) -> None:
    without_service = AccountWindow()
    qtbot.addWidget(without_service)
    assert without_service.mail_config_button.isHidden()

    service = MailServerConfigService(FakeMailRepository(), FakeMailProbe())
    with_service = AccountWindow(mail_config_service=service)
    qtbot.addWidget(with_service)

    assert not with_service.mail_config_button.isHidden()


def test_window_opens_mail_config_dialog(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    service = MailServerConfigService(FakeMailRepository(), FakeMailProbe())
    window = AccountWindow(mail_config_service=service)
    qtbot.addWidget(window)
    opened: list[object] = []
    monkeypatch.setattr(
        account_window_module.MailServerConfigDialog,
        "exec",
        lambda dialog: opened.append(dialog),
    )

    window._open_mail_config_dialog()

    assert len(opened) == 1


def test_window_and_dialogs_initialize_without_services(qtbot: QtBot) -> None:
    window = AccountWindow()
    qtbot.addWidget(window)
    window._search()
    window._reset()
    window._start_balance_check([])
    window._batch_progress_update([], 0, 0)
    window._check_selected()
    window._delete_selected()

    account_dialog = AccountDialog(window)
    account_dialog.identifier.setText("player@example.com")
    account_dialog._validate()
    import_dialog = BulkImportDialog(window)
    import_dialog.text.setPlainText("player@example.com:secret")

    assert import_dialog.lines() == ["player@example.com:secret"]
    assert account_dialog.identifier.toolTip() == ("Địa chỉ email bắt buộc để định danh tài khoản")
    assert not hasattr(account_dialog, "note")
    assert not hasattr(account_dialog, "tags")
    email_labels = [
        label.text() for label in account_dialog.findChildren(QLabel) if "Email" in label.text()
    ]
    assert email_labels == ['Email <span style="color: #d92d20;">*</span>']
    assert hasattr(account_dialog, "recovery_email")
    assert hasattr(account_dialog, "recovery_password")
    account_dialog.recovery_email.setText("rec@example.com")
    account_dialog.recovery_password.setText("SecretPass!")
    copy_buttons = [
        btn
        for btn in account_dialog.findChildren(QPushButton)
        if btn.toolTip() == "Sao chép vào clipboard" or btn.text() in ("Copy", "📋")
    ]
    assert len(copy_buttons) == 4
    copy_buttons[0].click()
    assert QApplication.clipboard().text() == "player@example.com"
    copy_buttons[2].click()
    assert QApplication.clipboard().text() == "rec@example.com"
    copy_buttons[3].click()
    assert QApplication.clipboard().text() == "SecretPass!"


def test_account_dialog_rejects_missing_email(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = AccountWindow()
    qtbot.addWidget(window)
    dialog = AccountDialog(window)
    warnings: list[tuple[str, str]] = []

    def record_warning(
        _parent: object, title: str, message: str, *_args: object, **_kwargs: object
    ) -> None:
        warnings.append((title, message))

    monkeypatch.setattr("xbox_manager.ui.views.account_window.QMessageBox.warning", record_warning)

    dialog._validate()

    assert warnings == [("Thiếu email", "Vui lòng nhập địa chỉ email bắt buộc.")]


def test_account_dialog_rejects_future_received_at(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = AccountWindow()
    qtbot.addWidget(window)
    dialog = AccountDialog(window)
    dialog.identifier.setText("player@example.com")

    future = QDateTime.currentDateTime().addDays(1)
    dialog.received_at.setDateTime(future)

    assert dialog.received_at.minimumWidth() >= 220
    assert dialog.received_at.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding
    assert dialog.received_at.maximumDateTime() >= QDateTime.currentDateTime().addSecs(-10)
    assert dialog.received_at.dateTime() <= dialog.received_at.maximumDateTime()

    monkeypatch.setattr(
        "xbox_manager.ui.views.account_window.QMessageBox.warning", lambda *args, **kwargs: None
    )
    dialog._validate()


def test_window_columns_follow_fixed_and_stretch_policy(qtbot: QtBot) -> None:
    window = AccountWindow()
    qtbot.addWidget(window)
    header = window.table.horizontalHeader()

    assert header.sectionResizeMode(0) == QHeaderView.ResizeMode.Fixed
    assert header.sectionSize(0) == 40
    for column in (1, 2, 3, 4, 5):
        assert header.sectionResizeMode(column) == QHeaderView.ResizeMode.Stretch
    assert header.sectionResizeMode(6) == QHeaderView.ResizeMode.Fixed
    assert header.sectionSize(6) == 140
    assert header.sectionResizeMode(7) == QHeaderView.ResizeMode.Fixed
    assert header.sectionSize(7) == 250
    assert window.table.isColumnHidden(2)
    assert window.table.isColumnHidden(3)


def test_window_page_size_combo_updates_view_model(qtbot: QtBot) -> None:
    window = AccountWindow()
    qtbot.addWidget(window)

    assert window.page_size.count() == 4
    assert [window.page_size.itemData(index) for index in range(4)] == [20, 50, 100, 200]
    assert [window.page_size.itemText(index) for index in range(4)] == [
        "20 / trang",
        "50 / trang",
        "100 / trang",
        "200 / trang",
    ]
    assert window.page_size.currentData() == 20

    window.page_size.setCurrentIndex(2)

    assert window.view_model.page_size == 100


def test_window_reload_button_refreshes_current_page(qtbot: QtBot) -> None:
    window = AccountWindow()
    qtbot.addWidget(window)
    window.view_model.model.set_items([make_item()])

    assert window.reload_button.text() == "Làm mới"
    assert window.reload_button.toolTip() == "Làm mới danh sách tài khoản và quốc gia"
    window.reload_button.click()

    assert window.view_model.model.rowCount() == 0
    assert window.country_combo.count() == 1


def test_window_reload_refreshes_countries_without_duplicates(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = AccountWindow()
    qtbot.addWidget(window)
    refresh_calls: list[str] = []
    countries = [("US", 2), ("CA", 1)]

    monkeypatch.setattr(window.view_model, "load_countries", lambda: countries)
    monkeypatch.setattr(
        window.view_model, "refresh_current_page", lambda: refresh_calls.append("refresh")
    )
    window._load_countries()
    window.country_combo.setCurrentIndex(window.country_combo.findData("US"))

    countries = [("US", 3), ("CA", 2), ("GB", 1)]
    window.reload_button.click()

    assert refresh_calls == ["refresh"]
    assert window.country_combo.count() == 4
    assert window.country_combo.currentData() == "US"
    assert window.country_combo.itemText(window.country_combo.currentIndex()) == "US (3)"


def test_window_action_buttons_have_semantic_styles(qtbot: QtBot) -> None:
    window = AccountWindow()
    qtbot.addWidget(window)
    style = window.styleSheet()

    assert window.balance_button.objectName() == "success"
    assert window.import_button.objectName() == "purple"
    assert window.export_button.objectName() == "teal"
    assert window.reload_button.objectName() == "secondary"
    for selector in ("#success", "#purple", "#teal", "#secondary"):
        assert f"QPushButton{selector}" in style
    assert "selection-background-color: #dbeafe" in style
    assert "selection-color: #0f172a" in style
    assert "QTableView::item:selected" in style
    assert "QTableView::item:selected:hover" in style


def test_window_clicking_checkbox_column_toggles_row(qtbot: QtBot) -> None:
    window = AccountWindow()
    qtbot.addWidget(window)
    window.resize(1280, 760)
    window.show()
    qtbot.wait(0)
    window.view_model.model.set_items([make_item()])
    index = window.view_model.model.index(0, 0)
    position = window.table.visualRect(index).center()

    qtbot.mouseClick(window.table.viewport(), Qt.MouseButton.LeftButton, pos=position)
    assert window.view_model.model.selected_account_ids == {1}

    qtbot.mouseClick(window.table.viewport(), Qt.MouseButton.LeftButton, pos=position)
    assert window.view_model.model.selected_account_ids == set()


def test_window_export_csv_with_passwords(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    from PySide6.QtWidgets import QFileDialog

    service = MagicMock()
    service.list_distinct_countries.return_value = []
    service.search_accounts_page.return_value = AccountPageDTO([], 0, 0, 20)
    service.get_account_password.side_effect = lambda account_id: (
        "DecryptedPass!123" if account_id == 1 else None
    )

    window = AccountWindow(service=service)
    qtbot.addWidget(window)
    item1 = make_item(1)
    item2 = make_item(2)
    window.view_model.model.set_items([item1, item2])

    export_file = tmp_path / "exported.csv"

    def mock_save_file(*_args: object, **_kwargs: object) -> tuple[str, str]:
        return str(export_file), "CSV (*.csv)"

    monkeypatch.setattr(QFileDialog, "getSaveFileName", mock_save_file)

    window._export()

    assert export_file.exists()
    content = export_file.read_text(encoding="utf-8-sig")
    lines = content.splitlines()
    assert lines[0] == "Email,Password,Tên hiển thị,Quốc gia,Số dư,Trạng thái"
    assert lines[1] == "account1@outlook.com,DecryptedPass!123,Player,US,,NoData"
    assert lines[2] == "account2@outlook.com,,Player,US,,NoData"


def test_window_export_csv_fetches_all_pages_from_service(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    from PySide6.QtWidgets import QFileDialog

    service = MagicMock()
    service.list_distinct_countries.return_value = []
    items_page_1 = [make_item(1), make_item(2)]
    items_page_2 = [make_item(3)]

    def mock_search_page(
        _filter: object, offset: int = 0, limit: int = 1000, **_kwargs: object
    ) -> AccountPageDTO[AccountListItemDTO]:
        if offset == 0:
            return AccountPageDTO(items_page_1, 3, 0, limit)
        return AccountPageDTO(items_page_2, 3, 2, limit)

    service.search_accounts_page.side_effect = mock_search_page
    service.get_account_password.side_effect = lambda account_id: f"Pass_{account_id}"

    window = AccountWindow(service=service)
    qtbot.addWidget(window)
    window.view_model.model.set_items([make_item(99)])

    export_file = tmp_path / "full_export.csv"

    def mock_save_file(*_args: object, **_kwargs: object) -> tuple[str, str]:
        return str(export_file), "CSV (*.csv)"

    monkeypatch.setattr(QFileDialog, "getSaveFileName", mock_save_file)

    window._export()

    assert export_file.exists()
    content = export_file.read_text(encoding="utf-8-sig")
    lines = content.splitlines()
    assert len(lines) == 4
    assert lines[0] == "Email,Password,Tên hiển thị,Quốc gia,Số dư,Trạng thái"
    assert lines[1].startswith("account1@outlook.com,Pass_1")
    assert lines[2].startswith("account2@outlook.com,Pass_2")
    assert lines[3].startswith("account3@outlook.com,Pass_3")


def test_row_action_ignores_check_while_account_is_syncing(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = AccountWindow()
    qtbot.addWidget(window)
    window.view_model.model.set_items([make_item()])
    window.view_model.model.mark_syncing([1])
    started: list[list[int]] = []
    monkeypatch.setattr(window, "_start_balance_check", lambda ids: started.append(list(ids)))

    window._row_action(0, "check")

    assert started == []


def test_row_action_ignores_check_while_account_is_tracked(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = AccountWindow()
    qtbot.addWidget(window)
    window.view_model.model.set_items([make_item()])
    window._checking_account_ids.add(1)
    started: list[list[int]] = []
    monkeypatch.setattr(window, "_start_balance_check", lambda ids: started.append(list(ids)))

    window._row_action(0, "check")

    assert started == []


def test_delete_rows_removes_multiple_accounts_and_tracking(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    service = MagicMock()
    service.search_accounts_page.return_value = AccountPageDTO([], 0, 0, 20)
    window = AccountWindow(service=service)
    qtbot.addWidget(window)
    window.view_model.model.set_items([make_item(1), make_item(2), make_item(3)])
    window._pending_balance_ids = [2, 3]
    window._checking_account_ids.update({1, 2})
    monkeypatch.setattr(
        account_window_module.QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )

    window._delete_rows([0, 1])

    service.delete_accounts_bulk.assert_called_once_with([1, 2])
    service.delete_account.assert_not_called()
    assert window._pending_balance_ids == [3]
    assert window._checking_account_ids == set()


def test_delete_rows_single_account_keeps_existing_behavior(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    service = MagicMock()
    service.search_accounts_page.return_value = AccountPageDTO([], 0, 0, 20)
    window = AccountWindow(service=service)
    qtbot.addWidget(window)
    window.view_model.model.set_items([make_item(1), make_item(2)])
    monkeypatch.setattr(
        account_window_module.QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )

    window._delete_rows([1])

    service.delete_account.assert_called_once_with(2)
    service.delete_accounts_bulk.assert_not_called()


def test_delete_selected_clears_balance_tracking(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    service = MagicMock()
    service.search_accounts_page.return_value = AccountPageDTO([], 0, 0, 20)
    window = AccountWindow(service=service)
    qtbot.addWidget(window)
    window._pending_balance_ids = [1, 2]
    window._checking_account_ids.update({1, 3})
    monkeypatch.setattr(window, "_effective_selected_ids", lambda: {1})
    monkeypatch.setattr(
        account_window_module.QMessageBox,
        "question",
        lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
    )

    window._delete_selected()

    service.delete_accounts_bulk.assert_called_once_with([1])
    assert window._pending_balance_ids == [2]
    assert window._checking_account_ids == {3}


def test_start_balance_check_skips_account_ids_already_in_flight(
    qtbot: QtBot,
) -> None:
    from unittest.mock import MagicMock

    window = AccountWindow(balance_check_service=MagicMock())
    qtbot.addWidget(window)
    window._checking_account_ids.add(1)

    window._start_balance_check([1])

    assert window._checking_account_ids == {1}
    assert window._pending_balance_ids == []


def test_balance_finished_releases_tracked_account_ids(qtbot: QtBot) -> None:
    window = AccountWindow()
    qtbot.addWidget(window)
    window._checking_account_ids.update({1, 2})

    window._balance_finished(2, 1, 1)

    assert window._checking_account_ids == set()


def test_balance_failed_releases_tracked_account_ids(qtbot: QtBot) -> None:
    window = AccountWindow()
    qtbot.addWidget(window)
    window._checking_account_ids.update({1, 2})

    window._balance_failed("boom")

    assert window._checking_account_ids == set()


def _install_fake_worker(monkeypatch: pytest.MonkeyPatch) -> type:
    from unittest.mock import MagicMock

    import xbox_manager.ui.views.account_window as account_window_module

    class FakeWorker:
        DEFAULT_CONCURRENCY = 5
        created: ClassVar[list["FakeWorker"]] = []

        def __init__(
            self,
            *,
            service: object,
            account_ids: list[int],
            concurrency: int,
            parent: object = None,
        ) -> None:
            self.service = service
            self.account_ids = list(account_ids)
            self.concurrency = concurrency
            self.parent = parent
            self.signals = MagicMock()
            self.finished = MagicMock()
            self.started = False
            self._running = True
            FakeWorker.created.append(self)

        def start(self) -> None:
            self.started = True

        def isRunning(self) -> bool:  # noqa: N802 - Qt API name
            return self._running

        def deleteLater(self) -> None:  # noqa: N802 - Qt API name
            return None

        def cancel(self) -> None:
            self._cancelled = True

        def wait(self, _timeout: int) -> bool:
            return True

        def finish(self) -> None:
            self._running = False

    monkeypatch.setattr(account_window_module, "BalanceCheckWorker", FakeWorker)
    return FakeWorker


def test_start_balance_check_uses_one_worker_for_the_whole_batch(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    fake_worker = _install_fake_worker(monkeypatch)
    window = AccountWindow(balance_check_service=MagicMock())
    qtbot.addWidget(window)
    window.view_model.model.set_items([make_item(i) for i in range(1, 13)])

    window._start_balance_check(list(range(1, 13)))

    assert len(fake_worker.created) == 1
    worker = fake_worker.created[0]
    assert worker.account_ids == list(range(1, 13))
    assert worker.concurrency == 5
    assert worker.started is True
    assert window._checking_account_ids == set(range(1, 13))
    assert window._pending_balance_ids == []
    assert window._active_worker is worker


def test_new_selection_waits_for_the_active_worker(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    fake_worker = _install_fake_worker(monkeypatch)
    window = AccountWindow(balance_check_service=MagicMock())
    qtbot.addWidget(window)
    window.view_model.model.set_items([make_item(i) for i in range(1, 15)])

    window._start_balance_check(list(range(1, 13)))
    window._start_balance_check([13, 14])

    assert len(fake_worker.created) == 1
    assert window._pending_balance_ids == [13, 14]
    assert window.view_model.model.item_at(12).view_state == ViewState.SYNCING

    fake_worker.created[0].finish()
    window._balance_finished(12, 12, 0)

    assert len(fake_worker.created) == 2
    assert fake_worker.created[1].account_ids == [13, 14]
    assert window._pending_balance_ids == []
    assert window._checking_account_ids == {13, 14}


def test_batch_progress_releases_account_ids_immediately(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    from xbox_manager.core.entities import Account

    fake_worker = _install_fake_worker(monkeypatch)
    window = AccountWindow(balance_check_service=MagicMock())
    qtbot.addWidget(window)
    window.view_model.model.set_items([make_item(1), make_item(2)])
    window._start_balance_check([1, 2])
    window.view_model.model.mark_syncing([1, 2])

    accounts = [
        Account(identifier="u1@test.com", id=1, last_sync_status=SyncStatus.SUCCESS),
        Account(identifier="u2@test.com", id=2, last_sync_status=SyncStatus.FAILED),
    ]
    window._batch_progress_update(accounts, 2, 2)

    assert window._checking_account_ids == set()
    assert window.progress.value() == 2
    assert window.view_model.model.item_at(0).view_state != ViewState.SYNCING
    assert fake_worker.created[0].started is True


def test_start_balance_check_marks_rows_syncing_before_worker_runs(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import MagicMock

    _install_fake_worker(monkeypatch)
    window = AccountWindow(balance_check_service=MagicMock())
    qtbot.addWidget(window)
    window.view_model.model.set_items([make_item(1), make_item(2)])

    window._start_balance_check([1])

    assert window.view_model.model.item_at(0).view_state == ViewState.SYNCING
    assert window.view_model.model.item_at(1).view_state != ViewState.SYNCING

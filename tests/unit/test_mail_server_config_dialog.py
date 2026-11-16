"""Unit tests for mail server configuration dialog, form, and table model."""

from datetime import UTC, datetime
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QMessageBox
from pytestqt.qtbot import QtBot

from tests.unit.mail_config_fakes import FakeMailProbe, FakeMailRepository
from xbox_manager.core.dto import (
    MailConnectionTestResult,
    MailProbeErrorCode,
    MailProbeStage,
    MailServerConfig,
    MailServerConfigInputDTO,
    MailServerConfigListItemDTO,
)
from xbox_manager.services.mail_server_config_service import MailServerConfigService
from xbox_manager.ui.models.mail_server_config_table_model import (
    MailServerConfigTableModel,
)
from xbox_manager.ui.viewmodels.mail_server_config_view_model import (
    MailServerConfigViewModel,
)
from xbox_manager.ui.views import mail_server_config_dialog as dialog_module
from xbox_manager.ui.views.mail_server_config_dialog import MailServerConfigDialog
from xbox_manager.ui.views.mail_server_config_form_dialog import (
    MailServerConfigFormDialog,
)


def _service(
    repo: FakeMailRepository | None = None,
    probe: FakeMailProbe | None = None,
) -> tuple[MailServerConfigService, FakeMailRepository]:
    repository = repo or FakeMailRepository()
    return MailServerConfigService(repository, probe or FakeMailProbe()), repository


def _item(
    config_id: int = 1,
    domain: str = "example.test",
    host: str = "mail.example.test",
    port: int = 993,
    enabled: bool = True,
    credential_count: int = 0,
) -> MailServerConfigListItemDTO:
    return MailServerConfigListItemDTO(
        id=config_id,
        domain=domain,
        mail_host=host,
        port=port,
        use_ssl=True,
        enabled=enabled,
        credential_count=credential_count,
        updated_at=datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC),
    )


@pytest.mark.unit
class TestMailServerConfigTableModel:
    def test_projects_columns_and_standard_roles(self) -> None:
        model = MailServerConfigTableModel([_item()])

        assert model.rowCount() == 1
        assert model.columnCount() == 6
        assert model.headerData(0, Qt.Orientation.Horizontal) == "Domain"
        assert model.data(model.index(0, 0)) == "example.test"
        assert model.data(model.index(0, 1)) == "mail.example.test"
        assert model.data(model.index(0, 2)) == "993"
        assert model.data(model.index(0, 3)) == "🔒 Có"
        assert model.data(model.index(0, 4)) == "● Bật"
        assert model.data(model.index(0, 5)) == ""

    def test_custom_roles_expose_config_metadata(self) -> None:
        model = MailServerConfigTableModel([_item(enabled=False, credential_count=7)])
        index = model.index(0, 0)

        assert model.data(index, MailServerConfigTableModel.ConfigIdRole) == 1
        assert model.data(index, MailServerConfigTableModel.EnabledRole) is False
        assert model.data(index, MailServerConfigTableModel.CredentialCountRole) == 7
        assert model.data(index, Qt.ItemDataRole.ToolTipRole) == ("7 tài khoản đang dùng miền này.")

    def test_test_state_and_result_update_status(self) -> None:
        model = MailServerConfigTableModel([_item()])

        model.set_testing(1)
        assert model.data(model.index(0, 4)) == "● Bật\nĐang kiểm tra..."

        model.set_test_result(
            1,
            MailConnectionTestResult(
                ok=True,
                stage=MailProbeStage.DONE,
                latency_ms=38,
            ),
        )
        assert model.data(model.index(0, 4)) == "● Bật\n✓ 38 ms"
        assert model.data(model.index(0, 4), Qt.ItemDataRole.ToolTipRole) == (
            "Kết nối thành công · 38 ms"
        )

        model.set_test_result(
            1,
            MailConnectionTestResult(
                ok=False,
                stage=MailProbeStage.TCP,
                latency_ms=None,
                error_code=MailProbeErrorCode.TIMEOUT,
            ),
        )
        assert model.data(model.index(0, 4)) == "● Bật\n✗ TIMEOUT"

        model.clear_test(1)
        assert model.data(model.index(0, 4)) == "● Bật"
        assert model.data(model.index(0, 4), MailServerConfigTableModel.TestStateRole) is None

    def test_reset_filters_stale_test_state_for_removed_rows(self) -> None:
        model = MailServerConfigTableModel([_item()])
        model.set_testing(1)

        model.set_items([_item(config_id=2, domain="other.test")])

        assert model.rowCount() == 1
        assert model.data(model.index(0, 4)) == "● Bật"
        assert model.data(model.index(0, 4), MailServerConfigTableModel.TestStateRole) is None

    def test_empty_model_has_no_rows(self) -> None:
        model = MailServerConfigTableModel()

        assert model.rowCount() == 0
        assert model.columnCount() == 6
        assert model.data(model.index(0, 0)) is None


@pytest.mark.unit
class TestMailServerConfigViewModel:
    def test_refresh_projects_items_and_summary(self) -> None:
        repo = FakeMailRepository()
        repo.seed(MailServerConfig(domain="alpha.test", mail_host="mail.alpha.test"))
        repo.seed(
            MailServerConfig(
                domain="beta.test",
                mail_host="mail.beta.test",
                enabled=False,
            )
        )
        service, _ = _service(repo)
        view_model = MailServerConfigViewModel(service)
        configs: list[list[MailServerConfigListItemDTO]] = []
        summaries: list[tuple[int, int, int, int]] = []
        view_model.configs_changed.connect(configs.append)
        view_model.summary_changed.connect(
            lambda total, enabled, disabled, pending: summaries.append(
                (total, enabled, disabled, pending)
            )
        )

        view_model.refresh()

        assert [item.domain for item in view_model.items] == ["alpha.test", "beta.test"]
        assert configs[-1] == view_model.items
        assert summaries[-1] == (2, 1, 1, 0)

    def test_refresh_surfaces_safe_error(self) -> None:
        repo = FakeMailRepository()
        service, _ = _service(repo)
        view_model = MailServerConfigViewModel(service)
        errors: list[str] = []
        view_model.error_occurred.connect(errors.append)

        def _raise(_query: str | None) -> list[MailServerConfigListItemDTO]:
            raise RuntimeError("database password leaked")

        repo.list_server_config_items = _raise  # type: ignore[method-assign]

        view_model.refresh()

        assert errors == ["Không tải được cấu hình máy chủ mail. Vui lòng thử lại."]
        assert view_model.loading is False

    def test_search_query_filters_items(self) -> None:
        repo = FakeMailRepository()
        repo.seed(MailServerConfig(domain="alpha.test", mail_host="mail.alpha.test"))
        repo.seed(MailServerConfig(domain="beta.test", mail_host="mail.beta.test"))
        service, _ = _service(repo)
        view_model = MailServerConfigViewModel(service)

        view_model.set_query("beta")

        assert [item.domain for item in view_model.items] == ["beta.test"]

    def test_stale_test_result_is_ignored(self) -> None:
        service, _ = _service()
        view_model = MailServerConfigViewModel(service)

        sequence = view_model.next_test_request("1")
        result = MailConnectionTestResult(ok=True, stage=MailProbeStage.DONE, latency_ms=10)

        assert view_model.apply_test_result("1", sequence + 1, result) is False

    def test_create_and_update_delegate_to_service(self) -> None:
        service, repo = _service()
        view_model = MailServerConfigViewModel(service)
        successes: list[str] = []
        view_model.operation_succeeded.connect(successes.append)

        created = view_model.create(
            MailServerConfigInputDTO(
                domain="example.test",
                mail_host="mail.example.test",
            )
        )

        assert created is not None
        updated = view_model.update(
            created.id or 0,
            MailServerConfigInputDTO(
                domain="example.test",
                mail_host="imap.example.test",
                port=1993,
            ),
        )

        assert updated is not None
        assert updated.mail_host == "imap.example.test"
        assert repo.list_server_configs()[0].port == 1993
        assert len(successes) == 2

    def test_create_duplicate_returns_none_and_reports_error(self) -> None:
        repo = FakeMailRepository()
        repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        service, _ = _service(repo)
        view_model = MailServerConfigViewModel(service)
        errors: list[str] = []
        view_model.error_occurred.connect(errors.append)

        created = view_model.create(
            MailServerConfigInputDTO(
                domain="example.test",
                mail_host="imap.example.test",
            )
        )

        assert created is None
        assert len(errors) == 1
        assert "example.test" in errors[0]

    def test_operations_report_success_and_failure(self) -> None:
        repo = FakeMailRepository()
        stored = repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        service, _ = _service(repo)
        view_model = MailServerConfigViewModel(service)
        successes: list[str] = []
        errors: list[str] = []
        view_model.operation_succeeded.connect(successes.append)
        view_model.error_occurred.connect(errors.append)

        toggled = view_model.toggle(stored.id or 0, False)
        assert toggled is not None
        assert not toggled.enabled
        assert any("đã tắt" in message.lower() for message in successes)

        assert view_model.delete(999) is False
        assert errors

        assert view_model.delete(stored.id or 0) is True


@pytest.mark.unit
class TestMailServerConfigDialog:
    def _dialog(
        self,
        qtbot: QtBot,
        repo: FakeMailRepository | None = None,
    ) -> tuple[MailServerConfigDialog, FakeMailRepository]:
        service, repository = _service(repo)
        dialog = MailServerConfigDialog(service)
        qtbot.addWidget(dialog)
        dialog.show()
        return dialog, repository

    def test_empty_state_shows_call_to_action(self, qtbot: QtBot) -> None:
        dialog, _ = self._dialog(qtbot)

        assert dialog._model.rowCount() == 0
        assert dialog.empty_label.isVisible()
        assert not dialog.table.isVisible()
        assert dialog.total_label.text() == "Tổng: 0"
        assert dialog.unconfigured_label.text() == ""

    def test_populated_state_projects_rows_and_summary(self, qtbot: QtBot) -> None:
        repo = FakeMailRepository()
        repo.seed(MailServerConfig(domain="alpha.test", mail_host="mail.alpha.test"))
        repo.seed(
            MailServerConfig(
                domain="beta.test",
                mail_host="mail.beta.test",
                enabled=False,
            )
        )
        repo.credential_counts["beta.test"] = 3
        dialog, _ = self._dialog(qtbot, repo)

        assert dialog._model.rowCount() == 2
        assert dialog.total_label.text() == "Tổng: 2"
        assert dialog.enabled_label.text() == "Bật: 1"
        assert dialog.disabled_label.text() == "Tắt: 1"
        assert dialog.table.isVisible()
        assert not dialog.empty_label.isVisible()

    def test_search_input_filters_rows_after_debounce(self, qtbot: QtBot) -> None:
        repo = FakeMailRepository()
        repo.seed(MailServerConfig(domain="alpha.test", mail_host="mail.alpha.test"))
        repo.seed(MailServerConfig(domain="beta.test", mail_host="mail.beta.test"))
        dialog, _ = self._dialog(qtbot, repo)

        dialog.search_input.setText("beta")
        qtbot.waitUntil(lambda: dialog._model.rowCount() == 1, timeout=2000)

        assert dialog._model.data(dialog._model.index(0, 0)) == "beta.test"

    def test_toggle_row_persists_state_and_emits_change(self, qtbot: QtBot) -> None:
        repo = FakeMailRepository()
        stored = repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        dialog, _ = self._dialog(qtbot, repo)
        emitted: list[bool] = []
        dialog.configs_changed.connect(lambda: emitted.append(True))

        dialog._toggle_row(0)

        updated = repo.get_server_config(stored.id or 0)
        assert updated is not None
        assert not updated.enabled
        assert emitted == [True]
        assert dialog.total_label.text() == "Tổng: 1"

    def test_toggle_row_for_selected_state_column_click(self, qtbot: QtBot) -> None:
        repo = FakeMailRepository()
        repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        dialog, _ = self._dialog(qtbot, repo)

        dialog._on_table_clicked(dialog._model.index(0, 4))
        dialog._on_table_clicked(dialog._model.index(0, 2))
        dialog._on_table_clicked(dialog._model.index(0, 7))

        assert dialog._model.item_at(0).enabled is False

    def test_delete_row_requires_confirmation(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = FakeMailRepository()
        repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        dialog, _ = self._dialog(qtbot, repo)
        monkeypatch.setattr(
            dialog_module.QMessageBox,
            "question",
            lambda *_args, **_kwargs: QMessageBox.StandardButton.No,
        )

        dialog._delete_row(0)

        assert dialog._model.rowCount() == 1

    def test_delete_row_removes_confirmed_config(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = FakeMailRepository()
        repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        dialog, _ = self._dialog(qtbot, repo)
        emitted: list[bool] = []
        dialog.configs_changed.connect(lambda: emitted.append(True))
        monkeypatch.setattr(
            dialog_module.QMessageBox,
            "question",
            lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes,
        )

        dialog._delete_row(0)

        assert dialog._model.rowCount() == 0
        assert dialog.empty_label.isVisible()
        assert emitted == [True]

    def test_row_action_dispatches_to_handler(self, qtbot: QtBot) -> None:
        dialog, _ = self._dialog(qtbot)
        calls: list[tuple[str, int]] = []
        dialog._test_row = lambda row: calls.append(("test", row))  # type: ignore[method-assign]
        dialog._edit_row = lambda row: calls.append(("edit", row))  # type: ignore[method-assign]
        dialog._delete_row = lambda row: calls.append(("delete", row))  # type: ignore[method-assign]

        dialog._on_row_action(4, "test")
        dialog._on_row_action(2, "edit")
        dialog._on_row_action(0, "delete")
        dialog._on_row_action(0, "unknown")

        assert calls == [("test", 4), ("edit", 2), ("delete", 0)]

    def test_prefill_domain_opens_form_with_conventional_host(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        service, _ = _service()
        forms: list[MailServerConfigFormDialog] = []

        def _reject(form: MailServerConfigFormDialog) -> int:
            forms.append(form)
            return QDialog.DialogCode.Rejected

        monkeypatch.setattr(MailServerConfigFormDialog, "exec", _reject)

        dialog = MailServerConfigDialog(service, prefill_domain=" Example.TEST ")
        qtbot.addWidget(dialog)
        qtbot.waitUntil(lambda: bool(forms), timeout=2000)

        assert forms[0].domain_input.text() == "example.test"
        assert forms[0].host_input.text() == "mail.example.test"

    def test_edit_row_loads_existing_config(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = FakeMailRepository()
        repo.seed(
            MailServerConfig(
                domain="example.test",
                mail_host="imap.example.test",
                port=1993,
            )
        )
        dialog, _ = self._dialog(qtbot, repo)
        forms: list[MailServerConfigFormDialog] = []

        def _reject(form: MailServerConfigFormDialog) -> int:
            forms.append(form)
            return QDialog.DialogCode.Rejected

        monkeypatch.setattr(MailServerConfigFormDialog, "exec", _reject)

        dialog._edit_row(0)

        assert len(forms) == 1
        assert forms[0].domain_input.text() == "example.test"
        assert forms[0].host_input.text() == "imap.example.test"
        assert forms[0].port_input.value() == 1993

    def test_edit_row_for_missing_config_refreshes(self, qtbot: QtBot) -> None:
        dialog, repo = self._dialog(qtbot)
        repo.seed(MailServerConfig(domain="other.test", mail_host="mail.other.test"))
        dialog._model.set_items([_item(config_id=42, domain="gone.test")])

        dialog._edit_row(0)

        assert dialog._model.data(dialog._model.index(0, 0)) == "other.test"

    def test_out_of_range_row_is_ignored(self, qtbot: QtBot) -> None:
        dialog, _ = self._dialog(qtbot)

        dialog._toggle_row(0)
        dialog._delete_row(0)
        dialog._test_row(0)
        dialog._on_double_click(dialog._model.index(0, 0))

        assert dialog._model.rowCount() == 0
        assert not dialog.empty_label.isHidden()

    def test_worker_result_is_ignored_after_dialog_closes(self, qtbot: QtBot) -> None:
        dialog, _ = self._dialog(qtbot)
        dialog.reject()
        dialog.status_label.setText("unchanged")

        dialog._on_test_finished(
            "1",
            1,
            MailConnectionTestResult(ok=True, stage=MailProbeStage.DONE, latency_ms=10),
        )

        assert dialog.status_label.text() == "unchanged"


@pytest.mark.unit
class TestMailServerConfigFormDialog:
    def _form(
        self,
        qtbot: QtBot,
        repo: FakeMailRepository | None = None,
        **kwargs: Any,
    ) -> tuple[MailServerConfigFormDialog, FakeMailRepository]:
        service, repository = _service(repo)
        form = MailServerConfigFormDialog(service, **kwargs)
        qtbot.addWidget(form)
        form.show()
        return form, repository

    def test_defaults_to_imaps_and_locks_ssl(self, qtbot: QtBot) -> None:
        form, _ = self._form(qtbot)

        assert form.port_input.value() == 993
        assert form.ssl_checkbox.isChecked()
        assert not form.ssl_checkbox.isEnabled()
        assert form.enabled_checkbox.isChecked()
        assert form.preview_label.text() == "Nhập domain và host để xem chuỗi kết nối."
        assert not form.error_label.isVisible()

    def test_domain_entry_autofills_conventional_host(self, qtbot: QtBot) -> None:
        form, _ = self._form(qtbot)

        qtbot.keyClicks(form.domain_input, "Example.TEST")

        assert form.domain_input.text() == "Example.TEST"
        assert form.host_input.text() == "mail.example.test"
        assert "Example.TEST" not in form.host_input.text()
        assert form.preview_label.text() == "imaps://mail.example.test:993"

    def test_prefill_populates_domain_and_host(self, qtbot: QtBot) -> None:
        form, _ = self._form(qtbot, prefill_domain="hc0210.top")

        assert form.domain_input.text() == "hc0210.top"
        assert form.host_input.text() == "mail.hc0210.top"
        assert "được phát hiện" in form.host_hint.text()

    def test_manual_host_is_preserved_when_domain_changes(self, qtbot: QtBot) -> None:
        form, _ = self._form(qtbot)

        qtbot.keyClicks(form.domain_input, "first.test")
        form.host_input.clear()
        qtbot.keyClicks(form.host_input, "imap.custom.test")
        form.domain_input.clear()
        qtbot.keyClicks(form.domain_input, "second.test")

        assert form.host_input.text() == "imap.custom.test"

    def test_prefilled_form_keeps_existing_host_when_domain_edited(self, qtbot: QtBot) -> None:
        repo = FakeMailRepository()
        stored = repo.seed(MailServerConfig(domain="example.test", mail_host="imap.example.test"))
        form, _ = self._form(qtbot, repo, config=stored)

        form.domain_input.setText("changed.test")

        assert form.host_input.text() == "imap.example.test"

    def test_changing_port_updates_hint_and_preview(self, qtbot: QtBot) -> None:
        form, _ = self._form(qtbot)
        qtbot.keyClicks(form.domain_input, "example.test")

        form.port_input.setValue(143)
        assert "STARTTLS" in form.port_hint.text()

        form.port_input.setValue(1993)
        assert "993 là mặc định" in form.port_hint.text()
        assert form.preview_label.text() == "imaps://mail.example.test:1993"

    def test_save_creates_config(self, qtbot: QtBot) -> None:
        form, repo = self._form(qtbot)
        qtbot.keyClicks(form.domain_input, "example.test")
        form.enabled_checkbox.setChecked(False)

        form.save_button.click()

        assert form.result() == QDialog.DialogCode.Accepted
        assert form.saved_config is not None
        assert form.saved_config.domain == "example.test"
        assert form.saved_config.mail_host == "mail.example.test"
        assert form.saved_config.enabled is False
        stored = repo.list_server_configs()
        assert len(stored) == 1
        assert stored[0].port == 993

    def test_save_updates_existing_config(self, qtbot: QtBot) -> None:
        repo = FakeMailRepository()
        stored = repo.seed(
            MailServerConfig(
                domain="example.test",
                mail_host="mail.example.test",
                enabled=False,
            )
        )
        form, _ = self._form(qtbot, repo, config=stored)
        form.host_input.clear()
        qtbot.keyClicks(form.host_input, "imap.example.test")
        form.port_input.setValue(1993)
        form.enabled_checkbox.setChecked(True)

        form.save_button.click()

        assert form.result() == QDialog.DialogCode.Accepted
        updated = repo.get_server_config(stored.id or 0)
        assert updated is not None
        assert updated.mail_host == "imap.example.test"
        assert updated.port == 1993
        assert updated.enabled

    def test_conflict_shows_inline_error_and_stays_open(self, qtbot: QtBot) -> None:
        repo = FakeMailRepository()
        repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        form, _ = self._form(qtbot, repo)
        qtbot.keyClicks(form.domain_input, "example.test")

        form.save_button.click()

        assert form.result() != QDialog.DialogCode.Accepted
        assert form.error_label.isVisible()
        assert "đã có cấu hình" in form.error_label.text()

    def test_invalid_domain_shows_validation_error(self, qtbot: QtBot) -> None:
        form, repo = self._form(qtbot)
        qtbot.keyClicks(form.domain_input, "invalid")
        form.host_input.clear()
        qtbot.keyClicks(form.host_input, "mail.invalid.test")

        form.save_button.click()

        assert form.result() != QDialog.DialogCode.Accepted
        assert form.error_label.isVisible()
        assert repo.list_server_configs() == []

    def test_invalid_host_shows_validation_error(self, qtbot: QtBot) -> None:
        form, repo = self._form(qtbot)
        qtbot.keyClicks(form.domain_input, "example.test")
        form.host_input.clear()
        qtbot.keyClicks(form.host_input, "https://mail.example.test")

        form.save_button.click()

        assert form.error_label.isVisible()
        assert repo.list_server_configs() == []

    def test_edit_shows_credential_count(self, qtbot: QtBot) -> None:
        repo = FakeMailRepository()
        stored = repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        form, _ = self._form(qtbot, repo, config=stored, credential_count=5)

        assert "5 tài khoản" in form.credential_label.text()

    def test_cancel_rejects_without_saving(self, qtbot: QtBot) -> None:
        form, repo = self._form(qtbot)
        qtbot.keyClicks(form.domain_input, "example.test")

        form.cancel_button.click()

        assert form.result() == QDialog.DialogCode.Rejected
        assert repo.list_server_configs() == []

    def test_connection_result_is_rendered_inline(self, qtbot: QtBot) -> None:
        form, _ = self._form(qtbot)

        form._on_test_finished(
            "draft",
            1,
            MailConnectionTestResult(
                ok=True,
                stage=MailProbeStage.DONE,
                latency_ms=27,
            ),
        )

        assert form.test_button.isEnabled()
        assert form.test_status_label.text() == "Kết nối thành công · 27 ms"

        form._on_test_finished(
            "draft",
            2,
            MailConnectionTestResult(
                ok=False,
                stage=MailProbeStage.TCP,
                latency_ms=None,
                error_code=MailProbeErrorCode.TIMEOUT,
                error_message="Hết thời gian chờ.",
            ),
        )

        assert "Hết thời gian chờ." in form.test_status_label.text()

    def test_worker_failure_is_rendered_inline(self, qtbot: QtBot) -> None:
        form, _ = self._form(qtbot)

        form._on_test_failed("draft", 1, "Máy chủ không phản hồi.")

        assert form.test_button.isEnabled()
        assert "Máy chủ không phản hồi." in form.test_status_label.text()

    def test_worker_result_is_ignored_after_form_closes(self, qtbot: QtBot) -> None:
        form, _ = self._form(qtbot)
        form.reject()

        form._on_test_finished(
            "draft",
            1,
            MailConnectionTestResult(ok=True, stage=MailProbeStage.DONE, latency_ms=27),
        )

        assert form.test_status_label.text() == "Chưa kiểm tra"

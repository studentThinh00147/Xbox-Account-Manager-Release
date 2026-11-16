"""View model coordinating mail server configuration services with Qt views."""

from PySide6.QtCore import QObject, Signal

from xbox_manager.core.dto import (
    MailConnectionTestResult,
    MailDomainDiscoveryReport,
    MailProbeErrorCode,
    MailProbeStage,
    MailServerConfig,
    MailServerConfigInputDTO,
    MailServerConfigListItemDTO,
)
from xbox_manager.core.exceptions import AppError
from xbox_manager.core.protocols import MailServerConfigUseCaseProtocol

ERROR_MESSAGE = "Không tải được cấu hình máy chủ mail. Vui lòng thử lại."


class MailServerConfigViewModel(QObject):
    """Own mail configuration state and expose safe signals to the view."""

    configs_changed = Signal(list)
    summary_changed = Signal(int, int, int, int)
    loading_changed = Signal(bool)
    error_occurred = Signal(str)
    operation_succeeded = Signal(str)
    test_state_changed = Signal(str, str)
    test_result_ready = Signal(str, object)

    def __init__(
        self,
        service: MailServerConfigUseCaseProtocol,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._items: list[MailServerConfigListItemDTO] = []
        self._query = ""
        self._test_sequences: dict[str, int] = {}
        self._loading = False

    @property
    def items(self) -> list[MailServerConfigListItemDTO]:
        return list(self._items)

    @property
    def loading(self) -> bool:
        return self._loading

    def set_query(self, query: str) -> None:
        self._query = query
        self.refresh()

    def refresh(self) -> None:
        self._set_loading(True)
        try:
            items = self._service.list_configs(self._query)
            report = self._service.discovery_report(auto_create=False)
        except AppError as error:
            self.error_occurred.emit(error.message or ERROR_MESSAGE)
            return
        except Exception:
            self.error_occurred.emit(ERROR_MESSAGE)
            return
        finally:
            self._set_loading(False)
        self._items = items
        self.configs_changed.emit(list(self._items))
        self.summary_changed.emit(
            len(self._items),
            sum(1 for item in self._items if item.enabled),
            sum(1 for item in self._items if not item.enabled),
            len(report.pending_confirmation),
        )

    def create(self, input_dto: MailServerConfigInputDTO) -> MailServerConfig | None:
        try:
            created = self._service.create_config(input_dto)
        except AppError as error:
            self.error_occurred.emit(error.message)
            return None
        self.operation_succeeded.emit(f"Đã thêm cấu hình cho miền {created.domain}.")
        self.refresh()
        return created

    def update(
        self, config_id: int, input_dto: MailServerConfigInputDTO
    ) -> MailServerConfig | None:
        try:
            updated = self._service.update_config(config_id, input_dto)
        except AppError as error:
            self.error_occurred.emit(error.message)
            return None
        self.operation_succeeded.emit(f"Đã lưu cấu hình cho miền {updated.domain}.")
        self.refresh()
        return updated

    def toggle(self, config_id: int, enabled: bool) -> MailServerConfig | None:
        try:
            updated = self._service.set_enabled(config_id, enabled)
        except AppError as error:
            self.error_occurred.emit(error.message)
            return None
        state = "bật" if updated.enabled else "tắt"
        self.operation_succeeded.emit(f"Đã {state} cấu hình cho miền {updated.domain}.")
        self.refresh()
        return updated

    def delete(self, config_id: int) -> bool:
        try:
            self._service.delete_config(config_id)
        except AppError as error:
            self.error_occurred.emit(error.message)
            return False
        self.operation_succeeded.emit("Đã xóa cấu hình máy chủ mail.")
        self.refresh()
        return True

    def discovery_report(self, auto_create: bool = False) -> MailDomainDiscoveryReport:
        return self._service.discovery_report(auto_create=auto_create)

    def next_test_request(self, key: str) -> int:
        sequence = self._test_sequences.get(key, 0) + 1
        self._test_sequences[key] = sequence
        self.test_state_changed.emit(key, "running")
        return sequence

    def apply_test_result(self, key: str, sequence: int, result: MailConnectionTestResult) -> bool:
        if self._test_sequences.get(key) != sequence:
            return False
        self.test_state_changed.emit(key, "success" if result.ok else "failed")
        self.test_result_ready.emit(key, result)
        return True

    def apply_test_failure(self, key: str, sequence: int, message: str) -> bool:
        result = MailConnectionTestResult(
            ok=False,
            stage=MailProbeStage.DNS,
            latency_ms=None,
            error_code=MailProbeErrorCode.UNKNOWN,
            error_message=message,
        )
        return self.apply_test_result(key, sequence, result)

    def _set_loading(self, value: bool) -> None:
        if self._loading == value:
            return
        self._loading = value
        self.loading_changed.emit(value)

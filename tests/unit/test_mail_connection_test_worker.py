"""Unit tests for the background mail connection test worker."""

import pytest

from xbox_manager.core.dto import (
    MailConnectionTestResult,
    MailProbeStage,
    MailServerConfigInputDTO,
)
from xbox_manager.core.exceptions import ValidationError
from xbox_manager.ui.workers.mail_connection_test_worker import (
    MailConnectionTestWorker,
)


def _input() -> MailServerConfigInputDTO:
    return MailServerConfigInputDTO(
        domain="example.test",
        mail_host="mail.example.test",
        port=993,
    )


@pytest.mark.unit
class TestMailConnectionTestWorker:
    def test_success_emits_finished_result(self) -> None:
        result = MailConnectionTestResult(
            ok=True,
            stage=MailProbeStage.DONE,
            latency_ms=42,
        )

        class FakeService:
            def test_connection(
                self, _input_dto: MailServerConfigInputDTO
            ) -> MailConnectionTestResult:
                return result

        worker = MailConnectionTestWorker(FakeService(), "7", _input(), 2)
        finished: list[tuple[str, int, object]] = []
        worker.signals.finished.connect(
            lambda key, sequence, payload: finished.append((key, sequence, payload))
        )

        worker.run()

        assert finished == [("7", 2, result)]

    def test_app_error_emits_failed_message(self) -> None:
        class FakeService:
            def test_connection(
                self, _input_dto: MailServerConfigInputDTO
            ) -> MailConnectionTestResult:
                raise ValidationError("Cấu hình không hợp lệ.")

        worker = MailConnectionTestWorker(FakeService(), "7", _input(), 1)
        failed: list[tuple[str, int, str]] = []
        worker.signals.failed.connect(
            lambda key, sequence, message: failed.append((key, sequence, message))
        )

        worker.run()

        assert failed == [("7", 1, "Cấu hình không hợp lệ.")]

    def test_unexpected_error_emits_safe_message(self) -> None:
        class FakeService:
            def test_connection(
                self, _input_dto: MailServerConfigInputDTO
            ) -> MailConnectionTestResult:
                raise RuntimeError("secret-token-value")

        worker = MailConnectionTestWorker(FakeService(), "7", _input(), 1)
        failed: list[tuple[str, int, str]] = []
        worker.signals.failed.connect(
            lambda key, sequence, message: failed.append((key, sequence, message))
        )

        worker.run()

        assert len(failed) == 1
        assert failed[0][0] == "7"
        assert failed[0][1] == 1
        assert "secret-token-value" not in failed[0][2]
        assert failed[0][2] == "Không thể kiểm tra kết nối do lỗi không xác định."

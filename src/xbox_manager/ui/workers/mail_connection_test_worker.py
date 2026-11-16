"""Background worker for checking IMAP connectivity from configuration dialogs."""

import logging

from PySide6.QtCore import QObject, QRunnable, Signal

from xbox_manager.core.dto import (
    MailConnectionTestResult,
    MailServerConfigInputDTO,
)
from xbox_manager.core.exceptions import AppError
from xbox_manager.core.protocols import MailServerConfigUseCaseProtocol

logger = logging.getLogger("xbox_manager.mail_config")


class MailConnectionTestSignals(QObject):
    finished = Signal(str, int, object)
    failed = Signal(str, int, str)


class MailConnectionTestWorker(QRunnable):
    """Run a connection probe without touching UI widgets."""

    def __init__(
        self,
        service: MailServerConfigUseCaseProtocol,
        key: str,
        input_dto: MailServerConfigInputDTO,
        request_seq: int,
    ) -> None:
        super().__init__()
        self._service = service
        self._key = key
        self._input = input_dto
        self._seq = request_seq
        self.signals = MailConnectionTestSignals()
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            result: MailConnectionTestResult = self._service.test_connection(self._input)
            self.signals.finished.emit(self._key, self._seq, result)
        except AppError as error:
            self.signals.failed.emit(self._key, self._seq, error.message)
        except Exception:
            logger.exception("Unexpected mail connection test failure")
            self.signals.failed.emit(
                self._key,
                self._seq,
                "Không thể kiểm tra kết nối do lỗi không xác định.",
            )

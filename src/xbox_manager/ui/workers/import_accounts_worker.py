from typing import Protocol

from PySide6.QtCore import QObject, QRunnable, Signal

from xbox_manager.core.exceptions import AccountLimitExceededError


class ImportAccountsWorkerSignals(QObject):
    finished = Signal(int, int, list)
    failed = Signal(str)


class CredentialsImportService(Protocol):
    def import_credentials_bulk(
        self,
        lines: list[str],
        delimiter: str | None = None,
    ) -> tuple[int, int, list[str]]: ...


class ImportAccountsWorker(QRunnable):
    def __init__(
        self,
        service: CredentialsImportService,
        lines: list[str],
        delimiter: str | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._lines = list(lines)
        self._delimiter = delimiter
        self.signals = ImportAccountsWorkerSignals()

    def run(self) -> None:
        try:
            inserted, duplicates, errors = self._service.import_credentials_bulk(
                self._lines,
                delimiter=self._delimiter,
            )
            self.signals.finished.emit(inserted, duplicates, errors)
        except AccountLimitExceededError as error:
            self.signals.failed.emit(error.message)
        except Exception as error:  # pragma: no cover - defensive guard for GUI-level failure
            self.signals.failed.emit(str(error))

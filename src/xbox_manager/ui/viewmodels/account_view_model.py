"""Account list view model."""

from PySide6.QtCore import QObject, QThreadPool, Signal, Slot

from xbox_manager.core.dto import AccountFilterDTO, AccountListItemDTO, AccountPageDTO
from xbox_manager.core.value_objects import AccountSortField
from xbox_manager.services.account_service import AccountService
from xbox_manager.ui.models.account_table_model import AccountTableModel
from xbox_manager.ui.workers.import_accounts_worker import ImportAccountsWorker


class AccountViewModel(QObject):
    """Keep table state and service calls outside the Qt view."""

    total_changed = Signal(int)
    page_changed = Signal(int, int)
    error_occurred = Signal(str)
    selection_changed = Signal(object)
    import_requested = Signal(list, object)
    import_finished = Signal(int, int, list)
    import_failed = Signal(str)

    def __init__(self, service: AccountService | None = None) -> None:
        super().__init__()
        self.model = AccountTableModel()
        self.model.selection_changed.connect(self.selection_changed.emit)
        self._service = service
        self._search_query = ""
        self._country = ""
        self._page = 1
        self._page_size = 20
        self._total = 0
        self._sort_field = AccountSortField.ID
        self._sort_desc = False

    @property
    def page(self) -> int:
        return self._page

    @property
    def page_size(self) -> int:
        return self._page_size

    @property
    def total(self) -> int:
        return self._total

    @property
    def current_filter(self) -> AccountFilterDTO:
        return AccountFilterDTO(
            search_query=self._search_query or None,
            country=self._country or None,
        )

    @property
    def sort_field(self) -> AccountSortField:
        return self._sort_field

    @property
    def sort_desc(self) -> bool:
        return self._sort_desc

    @property
    def selected_account_ids(self) -> set[int]:
        return self.model.selected_account_ids

    def load_countries(self) -> list[tuple[str, int]]:
        return [] if self._service is None else self._service.list_distinct_countries()

    @Slot(str, str)
    def set_filters(self, search_query: str, country: str) -> None:
        self._search_query = search_query.strip()
        self._country = country.strip()
        self._page = 1
        self.refresh()

    @Slot()
    def refresh(self) -> None:
        if self._service is None:
            self.model.set_items([])
            self._total = 0
            self.total_changed.emit(0)
            self.page_changed.emit(1, 1)
            return
        filter_dto = AccountFilterDTO(
            search_query=self._search_query or None,
            country=self._country or None,
        )
        page = self._service.search_accounts_page(
            filter_dto,
            offset=(self._page - 1) * self._page_size,
            limit=self._page_size,
            sort_field=self._sort_field,
            sort_desc=self._sort_desc,
        )
        self._apply_page(page)

    @Slot()
    def refresh_current_page(self) -> None:
        self.refresh()

    @Slot()
    def next_page(self) -> None:
        if self._page < self.page_count:
            self._page += 1
            self.refresh()

    @Slot()
    def previous_page(self) -> None:
        if self._page > 1:
            self._page -= 1
            self.refresh()

    def sort(self, field: AccountSortField, descending: bool) -> None:
        self._sort_field = field
        self._sort_desc = descending
        self._page = 1
        self.refresh()

    def set_page_size(self, page_size: int) -> None:
        self._page_size = max(1, min(page_size, 1000))
        self._page = 1
        self.refresh()

    def set_selected(self, account_ids: set[int]) -> None:
        self.selection_changed.emit(set(account_ids))

    @Slot(list, object)
    def import_accounts(self, lines: list[str], delimiter: str | None) -> None:
        if self._service is None:
            self.import_failed.emit("Không có dịch vụ tài khoản để nhập dữ liệu.")
            return
        worker = ImportAccountsWorker(self._service, lines, delimiter)
        worker.signals.finished.connect(self._handle_worker_finished)
        worker.signals.failed.connect(self._handle_worker_failed)
        QThreadPool.globalInstance().start(worker)

    @Slot(int, int, list)
    def _handle_worker_finished(self, inserted: int, duplicates: int, errors: list[str]) -> None:
        self.import_finished.emit(inserted, duplicates, errors)

    @Slot(str)
    def _handle_worker_failed(self, message: str) -> None:
        self.import_failed.emit(message)

    @property
    def page_count(self) -> int:
        return max(1, (self._total + self._page_size - 1) // self._page_size)

    def _apply_page(self, page: AccountPageDTO[AccountListItemDTO]) -> None:
        self._total = page.total
        clamped_page = min(max(1, self._page), self.page_count)
        if clamped_page != self._page:
            self._page = clamped_page
            self.refresh()
            return
        self.model.set_items(page.items)
        self.total_changed.emit(page.total)
        self.page_changed.emit(self._page, self.page_count)

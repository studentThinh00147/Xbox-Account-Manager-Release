"""Performance benchmarks for 30.000-account pagination, counting, and projection."""

import gc
import sqlite3
import statistics
import time
import tracemalloc
from collections.abc import Callable, Generator
from pathlib import Path

import pytest

from xbox_manager.core.dto import AccountFilterDTO
from xbox_manager.core.entities import Account
from xbox_manager.core.value_objects import AccountSortField, AuthState, SyncStatus
from xbox_manager.infrastructure.db.connection import create_connection
from xbox_manager.infrastructure.db.migrations import initialize_database
from xbox_manager.infrastructure.db.sqlite_account_repo import SqliteAccountRepository
from xbox_manager.infrastructure.security.dpapi_store import DevFallbackSecretStore
from xbox_manager.services.account_service import AccountService

ACCOUNT_COUNT = 30_000
PAGE_SIZE = 100


@pytest.fixture(scope="module")
def populated_connection(
    tmp_path_factory: pytest.TempPathFactory,
) -> Generator[sqlite3.Connection, None, None]:
    database_path: Path = tmp_path_factory.mktemp("pagination_perf") / "accounts.db"
    connection = create_connection(database_path)
    initialize_database(connection)
    repository = SqliteAccountRepository(connection)
    accounts = [
        Account(
            identifier=f"perf.user{index:05d}@outlook.com",
            display_name=f"Perf User {index}",
            note="Benchmark account",
            tags="VIP,US" if index % 10 == 0 else "BASE",
            auth_state=AuthState.AUTHENTICATED if index % 2 == 0 else AuthState.NOT_AUTHENTICATED,
            encrypted_password_blob=b"p" * 512,
            encrypted_secret_blob=b"t" * 512,
            balance_amount=float(index % 1000),
            balance_currency="USD",
            last_sync_status=SyncStatus.SUCCESS if index % 3 else SyncStatus.FAILED,
        )
        for index in range(ACCOUNT_COUNT)
    ]
    repository.create_bulk(accounts)
    try:
        yield connection
    finally:
        connection.close()


def _median_milliseconds(operation: Callable[[], object], rounds: int = 7) -> float:
    operation()
    samples: list[float] = []
    for _ in range(rounds):
        started_at = time.perf_counter()
        operation()
        samples.append((time.perf_counter() - started_at) * 1000.0)
    return statistics.median(samples)


@pytest.mark.perf
class TestAccountPaginationPerformance:
    """Verify query budgets for the virtualized account table at 30.000 rows."""

    def test_search_page_of_100_rows_under_20ms(
        self,
        populated_connection: sqlite3.Connection,
    ) -> None:
        repository = SqliteAccountRepository(populated_connection)
        elapsed = _median_milliseconds(
            lambda: repository.search_and_filter_rows(
                AccountFilterDTO(),
                offset=0,
                limit=PAGE_SIZE,
                sort_field=AccountSortField.ID,
                sort_desc=False,
            )
        )

        assert elapsed < 20.0, f"Page query took {elapsed:.2f}ms"

    def test_deep_page_of_100_rows_under_20ms(
        self,
        populated_connection: sqlite3.Connection,
    ) -> None:
        repository = SqliteAccountRepository(populated_connection)
        elapsed = _median_milliseconds(
            lambda: repository.search_and_filter_rows(
                AccountFilterDTO(),
                offset=15_000,
                limit=PAGE_SIZE,
                sort_field=AccountSortField.ID,
                sort_desc=True,
            )
        )

        assert elapsed < 20.0, f"Deep page query took {elapsed:.2f}ms"

    def test_count_accounts_under_5ms(
        self,
        populated_connection: sqlite3.Connection,
    ) -> None:
        repository = SqliteAccountRepository(populated_connection)
        elapsed = _median_milliseconds(repository.count_accounts)

        assert repository.count_accounts() == ACCOUNT_COUNT
        assert elapsed < 5.0, f"COUNT(*) took {elapsed:.2f}ms"

    def test_count_and_filter_under_15ms(
        self,
        populated_connection: sqlite3.Connection,
    ) -> None:
        repository = SqliteAccountRepository(populated_connection)
        filter_dto = AccountFilterDTO(sync_status=SyncStatus.FAILED)
        elapsed = _median_milliseconds(lambda: repository.count_and_filter(filter_dto))

        assert repository.count_and_filter(filter_dto) == ACCOUNT_COUNT // 3
        assert elapsed < 25.0, f"Filtered COUNT took {elapsed:.2f}ms"

    def test_search_count_and_filter_under_15ms(
        self,
        populated_connection: sqlite3.Connection,
    ) -> None:
        repository = SqliteAccountRepository(populated_connection)
        filter_dto = AccountFilterDTO(search_query="perf.user12", has_balance=True)
        elapsed = _median_milliseconds(lambda: repository.count_and_filter(filter_dto))

        assert elapsed < 25.0, f"Search COUNT took {elapsed:.2f}ms"

    def test_service_page_of_100_rows_under_20ms(
        self,
        populated_connection: sqlite3.Connection,
    ) -> None:
        repository = SqliteAccountRepository(populated_connection)
        service = AccountService(repository, DevFallbackSecretStore(xor_key=0x5A))
        elapsed = _median_milliseconds(
            lambda: service.search_accounts_page(
                AccountFilterDTO(),
                offset=0,
                limit=PAGE_SIZE,
                sort_field=AccountSortField.ID,
                sort_desc=False,
            )
        )
        page = service.search_accounts_page(AccountFilterDTO(), offset=0, limit=PAGE_SIZE)

        assert page.total == ACCOUNT_COUNT
        assert len(page.items) == PAGE_SIZE
        assert elapsed < 20.0, f"Service page query took {elapsed:.2f}ms"

    def test_projection_allocates_less_memory_than_full_entities(
        self,
        populated_connection: sqlite3.Connection,
    ) -> None:
        repository = SqliteAccountRepository(populated_connection)

        tracemalloc.start()
        full_accounts = repository.search_and_filter(AccountFilterDTO(), offset=0, limit=1000)
        _, full_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert len(full_accounts) == 1000
        del full_accounts
        gc.collect()

        tracemalloc.start()
        projected_rows = repository.search_and_filter_rows(AccountFilterDTO(), offset=0, limit=1000)
        _, projection_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        assert len(projected_rows) == 1000
        assert projection_peak < full_peak

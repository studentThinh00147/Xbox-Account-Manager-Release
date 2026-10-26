# Frontend Integration and Backend Services Refactoring Plan

**Target Application:** Xbox Account Manager  
**Architecture Style:** Pragmatic Clean Architecture + PySide6 MVVM  
**Document Status:** Approved Architecture & Implementation Specification  
**Author:** DeepMind Agentic Coding Engineering Team  
**Date:** 2026-10-26  

---

## 1. Executive Summary & Purpose

The Xbox Account Manager application is transitioning from infrastructure and Microsoft reverse-API hardening to Presentation Layer (PySide6 MVVM) integration. The frontend user interface requires responsive, high-performance interactions over a database managing up to 50,000 accounts.

To ensure seamless frontend integration, this document establishes:
1. A rigorous audit of `src/xbox_manager/services/` (`AccountService`, `BalanceCheckService`) and the repository layer (`SqliteAccountRepository`, `AccountRepositoryProtocol`).
2. An assessment of all frontend requirements (table projection, pagination, country filtering, display name filtering, balance sorting, CRUD actions by ID and identifier, and individual balance checks).
3. Identification and resolution of API gaps, type definitions, and redundant methods.
4. The specification and delivery of a high-speed batch import script (`tools/import_accounts_csv.py`) supporting both `email,password` (CSV) and `email:password` (combo-list) formats.
5. Invariants compliance: Zero code comments (`#`) in Python source files, strict type hinting (`mypy --strict`), and 100% test pass rate with coverage ≥ 80%.

---

## 2. Frontend Requirements Matrix

The desktop frontend UI specifies seven core capabilities:

| ID | Requirement | UI Widget / Target Component | Backend Capability / Contract |
|---|---|---|---|
| **REQ-A** | Table List: `display_name`, `country`, `balance`, `status` | `QTableView` with virtualized `QAbstractTableModel` | `AccountListItemDTO` containing `display_name`, `country`, `balance_amount`, `balance_currency`, and derived `view_state: ViewState`. |
| **REQ-B** | Pagination | Page navigation bar (`QSpinBox`, `QPushButton`, `QLabel`) | `AccountService.search_accounts_page(filter_dto, offset, limit, sort_field, sort_desc) -> AccountPageDTO[AccountListItemDTO]`. |
| **REQ-C** | Filter by country | Dropdown `QComboBox` with distinct country codes and counts | `AccountService.list_distinct_countries() -> list[tuple[str, int]]` + `AccountFilterDTO(country=...)`. |
| **REQ-D** | Filter by display_name | Search text input (`QLineEdit`) | `AccountFilterDTO(display_name=...)` with SQL `LIKE` filtering in `sqlite_account_repo.py`. |
| **REQ-E** | Sort by balance | Table column header click (`QHeaderView.sortIndicatorChanged`) | `AccountSortField.BALANCE_AMOUNT = "balance_amount"` with `NULLS LAST` SQL semantics. |
| **REQ-F** | CRUD Actions (Create, Bulk Create, Edit, Delete by identifier/email, Password Management) | Add Dialog, Bulk Import Dialog, Edit Dialog, Context Menu Delete | `create_account`, `create_bulk`, `update_account_info`, `update_by_identifier`, `delete_account`, `delete_by_identifier`, `delete_accounts_bulk_by_identifiers`, and password methods. |
| **REQ-G** | Individual Balance Check | Row action button / Context Menu ("Check Balance") | `BalanceCheckService.check_account(account_id)` & `check_account_by_identifier(identifier)` via background worker. |

---

## 3. Comprehensive Audit of Services and Repository Layer

### 3.1. `AccountService` Audit

**Location:** `src/xbox_manager/services/account_service.py`

#### Current Responsibilities
- Coordinating validation for account identifiers, display names, notes, and tags.
- Enforcing account limits (`MAX_ACCOUNT_LIMIT = 50_000`).
- Managing encryption and decryption of account passwords using `SecretStoreProtocol` (Windows DPAPI with DevFallback).
- Safe logging using `mask_email` to prevent credential exposure.
- Providing paginated reads (`search_accounts_page`) and bulk imports (`import_accounts_bulk`, `import_credentials_bulk`).

#### Audit Findings & Gaps
1. **Identifier-based Actions:**
   - *Current state:* `update_account_info`, `delete_account`, `update_account_password`, `clear_account_password`, and `get_account_password` require integer `account_id`.
   - *Gap:* The frontend occasionally operates with `identifier` (e.g., email from paste, CLI, or search results) before an ID is resolved.
   - *Resolution:* Expose identifier-based convenience methods:
     - `update_by_identifier(identifier: str, dto: AccountUpdateDTO) -> Account`
     - `delete_by_identifier(identifier: str) -> bool`
     - `delete_accounts_bulk_by_identifiers(identifiers: list[str]) -> int`
     - `update_password_by_identifier(identifier: str, new_password: str) -> Account`
     - `clear_password_by_identifier(identifier: str) -> Account`
     - `get_password_by_identifier(identifier: str) -> str | None`
2. **Bulk Creation Method Uniformity:**
   - *Current state:* Bulk creation is named `import_accounts_bulk(batch_dtos: list[AccountBatchItemDTO])`.
   - *Gap:* Frontend callers expecting standard CRUD verb `create_bulk` or accepting `AccountCreateDTO` instances had to convert types manually.
   - *Resolution:* Add `create_bulk(dtos: list[AccountBatchItemDTO | AccountCreateDTO]) -> tuple[int, int, list[str]]` that accepts either DTO type and coordinates validation and batch persistence.
3. **Country Summary Naming:**
   - *Current state:* Method is named `get_country_summary()`.
   - *Gap:* Frontend dropdown controllers look for `list_distinct_countries()`.
   - *Resolution:* Provide `list_distinct_countries()` as an explicit alias to `get_country_summary()`.

#### Redundant / Suboptimal Methods to Streamline
- `search_accounts(filter_dto)`: Returns unpaginated `list[Account]` full domain entities including heavy credential blobs. Loading 10,000+ accounts via this method causes memory spikes.
  *Recommendation:* Document and establish that `search_accounts_page` is the sole authorized retrieval method for UI table models. `search_accounts` is retained solely for export scripts or maintenance jobs.
- `list_accounts()`: Loads all entities in memory without pagination. Retained for backwards compatibility with existing integration tests, but marked as non-UI.

---

### 3.2. `BalanceCheckService` Audit

**Location:** `src/xbox_manager/services/balance_check_service.py`

#### Current Responsibilities
- Orchestrating individual (`check_account`) and batch (`check_accounts`) balance updates.
- Enforcing bounded concurrency using `asyncio.Semaphore` (`fast_semaphore` for HTTP API requests, `slow_semaphore` for Playwright/Patchright browser harvester).
- Handling authentication failures gracefully by setting `AuthState.NEEDS_REAUTH` and `SyncStatus.FAILED`.
- Enforcing profile enrichment (`country`, `display_name`) extracted offline from Microsoft AMCSecAuthJWT session tokens.

#### Audit Findings & Gaps
1. **Identifier-based Balance Check:**
   - *Current state:* Only `check_account(account_id: int)` exists.
   - *Gap:* When a user initiates a balance check from a search result by email or command line, an extra lookup step is needed.
   - *Resolution:* Add `async def check_account_by_identifier(self, identifier: str) -> Account`.
2. **Clean Separation of Concerns:**
   - `BalanceCheckService` remains decoupled from PySide6 Qt event loops. The UI layer will wrap calls to `BalanceCheckService.check_account` inside a Qt `QRunnable` or `QThread` with signals (`started`, `finished`, `failed`).

---

### 3.3. Repository Layer (`SqliteAccountRepository`) Audit

**Location:** `src/xbox_manager/infrastructure/db/sqlite_account_repo.py`

#### Current Responsibilities
- SQLite WAL mode queries, foreign key enforcement, and immediate transactions.
- Virtualized row projections returning `AccountListItemDTO`.
- Fast distinct country aggregation: `SELECT country, COUNT(*) FROM accounts WHERE country IS NOT NULL GROUP BY country ORDER BY count DESC, country ASC;`.
- Targeted column updates (`update_profile`, `update_password_blob`, `update_auth_credentials`, `update_balance_and_status`) to prevent concurrent write clobbering.

#### Audit Findings & Gaps
1. **Display Name Filtering:**
   - *Current state:* `AccountFilterDTO` only supported `search_query`, which combined `identifier LIKE ? OR display_name LIKE ? OR note LIKE ?`.
   - *Gap:* The UI requires an explicit filter on `display_name` without accidentally matching note or email text.
   - *Resolution:* Add `display_name: str | None = None` to `AccountFilterDTO` and append `display_name LIKE ? ESCAPE '\\'` in `_filter_conditions`.
2. **Index Optimization:**
   - The schema already includes `idx_accounts_country` (`WHERE country IS NOT NULL`) and `idx_accounts_balance_amount`. These provide index scans for sorting and country grouping under 20ms for 50,000 rows.

---

### 3.4. Core DTOs & Value Objects Audit

**Location:** `src/xbox_manager/core/entities.py` & `src/xbox_manager/core/value_objects.py`

#### Audit Findings & Enhancements
1. **`AccountListItemDTO` presentation state:**
   - Adding a `@property def view_state(self) -> ViewState` to `AccountListItemDTO` enables direct binding in Qt `QAbstractTableModel.data()` for `Qt.ItemDataRole.DisplayRole` and icon/color rendering without requiring a custom adapter in every view.
2. **`AccountFilterDTO`:**
   - Adding `display_name: str | None = None` maintains complete immutability (`frozen=True`, `slots=True`) and backwards compatibility.

---

## 4. Technical Design & Refactoring Specification

### 4.1. `AccountListItemDTO` Presentation State Extension

```python
@dataclass(slots=True, frozen=True)
class AccountListItemDTO:
    id: int
    identifier: str
    display_name: str | None
    tags: str | None
    auth_state: AuthState
    balance_amount: float | None
    balance_currency: str | None
    balance_updated_at: datetime | None
    last_sync_status: SyncStatus
    created_at: datetime
    updated_at: datetime
    has_password: bool
    has_token: bool
    country: str | None = None

    @property
    def view_state(self) -> ViewState:
        return evaluate_view_state(
            self.last_sync_status,
            self.auth_state,
            self.balance_amount,
            self.balance_updated_at,
        )
```

### 4.2. `AccountFilterDTO` Display Name Extension

```python
@dataclass(slots=True, frozen=True)
class AccountFilterDTO:
    search_query: str | None = None
    sync_status: SyncStatus | None = None
    auth_state: AuthState | None = None
    tag: str | None = None
    has_balance: bool | None = None
    balance_updated_before: datetime | None = None
    balance_updated_after: datetime | None = None
    country: str | None = None
    display_name: str | None = None
```

### 4.3. `AccountService` Method Extensions

```python
def create_bulk(
    self,
    dtos: list[AccountBatchItemDTO | AccountCreateDTO],
) -> tuple[int, int, list[str]]:
    batch_dtos = [
        AccountBatchItemDTO(
            identifier=item.identifier,
            password=item.password,
            display_name=item.display_name,
            note=item.note,
            tags=item.tags,
        )
        if isinstance(item, AccountCreateDTO)
        else item
        for item in dtos
    ]
    return self.import_accounts_bulk(batch_dtos)


def update_by_identifier(self, identifier: str, dto: AccountUpdateDTO) -> Account:
    account = self.get_by_identifier(identifier)
    if account is None or account.id is None:
        raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
    return self.update_account_info(account.id, dto)


def delete_by_identifier(self, identifier: str) -> bool:
    account = self.get_by_identifier(identifier)
    if account is None or account.id is None:
        raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
    return self.delete_account(account.id)


def delete_accounts_bulk_by_identifiers(self, identifiers: list[str]) -> int:
    valid_ids: list[int] = []
    for identifier in identifiers:
        account = self.get_by_identifier(identifier)
        if account is not None and account.id is not None:
            valid_ids.append(account.id)
    return self.delete_accounts_bulk(valid_ids)


def update_password_by_identifier(self, identifier: str, new_password: str) -> Account:
    account = self.get_by_identifier(identifier)
    if account is None or account.id is None:
        raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
    return self.update_account_password(account.id, new_password)


def clear_password_by_identifier(self, identifier: str) -> Account:
    account = self.get_by_identifier(identifier)
    if account is None or account.id is None:
        raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
    return self.clear_account_password(account.id)


def get_password_by_identifier(self, identifier: str) -> str | None:
    account = self.get_by_identifier(identifier)
    if account is None or account.id is None:
        raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
    return self.get_account_password(account.id)


def list_distinct_countries(self) -> list[tuple[str, int]]:
    return self.get_country_summary()
```

### 4.4. `BalanceCheckService` Method Extension

```python
async def check_account_by_identifier(self, identifier: str) -> Account:
    account = self._repo.get_by_identifier(identifier)
    if account is None or account.id is None:
        raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
    return await self.check_account(account.id)
```

---

## 5. Specification for Fast CSV Import Script (`tools/import_accounts_csv.py`)

### 5.1. Purpose & Capabilities
The utility `tools/import_accounts_csv.py` allows rapid ingestion of large credential lists into the SQLite database for testing and verification.

Key features:
1. **Multi-format line parsing:**
   - Comma-separated: `email,password` (supports standard quotes and headers).
   - Colon-separated: `email:password` (standard credential dump format).
   - Skips header rows (`email,password`, `identifier:password`, etc.).
   - Trims whitespace and ignores blank lines.
2. **Batching & Performance:**
   - Processes accounts in configurable chunk sizes (default 2,000 accounts per batch).
   - Uses `create_bulk_ignore_duplicates` in SQLite WAL mode.
   - Encrypts passwords using `get_default_secret_store()` (`WindowsDpapiSecretStore` on Windows, `DevFallbackSecretStore` on Linux/development).
   - Benchmark expectation: ≥ 2,000 accounts/sec in WAL mode.
3. **CLI Ergonomics:**
   - `python tools/import_accounts_csv.py <path_to_csv>`
   - Optional flags: `--batch-size`, `--db-path`, `--dev-store`.
   - Comprehensive console reporting: total lines, successfully imported, duplicates skipped, invalid lines, elapsed time, and throughput.
4. **Code Quality:** Zero code comments (`#`), full docstrings, 100% strict typing.

---

## 6. Frontend PySide6 MVVM Integration Architecture

```
+---------------------------------------------------------------+
|                        Presentation Layer                     |
|  +---------------------------------------------------------+  |
|  |                 AccountTableView (PySide6)              |  |
|  |   - QTableView with QHeaderView sorting                 |  |
|  |   - Country Filter QComboBox (list_distinct_countries)  |  |
|  |   - Display Name Search QLineEdit                       |  |
|  |   - Pagination Controls (prev, next, page size)         |  |
|  +----------------------------+----------------------------+  |
|                               | binds to                      |
|  +----------------------------v----------------------------+  |
|  |                 AccountTableViewModel                   |  |
|  |   - Inherits QAbstractTableModel                        |  |
|  |   - Holds current page AccountPageDTO[AccountListItemDTO]| |
|  |   - Translates sort/filter signals into AccountFilterDTO|  |
|  +----------------------------+----------------------------+  |
+-------------------------------|-------------------------------+
                                | calls
+-------------------------------v-------------------------------+
|                         Service Layer                         |
|  +---------------------------------------------------------+  |
|  |                     AccountService                      |  |
|  |   - search_accounts_page(...)                           |  |
|  |   - list_distinct_countries()                           |  |
|  |   - create_account / create_bulk                        |  |
|  |   - update_account_info / update_by_identifier          |  |
|  |   - delete_account / delete_by_identifier               |  |
|  +---------------------------------------------------------+  |
|  |                  BalanceCheckService                    |  |
|  |   - check_account(account_id)                           |  |
|  |   - check_account_by_identifier(identifier)            |  |
|  +----------------------------+----------------------------+  |
+-------------------------------|-------------------------------+
                                | calls
+-------------------------------v-------------------------------+
|                      Infrastructure Layer                     |
|  +---------------------------------------------------------+  |
|  |                SqliteAccountRepository                  |  |
|  |   - SQLite WAL queries with indexes                     |  |
|  |   - DPAPI / DevFallback Secret Store                    |  |
|  +---------------------------------------------------------+  |
+---------------------------------------------------------------+
```

---

## 7. Implementation & Verification Plan

| Phase | Action Item | Target Files | Verification Method |
|---|---|---|---|
| **Phase 1** | Enhance core DTOs | `src/xbox_manager/core/entities.py` | `pytest tests/unit/test_entities.py` |
| **Phase 2** | Enhance repository filtering | `src/xbox_manager/infrastructure/db/sqlite_account_repo.py` | `pytest tests/integration/test_sqlite_account_repo.py` |
| **Phase 3** | Enhance `AccountService` and `BalanceCheckService` | `src/xbox_manager/services/account_service.py`, `src/xbox_manager/services/balance_check_service.py` | `pytest tests/unit/test_account_service.py`, `pytest tests/unit/test_balance_check_service.py` |
| **Phase 4** | Build fast CSV import tool | `tools/import_accounts_csv.py`, `tests/unit/test_import_accounts_csv.py` | `pytest tests/unit/test_import_accounts_csv.py` |
| **Phase 5** | Quality Gates & Verification | Entire repository | `ruff check`, `ruff format --check`, `mypy src/`, `pytest -v --cov=xbox_manager --cov-fail-under=80` |
| **Phase 6** | Zero Comments Verification | All `.py` files | `git grep "#" -- "*.py"` (ensuring no Python comments) |

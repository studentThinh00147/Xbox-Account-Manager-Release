# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Development Commands

All development tasks use `uv` for environment and dependency management (Python 3.12+).

### Environment & Dependencies

```bash
uv sync                                      # Install project and dev dependencies
```

### Formatting & Linting

```bash
uv run ruff check                            # Check linting rules
uv run ruff check --fix                      # Automatically apply lint fixes
uv run ruff format --check                   # Check formatting without modifying files
uv run ruff format                           # Format codebase
```

### Static Type Checking

```bash
uv run mypy src/                             # Run mypy in strict mode (configured in pyproject.toml)
```

### Running Tests

```bash
uv run pytest -v                             # Run entire test suite
QT_QPA_PLATFORM=offscreen uv run pytest -v  # Run test suite headless (required in CI / Linux without display)
uv run pytest --cov=xbox_manager             # Run tests with code coverage (80% minimum threshold)
```

#### Running Single Tests

```bash
uv run pytest tests/unit/test_entities.py                                # Run a specific test file
uv run pytest tests/unit/test_entities.py -k test_identifier_normalization  # Run an individual test function
uv run pytest -m unit                                                    # Run unit tests only
uv run pytest -m integration                                             # Run integration tests only
uv run pytest -m perf                                                    # Run performance benchmark tests
```

### Running the Application

```bash
uv run python -m xbox_manager                # Launch the desktop UI application
```

### Packaging & Standalone Builds

```bash
uv run python scripts/build_standalone.py    # Build standalone executable with bundled browser drivers
uv run pyinstaller packaging/xbox_account_manager.spec  # Run PyInstaller with project spec
```

---

## High-Level Architecture & Structure

The codebase is built on **Pragmatic Clean Architecture** following an `src-layout` (`src/xbox_manager/`), separating concerns across four primary tiers:

```
Presentation Layer (PySide6 MVVM)
         │
         ▼
Application / Service Layer (Use Cases)
   │                           │
   ▼                           ▼
Core Domain Layer       Infrastructure Layer (Adapters & I/O)
(Pure Python)           (SQLite, DPAPI, Microsoft HTTP/Browser)
```

### 1. Core Domain Layer (`src/xbox_manager/core/`)

- **Zero External Framework Dependencies**: Pure Python using `dataclasses(slots=True)`, `enum`, and `typing`. Never import PySide6, SQLite, or network libraries in `core/`.
- **Entities & DTOs** (`entities.py`, `dto.py`): Immutable data structures representing `Account`, `SyncBatch`, `SyncAccountError`, and transfer objects.
- **Protocols** (`protocols.py`): Inversion of control interfaces (`AccountRepositoryProtocol`, `SecretStoreProtocol`, `BalanceSourceProtocol`, `SessionHarvesterProtocol`).
- **Domain Exceptions** (`exceptions.py`): Standard hierarchy rooted at `AppError` (`ValidationError`, `PersistenceError`, `SecurityError`, `BalanceApiError`, `OperationCancelledError`). Always preserve original exceptions with `raise ... from exc`.
- **Sanitizer** (`sanitizer.py`): Masking functions for emails, tokens, and credentials. Never leak raw identifiers or secrets in error messages or logs.

### 2. Infrastructure Layer (`src/xbox_manager/infrastructure/`)

- **Database & Persistence (`db/`)**:
  - Embedded SQLite 3 with Write-Ahead Logging (`PRAGMA journal_mode = WAL`), `synchronous = NORMAL`, `foreign_keys = ON`, `busy_timeout = 5000`, and `cache_size = -64000` (64 MB cache).
  - Explicit transaction management via `transaction(conn)` (`BEGIN IMMEDIATE TRANSACTION;`).
  - Schema migrations tracked using `PRAGMA user_version`. Schema definition in `schema.sql`.
  - Batch operations utilize `cursor.executemany` for high throughput (handling up to 50,000 accounts).
- **Security & Secret Storage (`security/`)**:
  - `WindowsDpapiSecretStore`: Protects credentials using Windows DPAPI (`CurrentUser` scope) with `CRYPTPROTECT_UI_FORBIDDEN`.
  - `DevFallbackSecretStore`: In-memory XOR cipher used automatically on Linux/macOS for development and tests (`get_default_secret_store()`).
  - Two distinct credential blobs per account in `accounts`:
    - `encrypted_secret_blob`: Ephemeral session/auth tokens (cleared on logout/reauth).
    - `encrypted_password_blob`: Durable encrypted password for automated headless re-authentication.
- **Microsoft & Xbox Adapter (`microsoft/`)**:
  - Direct HTTPS interactions using `curl_cffi` (`CurlCffiTransport`) and browser session harvesting via `patchright`.
  - Concurrency throttling (`asyncio.Semaphore`), randomized jitter (`JitterPolicy`, 800ms–1500ms), and rate limiting (`HostCooldownTracker` respecting HTTP 429 `Retry-After`).
  - JWT profile extraction (`profile_parser.py`) for display name and account country.

### 3. Service Layer (`src/xbox_manager/services/`)

- **`AccountService`**: CRUD orchestration, batch credential import (`email:password`), credential parsing (`CredentialLineParser`), and duplicate filtering.
- **`BalanceCheckService`**: Coordinates manual and batch balance verification with circuit breaker protection (`AccountCircuitBreaker`), rate limit detection, and batched database writes (`update_many`).

### 4. Presentation Layer (`src/xbox_manager/ui/`)

- **MVVM Pattern**: `views/account_window.py` binds to `viewmodels/account_view_model.py`.
- **Virtualization Architecture**: Uses `QTableView` with custom `QAbstractTableModel` (`AccountTableModel`). Never create individual widgets per cell to ensure 60 FPS scrolling and instant filtering for thousands of rows.
- **Threading Rules**: All blocking I/O (network calls, batch sync) runs in background workers (`BalanceCheckWorker`) or asyncio tasks. State is passed to the UI thread exclusively via Qt Signals and queued connections. Background workers must never directly touch UI widgets or models.

---

## Key Development Rules & Constraints

- **Time Handling**: Always use UTC (`datetime.now(UTC)` and ISO-8601 strings) for internal state and persistence. Conversion to local time occurs exclusively at the UI presentation boundary (`time_utils.py`).
- **Zero Plaintext Secrets**: Passwords and session tokens must never be written to plaintext database fields or logs.
- **Offscreen UI Testing**: When running PySide6 UI tests in Linux/headless environments, set `QT_QPA_PLATFORM=offscreen`.
- **Coverage Gate**: CI enforces an 80% minimum test coverage (`--cov-fail-under=80`).

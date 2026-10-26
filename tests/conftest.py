"""Global Pytest fixtures for Xbox Account Manager test suite."""

import sqlite3
from collections.abc import Callable, Generator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from xbox_manager.core.entities import Account, SyncAccountError, SyncBatch
from xbox_manager.core.value_objects import (
    AuthState,
    BalanceSource,
    BatchStatus,
    SyncStatus,
    TriggerType,
)
from xbox_manager.infrastructure.db.connection import (
    configure_connection,
    create_connection,
)
from xbox_manager.infrastructure.db.migrations import initialize_database
from xbox_manager.infrastructure.security.dpapi_store import DevFallbackSecretStore


@pytest.fixture
def in_memory_db() -> Generator[sqlite3.Connection, None, None]:
    """Provide an initialized in-memory SQLite database connection."""
    conn = sqlite3.connect(":memory:", timeout=5.0, isolation_level=None)
    configure_connection(conn)
    initialize_database(conn)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def temp_disk_db_path(tmp_path: Path) -> Path:
    """Provide a temporary disk path for a SQLite WAL database."""
    return tmp_path / "test_accounts.db"


@pytest.fixture
def temp_disk_db(temp_disk_db_path: Path) -> Generator[sqlite3.Connection, None, None]:
    """Provide an initialized disk-backed SQLite WAL database connection."""
    conn = create_connection(temp_disk_db_path)
    initialize_database(conn)
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture
def mock_secret_store() -> DevFallbackSecretStore:
    """Provide a reliable in-memory secret store for unit and integration testing."""
    return DevFallbackSecretStore(xor_key=0x5A)


_SENTINEL = object()


@pytest.fixture
def sample_account_factory() -> Callable[..., Account]:
    """Factory fixture generating valid Account instances with custom overrides."""

    def _create(
        identifier: str = "gamer1@outlook.com",
        display_name: str | None = "MasterChief",
        note: str | None = "Primary Account",
        tags: str | None = "VIP,US",
        auth_state: AuthState = AuthState.AUTHENTICATED,
        encrypted_secret_blob: bytes | None = b"encrypted_token_sample",
        encrypted_password_blob: bytes | None = b"encrypted_password_sample",
        country: str | None = None,
        balance_amount: float | None = 25.50,
        balance_currency: str | None = "USD",
        balance_updated_at: datetime | object | None = _SENTINEL,
        balance_source: BalanceSource | None = BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
        last_sync_status: SyncStatus = SyncStatus.SUCCESS,
    ) -> Account:
        if balance_updated_at is _SENTINEL:
            actual_updated_at: datetime | None = (
                datetime.now(UTC) if balance_amount is not None else None
            )
        else:
            assert isinstance(balance_updated_at, datetime) or balance_updated_at is None
            actual_updated_at = balance_updated_at

        return Account(
            identifier=identifier,
            display_name=display_name,
            note=note,
            tags=tags,
            auth_state=auth_state,
            encrypted_secret_blob=encrypted_secret_blob,
            encrypted_password_blob=encrypted_password_blob,
            country=country,
            balance_amount=balance_amount,
            balance_currency=balance_currency,
            balance_updated_at=actual_updated_at,
            balance_source=balance_source,
            last_sync_status=last_sync_status,
        )

    return _create


@pytest.fixture
def sample_batch_factory() -> Callable[..., SyncBatch]:
    """Factory fixture generating valid SyncBatch instances."""

    def _create(
        trigger_type: TriggerType = TriggerType.MANUAL_ALL,
        total_accounts: int = 10,
        success_count: int = 8,
        failed_count: int = 2,
        cancelled_count: int = 0,
        duration_ms: int = 1250,
        status: BatchStatus = BatchStatus.COMPLETED,
    ) -> SyncBatch:
        return SyncBatch(
            trigger_type=trigger_type,
            total_accounts=total_accounts,
            success_count=success_count,
            failed_count=failed_count,
            cancelled_count=cancelled_count,
            duration_ms=duration_ms,
            status=status,
        )

    return _create


@pytest.fixture
def sample_error_factory() -> Callable[..., SyncAccountError]:
    """Factory fixture generating valid SyncAccountError instances."""

    def _create(
        batch_id: int,
        account_id: int,
        error_code: str = "AUTH_EXPIRED",
        error_message: str = "Session token has expired.",
        raw_response_snippet: str | None = '{"error": "invalid_grant"}',
    ) -> SyncAccountError:
        return SyncAccountError(
            batch_id=batch_id,
            account_id=account_id,
            error_code=error_code,
            error_message=error_message,
            raw_response_snippet=raw_response_snippet,
        )

    return _create

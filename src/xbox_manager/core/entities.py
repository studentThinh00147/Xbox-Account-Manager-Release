"""Core Domain Entities and Data Transfer Objects.

Pure Python with zero external framework dependencies.
All entities use slots=True for memory efficiency.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from xbox_manager.core.value_objects import (
    AuthState,
    BalanceSource,
    BatchStatus,
    SyncStatus,
    TriggerType,
    ViewState,
    evaluate_view_state,
)

UNSET: Any = object()


@dataclass(slots=True, frozen=True)
class AccountPageDTO[T]:
    items: list[T]
    total: int
    offset: int
    limit: int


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


@dataclass(slots=True)
class Account:
    """Account domain entity representing a managed Xbox/Microsoft account."""

    identifier: str
    id: int | None = None
    display_name: str | None = None
    country: str | None = None
    note: str | None = None
    tags: str | None = None
    auth_state: AuthState = AuthState.NOT_AUTHENTICATED
    encrypted_secret_blob: bytes | None = None
    encrypted_password_blob: bytes | None = None
    balance_amount: float | None = None
    balance_currency: str | None = None
    balance_updated_at: datetime | None = None
    balance_source: BalanceSource | None = None
    last_sync_status: SyncStatus = SyncStatus.IDLE
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        """Enforce identifier normalization (lowercase stripped)."""
        object.__setattr__(self, "identifier", self.identifier.strip().lower())
        if self.balance_currency is not None:
            object.__setattr__(self, "balance_currency", self.balance_currency.strip().upper())
        if self.country is not None:
            country = self.country.strip().upper()
            object.__setattr__(
                self, "country", country if len(country) == 2 and country.isalpha() else None
            )


@dataclass(slots=True)
class SyncBatch:
    """Master record of a batch synchronization session."""

    id: int | None = None
    trigger_type: TriggerType = TriggerType.MANUAL_ALL
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None
    total_accounts: int = 0
    success_count: int = 0
    failed_count: int = 0
    cancelled_count: int = 0
    duration_ms: int | None = None
    status: BatchStatus = BatchStatus.RUNNING
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(slots=True)
class SyncAccountError:
    """Detail error record for an account in a specific sync batch."""

    batch_id: int
    account_id: int
    error_code: str
    error_message: str
    id: int | None = None
    raw_response_snippet: str | None = None
    occurred_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(slots=True, frozen=True)
class AccountBalanceUpdateDTO:
    """Lightweight DTO for batch updating account balances from background workers."""

    account_id: int
    balance_amount: float | None
    balance_currency: str | None
    balance_updated_at: datetime | None
    balance_source: BalanceSource | None
    last_sync_status: SyncStatus
    country: str | None = None
    display_name: str | None = None


@dataclass(slots=True, frozen=True)
class AccountCreateDTO:
    """Input fields for creating an account."""

    identifier: str
    password: str | None = None
    display_name: str | None = None
    note: str | None = None
    tags: str | None = None


@dataclass(slots=True, frozen=True)
class AccountUpdateDTO:
    """User-managed fields for updating an account."""

    display_name: str | Any | None = UNSET
    password: str | Any | None = UNSET
    note: str | Any | None = UNSET
    tags: str | Any | None = UNSET


@dataclass(slots=True, frozen=True)
class AccountBatchItemDTO:
    """Compact input fields for bulk account import."""

    identifier: str
    password: str | None = None
    display_name: str | None = None
    note: str | None = None
    tags: str | None = None


@dataclass(slots=True, frozen=True)
class AccountFilterDTO:
    """Optional criteria for searching and filtering accounts."""

    search_query: str | None = None
    sync_status: SyncStatus | None = None
    auth_state: AuthState | None = None
    tag: str | None = None
    has_balance: bool | None = None
    balance_updated_before: datetime | None = None
    balance_updated_after: datetime | None = None
    country: str | None = None
    display_name: str | None = None

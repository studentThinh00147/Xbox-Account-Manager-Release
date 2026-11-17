"""Core Domain Entities.

Pure Python with zero external framework dependencies.
All entities use slots=True for memory efficiency.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime

from xbox_manager.core.value_objects import (
    AuthState,
    BalanceSource,
    BatchStatus,
    ReconciliationResolutionReason,
    ReconciliationStatus,
    SyncStatus,
    TriggerType,
)

__all__ = [
    "Account",
    "SyncAccountError",
    "SyncBatch",
]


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
    initial_balance: float | None = None
    reconciliation_status: ReconciliationStatus = ReconciliationStatus.PENDING
    reconciliation_resolution_reason: ReconciliationResolutionReason | None = None
    reconciliation_resolved_by: str | None = None
    reconciliation_resolved_at: datetime | None = None
    reconciliation_note: str | None = None
    imported_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    received_at: datetime | None = None
    balance_currency: str | None = None
    balance_updated_at: datetime | None = None
    balance_source: BalanceSource | None = None
    last_sync_status: SyncStatus = SyncStatus.IDLE
    last_error_code: str | None = None
    last_error_message: str | None = None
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

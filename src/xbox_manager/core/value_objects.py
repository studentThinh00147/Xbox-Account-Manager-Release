"""Core Domain Value Objects (Enums & ViewState evaluation logic).

Pure Python with zero external framework dependencies.
"""

from datetime import UTC, datetime
from enum import StrEnum


class AuthState(StrEnum):
    """Authentication state of an account."""

    NOT_AUTHENTICATED = "NOT_AUTHENTICATED"
    AUTHENTICATED = "AUTHENTICATED"
    NEEDS_REAUTH = "NEEDS_REAUTH"


class AccountSortField(StrEnum):
    ID = "id"
    IDENTIFIER = "identifier"
    DISPLAY_NAME = "display_name"
    COUNTRY = "country"
    BALANCE_AMOUNT = "balance_amount"
    INITIAL_BALANCE = "initial_balance"
    BALANCE_UPDATED_AT = "balance_updated_at"
    LAST_SYNC_STATUS = "last_sync_status"
    RECONCILIATION_STATUS = "reconciliation_status"
    CREATED_AT = "created_at"
    UPDATED_AT = "updated_at"


class SyncStatus(StrEnum):
    """Synchronization status of an individual account."""

    IDLE = "IDLE"
    SYNCING = "SYNCING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class TriggerType(StrEnum):
    """Trigger mechanism for a batch synchronization run."""

    MANUAL_ALL = "MANUAL_ALL"
    MANUAL_SELECTED = "MANUAL_SELECTED"
    MANUAL_SINGLE = "MANUAL_SINGLE"
    RETRY_FAILED = "RETRY_FAILED"


class BatchStatus(StrEnum):
    """Overall status of a batch synchronization session."""

    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    SUCCESS = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    PARTIAL_SUCCESS = "PARTIAL_SUCCESS"


class BalanceSource(StrEnum):
    """Approved source used to extract account balance."""

    REVERSE_MS_LOGIN_INTERNAL_API = "REVERSE_MS_LOGIN_INTERNAL_API"


class ReconciliationStatus(StrEnum):
    """Reconciliation status between the initial and retrieved balances."""

    PENDING = "PENDING"
    VERIFIED_MATCH = "VERIFIED_MATCH"
    DISPUTED_DIFF = "DISPUTED_DIFF"
    INTERNAL_LEAK = "INTERNAL_LEAK"
    RESOLVED = "RESOLVED"


class ReconciliationResolutionReason(StrEnum):
    """Manual closure reason for a disputed or leaked account case."""

    SELLER_FRAUD = "SELLER_FRAUD"
    INTERNAL_LEAK = "INTERNAL_LEAK"
    OTHER = "OTHER"


class OrderState(StrEnum):
    """Order lifecycle state from Microsoft transactions."""

    PURCHASED = "PURCHASED"
    REFUNDED = "REFUNDED"
    CANCELLED = "CANCELLED"
    REDEEMED = "REDEEMED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"


class TransactionProductType(StrEnum):
    """Product classification for order line items."""

    ROBUX = "ROBUX"
    GIFTCARD_REDEEM = "GIFTCARD_REDEEM"
    GAME_PURCHASE = "GAME_PURCHASE"
    SUBSCRIPTION = "SUBSCRIPTION"
    CONSUMABLE_OTHER = "CONSUMABLE_OTHER"
    UNKNOWN = "UNKNOWN"


class ViewState(StrEnum):
    """Presentation view state mapped from account domain data (TechSpec §6)."""

    NO_DATA = "NoData"
    SYNCING = "Syncing"
    FRESH = "Fresh"
    STALE = "Stale"
    NEEDS_REAUTH = "NeedsReauth"
    ERROR = "Error"
    REQUIRES_2FA = "Requires2FA"
    OTP_TIMEOUT = "OtpTimeout"
    IP_RATE_LIMITED = "IpRateLimited"
    ACCOUNT_LOCKED = "AccountLocked"
    INVALID_CREDENTIALS = "InvalidCredentials"


def evaluate_view_state(
    last_sync_status: SyncStatus,
    auth_state: AuthState,
    balance_amount: float | None,
    balance_updated_at: datetime | None,
    freshness_hours: int = 24,
    current_time: datetime | None = None,
    last_error_code: str | None = None,
) -> ViewState:
    """Evaluate presentation view state based on business priority rules (TechSpec §6.1).

    Priority:
    1. Task currently running -> Syncing
    2. Needs re-authentication -> NeedsReauth
    3. Has snapshot but expired or latest sync failed/cancelled -> Stale
    4. No snapshot and latest sync failed/cancelled -> Error
    5. No snapshot and no error -> NoData
    6. Valid snapshot within freshness window and no newer failure -> Fresh
    """
    if last_sync_status == SyncStatus.SYNCING:
        return ViewState.SYNCING

    if last_sync_status == SyncStatus.FAILED:
        failure_states = {
            "IP_RATE_LIMITED": ViewState.IP_RATE_LIMITED,
            "ACCOUNT_LOCKED": ViewState.ACCOUNT_LOCKED,
            "REQUIRES_2FA": ViewState.REQUIRES_2FA,
            "OTP_TIMEOUT": ViewState.OTP_TIMEOUT,
            "INVALID_CREDENTIALS": ViewState.INVALID_CREDENTIALS,
        }
        if last_error_code in failure_states:
            return failure_states[last_error_code]
        if auth_state == AuthState.NEEDS_REAUTH:
            return ViewState.NEEDS_REAUTH
        return ViewState.ERROR

    if auth_state == AuthState.NEEDS_REAUTH:
        return ViewState.NEEDS_REAUTH

    now = current_time or datetime.now(UTC)

    if balance_amount is not None:
        if last_sync_status in (SyncStatus.FAILED, SyncStatus.CANCELLED):
            return ViewState.STALE

        if balance_updated_at is None:
            return ViewState.STALE

        age_seconds = (now - balance_updated_at).total_seconds()
        if age_seconds >= (freshness_hours * 3600):
            return ViewState.STALE

        return ViewState.FRESH

    if last_sync_status in (SyncStatus.FAILED, SyncStatus.CANCELLED):
        return ViewState.ERROR

    return ViewState.NO_DATA

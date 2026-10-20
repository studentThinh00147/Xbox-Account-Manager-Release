"""Unit tests for Core Domain Entities and DTOs."""

from datetime import UTC, datetime

import pytest

from xbox_manager.core.entities import (
    Account,
    AccountBalanceUpdateDTO,
    SyncAccountError,
    SyncBatch,
)
from xbox_manager.core.value_objects import (
    AuthState,
    BalanceSource,
    BatchStatus,
    SyncStatus,
    TriggerType,
)


@pytest.mark.unit
class TestAccountEntity:
    """Tests for Account entity behavior, normalization, and memory efficiency."""

    def test_identifier_normalization(self) -> None:
        account = Account(identifier="  User.Name@Example.COM  ")
        assert account.identifier == "user.name@example.com"

    def test_balance_currency_uppercase(self) -> None:
        account = Account(identifier="user@example.com", balance_currency="usd")
        assert account.balance_currency == "USD"

    def test_balance_amount_strictly_none_by_default(self) -> None:
        """Verify balance_amount is None and NEVER auto-converted to 0.00."""
        account = Account(identifier="user@example.com")
        assert account.balance_amount is None
        assert account.auth_state == AuthState.NOT_AUTHENTICATED
        assert account.last_sync_status == SyncStatus.IDLE

    def test_slots_efficiency(self) -> None:
        """Verify __slots__ prevents dynamic attributes and saves memory."""
        account = Account(identifier="user@example.com")
        with pytest.raises(AttributeError):
            account.undefined_custom_field = "unexpected"  # type: ignore[attr-defined]

    def test_default_timestamps_are_utc(self) -> None:
        before = datetime.now(UTC)
        account = Account(identifier="user@example.com")
        after = datetime.now(UTC)

        assert account.created_at.tzinfo == UTC
        assert account.updated_at.tzinfo == UTC
        assert before <= account.created_at <= after


@pytest.mark.unit
class TestSyncBatchEntity:
    """Tests for SyncBatch entity."""

    def test_sync_batch_defaults(self) -> None:
        batch = SyncBatch()
        assert batch.id is None
        assert batch.trigger_type == TriggerType.MANUAL_ALL
        assert batch.status == BatchStatus.RUNNING
        assert batch.total_accounts == 0
        assert batch.success_count == 0
        assert batch.failed_count == 0
        assert batch.cancelled_count == 0
        assert batch.finished_at is None
        assert batch.started_at.tzinfo == UTC


@pytest.mark.unit
class TestSyncAccountErrorEntity:
    """Tests for SyncAccountError entity."""

    def test_sync_error_creation(self) -> None:
        error = SyncAccountError(
            batch_id=1,
            account_id=42,
            error_code="RATE_LIMITED_429",
            error_message="Too many requests",
            raw_response_snippet='{"retry_after": 60}',
        )
        assert error.batch_id == 1
        assert error.account_id == 42
        assert error.error_code == "RATE_LIMITED_429"
        assert error.error_message == "Too many requests"
        assert error.occurred_at.tzinfo == UTC


@pytest.mark.unit
class TestAccountBalanceUpdateDTO:
    """Tests for AccountBalanceUpdateDTO immutability."""

    def test_dto_immutability(self) -> None:
        dto = AccountBalanceUpdateDTO(
            account_id=10,
            balance_amount=100.0,
            balance_currency="EUR",
            balance_updated_at=datetime.now(UTC),
            balance_source=BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
            last_sync_status=SyncStatus.SUCCESS,
        )
        assert dto.account_id == 10
        assert dto.balance_amount == 100.0
        with pytest.raises((AttributeError, TypeError)):
            dto.balance_amount = 200.0  # type: ignore[misc]

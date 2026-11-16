"""Unit tests for Core Domain Value Objects and ViewState mapping logic."""

from datetime import UTC, datetime, timedelta

import pytest

from xbox_manager.core.value_objects import (
    AuthState,
    BalanceSource,
    BatchStatus,
    SyncStatus,
    TriggerType,
    ViewState,
    evaluate_view_state,
)


@pytest.mark.unit
class TestEnums:
    """Verify enum string representations match database constraints."""

    def test_auth_state_values(self) -> None:
        assert AuthState.NOT_AUTHENTICATED == "NOT_AUTHENTICATED"
        assert AuthState.AUTHENTICATED == "AUTHENTICATED"
        assert AuthState.NEEDS_REAUTH == "NEEDS_REAUTH"

    def test_sync_status_values(self) -> None:
        assert SyncStatus.IDLE == "IDLE"
        assert SyncStatus.SYNCING == "SYNCING"
        assert SyncStatus.SUCCESS == "SUCCESS"
        assert SyncStatus.FAILED == "FAILED"
        assert SyncStatus.CANCELLED == "CANCELLED"

    def test_trigger_type_values(self) -> None:
        assert TriggerType.MANUAL_ALL == "MANUAL_ALL"
        assert TriggerType.MANUAL_SELECTED == "MANUAL_SELECTED"
        assert TriggerType.MANUAL_SINGLE == "MANUAL_SINGLE"
        assert TriggerType.RETRY_FAILED == "RETRY_FAILED"

    def test_batch_status_values(self) -> None:
        assert BatchStatus.RUNNING == "RUNNING"
        assert BatchStatus.COMPLETED == "COMPLETED"
        assert BatchStatus.FAILED == "FAILED"
        assert BatchStatus.CANCELLED == "CANCELLED"

    def test_balance_source_values(self) -> None:
        assert BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API == "REVERSE_MS_LOGIN_INTERNAL_API"

    def test_view_state_values(self) -> None:
        assert ViewState.NO_DATA.value == "NoData"
        assert ViewState.SYNCING.value == "Syncing"
        assert ViewState.FRESH.value == "Fresh"
        assert ViewState.STALE.value == "Stale"
        assert ViewState.NEEDS_REAUTH.value == "NeedsReauth"
        assert ViewState.ERROR.value == "Error"
        assert ViewState.REQUIRES_2FA.value == "Requires2FA"
        assert ViewState.IP_RATE_LIMITED.value == "IpRateLimited"
        assert ViewState.ACCOUNT_LOCKED.value == "AccountLocked"
        assert ViewState.INVALID_CREDENTIALS.value == "InvalidCredentials"


@pytest.mark.unit
class TestViewStateEvaluation:
    """Verify priority mapping rules defined in TechSpec §6.1."""

    def test_priority_1_syncing(self) -> None:
        """Rule 1: If background task is running, state is strictly Syncing."""
        state = evaluate_view_state(
            last_sync_status=SyncStatus.SYNCING,
            auth_state=AuthState.NEEDS_REAUTH,
            balance_amount=100.0,
            balance_updated_at=datetime.now(UTC),
        )
        assert state == ViewState.SYNCING

    def test_priority_2_needs_reauth(self) -> None:
        """Rule 2: If auth_state is NEEDS_REAUTH and not currently syncing."""
        state = evaluate_view_state(
            last_sync_status=SyncStatus.SUCCESS,
            auth_state=AuthState.NEEDS_REAUTH,
            balance_amount=50.0,
            balance_updated_at=datetime.now(UTC),
        )
        assert state == ViewState.NEEDS_REAUTH

    def test_priority_3_stale_due_to_expiry(self) -> None:
        """Rule 3a: Valid balance exists, but timestamp is older than freshness threshold."""
        now = datetime.now(UTC)
        old_update = now - timedelta(hours=25)
        state = evaluate_view_state(
            last_sync_status=SyncStatus.SUCCESS,
            auth_state=AuthState.AUTHENTICATED,
            balance_amount=75.0,
            balance_updated_at=old_update,
            freshness_hours=24,
            current_time=now,
        )
        assert state == ViewState.STALE

    def test_failed_status_without_error_code_returns_error(self) -> None:
        now = datetime.now(UTC)
        recent_update = now - timedelta(hours=2)
        state = evaluate_view_state(
            last_sync_status=SyncStatus.FAILED,
            auth_state=AuthState.AUTHENTICATED,
            balance_amount=75.0,
            balance_updated_at=recent_update,
            freshness_hours=24,
            current_time=now,
        )
        assert state == ViewState.ERROR

    @pytest.mark.parametrize(
        ("error_code", "expected"),
        [
            ("IP_RATE_LIMITED", ViewState.IP_RATE_LIMITED),
            ("ACCOUNT_LOCKED", ViewState.ACCOUNT_LOCKED),
            ("REQUIRES_2FA", ViewState.REQUIRES_2FA),
            ("INVALID_CREDENTIALS", ViewState.INVALID_CREDENTIALS),
            ("UNKNOWN", ViewState.ERROR),
        ],
    )
    def test_failed_status_maps_persisted_error_code(
        self, error_code: str, expected: ViewState
    ) -> None:
        assert (
            evaluate_view_state(
                SyncStatus.FAILED,
                AuthState.AUTHENTICATED,
                10.0,
                datetime.now(UTC),
                last_error_code=error_code,
            )
            == expected
        )

    def test_priority_4_error(self) -> None:
        """Rule 4: No prior balance snapshot, and latest sync attempt failed."""
        state = evaluate_view_state(
            last_sync_status=SyncStatus.FAILED,
            auth_state=AuthState.AUTHENTICATED,
            balance_amount=None,
            balance_updated_at=None,
        )
        assert state == ViewState.ERROR

    def test_priority_5_nodata(self) -> None:
        """Rule 5: No prior balance snapshot, and no failure yet."""
        state = evaluate_view_state(
            last_sync_status=SyncStatus.IDLE,
            auth_state=AuthState.AUTHENTICATED,
            balance_amount=None,
            balance_updated_at=None,
        )
        assert state == ViewState.NO_DATA

    def test_priority_6_fresh(self) -> None:
        """Rule 6: Valid balance within threshold, authenticated, latest sync succeeded."""
        now = datetime.now(UTC)
        state = evaluate_view_state(
            last_sync_status=SyncStatus.SUCCESS,
            auth_state=AuthState.AUTHENTICATED,
            balance_amount=250.0,
            balance_updated_at=now - timedelta(hours=5),
            freshness_hours=24,
            current_time=now,
        )
        assert state == ViewState.FRESH

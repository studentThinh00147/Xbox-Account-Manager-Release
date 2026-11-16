from datetime import UTC, datetime

import pytest

from xbox_manager.core.dto import OrderTransactionDTO
from xbox_manager.core.exceptions import InvalidReconciliationTransitionError
from xbox_manager.core.reconciliation import ReconciliationStateMachine
from xbox_manager.core.value_objects import OrderState, ReconciliationStatus


def _order(ordered_date: datetime, state: OrderState = OrderState.PURCHASED) -> OrderTransactionDTO:
    return OrderTransactionDTO(
        order_id="order-1",
        ordered_date=ordered_date,
        description="test",
        amount=1,
        currency="USD",
        order_state=state,
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("current", "target"),
    [
        (ReconciliationStatus.PENDING, ReconciliationStatus.VERIFIED_MATCH),
        (ReconciliationStatus.PENDING, ReconciliationStatus.DISPUTED_DIFF),
        (ReconciliationStatus.PENDING, ReconciliationStatus.INTERNAL_LEAK),
        (ReconciliationStatus.VERIFIED_MATCH, ReconciliationStatus.RESOLVED),
        (ReconciliationStatus.DISPUTED_DIFF, ReconciliationStatus.RESOLVED),
        (ReconciliationStatus.INTERNAL_LEAK, ReconciliationStatus.RESOLVED),
    ],
)
def test_transition_accepts_valid_lifecycle_transitions(
    current: ReconciliationStatus,
    target: ReconciliationStatus,
) -> None:
    assert ReconciliationStateMachine.transition(current, target) == target


@pytest.mark.unit
@pytest.mark.parametrize(
    ("current", "target"),
    [
        (ReconciliationStatus.PENDING, ReconciliationStatus.RESOLVED),
        (ReconciliationStatus.VERIFIED_MATCH, ReconciliationStatus.DISPUTED_DIFF),
        (ReconciliationStatus.DISPUTED_DIFF, ReconciliationStatus.INTERNAL_LEAK),
        (ReconciliationStatus.INTERNAL_LEAK, ReconciliationStatus.VERIFIED_MATCH),
        (ReconciliationStatus.RESOLVED, ReconciliationStatus.PENDING),
        (ReconciliationStatus.RESOLVED, ReconciliationStatus.VERIFIED_MATCH),
    ],
)
def test_transition_rejects_invalid_lifecycle_transitions(
    current: ReconciliationStatus,
    target: ReconciliationStatus,
) -> None:
    with pytest.raises(InvalidReconciliationTransitionError):
        ReconciliationStateMachine.transition(current, target)


@pytest.mark.unit
def test_transition_is_idempotent_for_current_status() -> None:
    status = ReconciliationStatus.RESOLVED

    assert ReconciliationStateMachine.transition(status, status) == status


@pytest.mark.unit
def test_first_check_marks_internal_leak_for_spend_after_import() -> None:
    imported_at = datetime(2026, 1, 2, tzinfo=UTC)
    checked_at = datetime(2026, 1, 4, tzinfo=UTC)

    status = ReconciliationStateMachine.reconcile_first_check(
        ReconciliationStatus.PENDING,
        100,
        90,
        imported_at,
        checked_at,
        None,
        [_order(datetime(2026, 1, 3, tzinfo=UTC))],
    )

    assert status == ReconciliationStatus.INTERNAL_LEAK


@pytest.mark.unit
def test_first_check_marks_dispute_when_no_spend_is_in_delivery_windows() -> None:
    received_at = datetime(2026, 1, 1, tzinfo=UTC)
    imported_at = datetime(2026, 1, 2, tzinfo=UTC)
    checked_at = datetime(2026, 1, 4, tzinfo=UTC)

    status = ReconciliationStateMachine.reconcile_first_check(
        ReconciliationStatus.PENDING,
        100,
        90,
        imported_at,
        checked_at,
        received_at,
        [_order(datetime(2025, 12, 31, tzinfo=UTC))],
    )

    assert status == ReconciliationStatus.DISPUTED_DIFF


@pytest.mark.unit
def test_first_check_does_not_change_verified_match() -> None:
    now = datetime(2026, 1, 4, tzinfo=UTC)

    status = ReconciliationStateMachine.reconcile_first_check(
        ReconciliationStatus.VERIFIED_MATCH,
        100,
        50,
        now,
        now,
        None,
        [_order(now)],
    )

    assert status == ReconciliationStatus.VERIFIED_MATCH

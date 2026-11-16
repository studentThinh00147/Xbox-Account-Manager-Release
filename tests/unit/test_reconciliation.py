import pytest

from xbox_manager.core.exceptions import InvalidReconciliationTransitionError
from xbox_manager.core.reconciliation import ReconciliationStateMachine
from xbox_manager.core.value_objects import ReconciliationStatus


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

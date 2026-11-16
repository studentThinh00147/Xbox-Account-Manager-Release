"""Reconciliation status state machine."""

from __future__ import annotations

from typing import ClassVar

from xbox_manager.core.exceptions import InvalidReconciliationTransitionError
from xbox_manager.core.value_objects import ReconciliationStatus


class ReconciliationStateMachine:
    """Validate lifecycle transitions for an account reconciliation."""

    _TRANSITIONS: ClassVar[dict[ReconciliationStatus, frozenset[ReconciliationStatus]]] = {
        ReconciliationStatus.PENDING: frozenset(
            {
                ReconciliationStatus.VERIFIED_MATCH,
                ReconciliationStatus.DISPUTED_DIFF,
                ReconciliationStatus.INTERNAL_LEAK,
            }
        ),
        ReconciliationStatus.VERIFIED_MATCH: frozenset({ReconciliationStatus.RESOLVED}),
        ReconciliationStatus.DISPUTED_DIFF: frozenset({ReconciliationStatus.RESOLVED}),
        ReconciliationStatus.INTERNAL_LEAK: frozenset({ReconciliationStatus.RESOLVED}),
        ReconciliationStatus.RESOLVED: frozenset(),
    }

    @classmethod
    def can_transition(
        cls,
        current: ReconciliationStatus,
        target: ReconciliationStatus,
    ) -> bool:
        """Return whether the requested transition is valid."""
        return current == target or target in cls._TRANSITIONS[current]

    @classmethod
    def transition(
        cls,
        current: ReconciliationStatus,
        target: ReconciliationStatus,
    ) -> ReconciliationStatus:
        """Validate and return the target reconciliation status."""
        if not cls.can_transition(current, target):
            raise InvalidReconciliationTransitionError(
                f"Invalid reconciliation transition: {current.value} -> {target.value}."
            )
        return target

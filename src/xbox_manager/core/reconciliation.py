"""Reconciliation status state machine."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import ClassVar

from xbox_manager.core.dto import OrderTransactionDTO
from xbox_manager.core.exceptions import InvalidReconciliationTransitionError
from xbox_manager.core.value_objects import OrderState, ReconciliationStatus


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

    @classmethod
    def reconcile_first_check(
        cls,
        current: ReconciliationStatus,
        initial_balance: float | None,
        actual_balance: float | None,
        imported_at: datetime,
        first_check_at: datetime,
        received_at: datetime | None,
        orders: list[OrderTransactionDTO],
    ) -> ReconciliationStatus:
        """Classify the first successful balance check using the two gates."""
        if current != ReconciliationStatus.PENDING:
            return current
        if initial_balance is None or actual_balance is None:
            return current

        initial = Decimal(str(initial_balance))
        actual = Decimal(str(actual_balance))
        if actual == initial:
            return cls.transition(current, ReconciliationStatus.VERIFIED_MATCH)
        if actual > initial:
            return cls.transition(current, ReconciliationStatus.DISPUTED_DIFF)

        if cls._has_spend_between(orders, imported_at, first_check_at):
            return cls.transition(current, ReconciliationStatus.INTERNAL_LEAK)
        if received_at is not None and cls._has_spend_between(
            orders, received_at, imported_at
        ):
            return cls.transition(current, ReconciliationStatus.INTERNAL_LEAK)
        return cls.transition(current, ReconciliationStatus.DISPUTED_DIFF)

    @staticmethod
    def _has_spend_between(
        orders: list[OrderTransactionDTO],
        start: datetime,
        end: datetime,
    ) -> bool:
        return any(
            start <= order.ordered_date <= end
            and order.order_state
            in {
                OrderState.PURCHASED,
                OrderState.REFUNDED,
                OrderState.REDEEMED,
            }
            for order in orders
        )

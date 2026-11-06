"""Core data transfer objects for service and persistence boundaries."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from xbox_manager.core.value_objects import (
    AuthState,
    BalanceSource,
    OrderState,
    SyncStatus,
    TransactionProductType,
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


@dataclass(slots=True, frozen=True)
class AccountBalanceUpdateDTO:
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
    identifier: str
    password: str | None = None
    display_name: str | None = None
    note: str | None = None
    tags: str | None = None


@dataclass(slots=True, frozen=True)
class AccountUpdateDTO:
    display_name: str | Any | None = UNSET
    password: str | Any | None = UNSET
    note: str | Any | None = UNSET
    tags: str | Any | None = UNSET


@dataclass(slots=True, frozen=True)
class AccountBatchItemDTO:
    identifier: str
    password: str | None = None
    display_name: str | None = None
    note: str | None = None
    tags: str | None = None


@dataclass(slots=True, frozen=True)
class AccountFilterDTO:
    search_query: str | None = None
    sync_status: SyncStatus | None = None
    auth_state: AuthState | None = None
    tag: str | None = None
    has_balance: bool | None = None
    balance_updated_before: datetime | None = None
    balance_updated_after: datetime | None = None
    country: str | None = None
    display_name: str | None = None


@dataclass(slots=True, frozen=True)
class OrderLineItemDTO:
    line_item_id: str
    product_id: str
    sku_id: str
    product_type: str
    description: str
    quantity: int
    total_amount: float
    tax: float
    classified_type: TransactionProductType = TransactionProductType.UNKNOWN
    robux_amount: int | None = None


@dataclass(slots=True, frozen=True)
class OrderTransactionDTO:
    order_id: str
    ordered_date: datetime
    description: str
    amount: float
    currency: str
    order_state: OrderState
    transaction_status: int = 0
    piid: str | None = None
    user_id: str | None = None
    email: str | None = None
    country: str | None = None
    line_items: tuple[OrderLineItemDTO, ...] = field(default_factory=tuple)


@dataclass(slots=True, frozen=True)
class OrderHistoryResult:
    orders: list[OrderTransactionDTO] = field(default_factory=list)
    has_more: bool = False
    continuation_token: str | None = None

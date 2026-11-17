"""Order and transaction payload parser for Microsoft Payment Transactions API."""

import math
import re
from datetime import UTC, datetime
from typing import Any

from xbox_manager.core.dto import OrderHistoryResult, OrderLineItemDTO, OrderTransactionDTO
from xbox_manager.core.value_objects import OrderState, TransactionProductType

ROBUX_CATALOG_MAP: dict[str, int] = {
    "9NH6SMMZQHM9": 80,
    "9PH0VHQ4CNFF": 500,
    "9NRQLWSN0K89": 1000,
    "9NH22L8775FQ": 2000,
}

ROBUX_REGEX = re.compile(r"(?i)\b(?P<count>\d+)\s*Robux\b")
GIFTCARD_KEYWORDS = ("gift card", "posa", "csv - ")


def parse_order_date(raw_date: Any) -> datetime | None:
    """Parse ISO-8601 datetime string with timezone into UTC datetime."""
    if not isinstance(raw_date, str) or not raw_date.strip():
        return None
    try:
        clean = raw_date.strip().replace("Z", "+00:00")
        parsed = datetime.fromisoformat(clean)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    except (ValueError, TypeError):
        return None


def _parse_bool(raw_value: Any) -> bool:
    """Parse a boolean-like API value without treating string 'false' as true."""
    if isinstance(raw_value, bool):
        return raw_value
    if isinstance(raw_value, str):
        return raw_value.strip().lower() in {"1", "true", "yes"}
    return bool(raw_value)


def _parse_float(raw_value: Any, field_name: str, default: float | None = None) -> float:
    """Parse a finite floating point value or reject malformed input."""
    if raw_value is None and default is not None:
        return default
    if isinstance(raw_value, bool):
        raise ValueError(f"{field_name} must be numeric")
    try:
        parsed = float(raw_value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field_name} must be numeric") from error
    if not math.isfinite(parsed):
        raise ValueError(f"{field_name} must be finite")
    return parsed


def _parse_quantity(raw_value: Any) -> int:
    """Parse a positive integer quantity or reject malformed input."""
    if raw_value is None:
        return 1
    if isinstance(raw_value, bool):
        raise ValueError("quantity must be a positive integer")
    try:
        parsed = float(raw_value)
    except (TypeError, ValueError) as error:
        raise ValueError("quantity must be a positive integer") from error
    if not math.isfinite(parsed) or not parsed.is_integer() or parsed < 1:
        raise ValueError("quantity must be a positive integer")
    return int(parsed)


def classify_line_item(
    product_id: str, description: str, product_type: str, order_state: OrderState
) -> tuple[TransactionProductType, int | None]:
    """Classify product item type and detect Robux amount or gift card indicators."""
    normalized_pid = product_id.strip().upper()
    if normalized_pid in ROBUX_CATALOG_MAP:
        return TransactionProductType.ROBUX, ROBUX_CATALOG_MAP[normalized_pid]

    match = ROBUX_REGEX.search(description)
    if match:
        try:
            return TransactionProductType.ROBUX, int(match.group("count"))
        except (ValueError, TypeError):
            return TransactionProductType.ROBUX, None

    desc_lower = description.lower()
    if order_state == OrderState.REDEEMED or any(
        keyword in desc_lower for keyword in GIFTCARD_KEYWORDS
    ):
        return TransactionProductType.GIFTCARD_REDEEM, None

    if product_type.strip().lower() == "consumable":
        return TransactionProductType.CONSUMABLE_OTHER, None

    return TransactionProductType.UNKNOWN, None


def parse_line_item(item_raw: dict[str, Any], order_state: OrderState) -> OrderLineItemDTO | None:
    """Parse a single order line item into OrderLineItemDTO."""
    line_item_id = str(item_raw.get("orderLineItemId", "")).strip()
    product_id = str(item_raw.get("productId", "")).strip().upper()
    sku_id = str(item_raw.get("skuId", "")).strip()
    product_type = str(item_raw.get("productType", "")).strip()
    description = str(item_raw.get("description", "")).strip()

    try:
        quantity = _parse_quantity(item_raw.get("quantity"))
        total_amount = _parse_float(item_raw.get("totalAmount"), "totalAmount", default=0.0)
        tax = _parse_float(item_raw.get("tax"), "tax", default=0.0)
    except ValueError:
        return None

    classified_type, robux_amount = classify_line_item(
        product_id, description, product_type, order_state
    )

    return OrderLineItemDTO(
        line_item_id=line_item_id,
        product_id=product_id,
        sku_id=sku_id,
        product_type=product_type,
        description=description,
        quantity=quantity,
        total_amount=total_amount,
        tax=tax,
        classified_type=classified_type,
        robux_amount=robux_amount,
    )


def parse_order_transaction(raw: dict[str, Any]) -> OrderTransactionDTO | None:
    """Parse single order object into OrderTransactionDTO."""
    order_id = raw.get("orderId")
    if not isinstance(order_id, str) or not order_id.strip():
        return None

    ordered_date = parse_order_date(raw.get("orderedDate"))
    if ordered_date is None:
        return None

    try:
        amount = _parse_float(raw.get("amount"), "amount", default=0.0)
    except ValueError:
        return None

    currency = str(raw.get("currency", "USD")).strip().upper() or "USD"
    state_str = str(raw.get("orderState", "UNKNOWN")).strip().upper()
    try:
        order_state = OrderState(state_str)
    except ValueError:
        order_state = OrderState.UNKNOWN

    try:
        status = int(raw.get("transactionStatus", 0))
    except (ValueError, TypeError):
        status = 0

    piid = str(raw.get("piid")).strip() if raw.get("piid") else None
    user_id = str(raw.get("userId")).strip() if raw.get("userId") else None
    email = str(raw.get("email")).strip() if raw.get("email") else None
    country = str(raw.get("country")).strip().upper() if raw.get("country") else None
    description = str(raw.get("description", "")).strip()

    raw_items = raw.get("orderLineItems")
    line_items: list[OrderLineItemDTO] = []
    if isinstance(raw_items, list):
        for item_raw in raw_items:
            if isinstance(item_raw, dict):
                parsed_item = parse_line_item(item_raw, order_state)
                if parsed_item is None:
                    return None
                line_items.append(parsed_item)

    return OrderTransactionDTO(
        order_id=order_id.strip(),
        ordered_date=ordered_date,
        description=description,
        amount=amount,
        currency=currency,
        order_state=order_state,
        transaction_status=status,
        piid=piid,
        user_id=user_id,
        email=email,
        country=country,
        line_items=tuple(line_items),
    )


def parse_payment_transactions_result(payload: Any) -> OrderHistoryResult:
    """Parse a paymentTransactions response page including pagination metadata."""
    if not isinstance(payload, dict):
        return OrderHistoryResult()

    raw_orders = payload.get("orders")
    if not isinstance(raw_orders, list):
        raw_orders = []

    results: list[OrderTransactionDTO] = []
    for raw_order in raw_orders:
        if isinstance(raw_order, dict):
            parsed = parse_order_transaction(raw_order)
            if parsed is not None:
                results.append(parsed)

    results.sort(key=lambda order: order.ordered_date, reverse=True)

    raw_token = payload.get("continuationToken")
    if not isinstance(raw_token, str) or not raw_token.strip():
        raw_token = payload.get("continuation_token")
    continuation_token = (
        raw_token.strip() if isinstance(raw_token, str) and raw_token.strip() else None
    )

    raw_has_more = payload.get("hasMoreRecords")
    if raw_has_more is None:
        raw_has_more = payload.get("has_more")
    has_more = (
        _parse_bool(raw_has_more) if raw_has_more is not None else continuation_token is not None
    )

    return OrderHistoryResult(
        orders=results,
        has_more=has_more,
        continuation_token=continuation_token,
    )


def parse_payment_transactions_payload(payload: Any) -> list[OrderTransactionDTO]:
    """Parse top-level paymentTransactions response into a sorted list of OrderTransactionDTO."""
    return parse_payment_transactions_result(payload).orders

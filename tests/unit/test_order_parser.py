"""Unit tests for Microsoft order history and payment transaction payload parser."""

import json
from datetime import UTC
from pathlib import Path

from xbox_manager.core.dto import OrderHistoryResult, OrderTransactionDTO
from xbox_manager.core.value_objects import OrderState, TransactionProductType
from xbox_manager.infrastructure.microsoft.order_parser import (
    classify_line_item,
    parse_line_item,
    parse_order_date,
    parse_order_transaction,
    parse_payment_transactions_payload,
    parse_payment_transactions_result,
)


def test_parse_order_date_iso_and_utc() -> None:
    dt_str = "2026-09-29T11:37:42.0182515+00:00"
    parsed = parse_order_date(dt_str)
    assert parsed.year == 2026
    assert parsed.month == 9
    assert parsed.day == 29
    assert parsed.hour == 11
    assert parsed.minute == 37
    assert parsed.second == 42
    assert parsed.tzinfo == UTC


def test_parse_order_date_zulu() -> None:
    dt_str = "2026-10-15T08:30:00Z"
    parsed = parse_order_date(dt_str)
    assert parsed.year == 2026
    assert parsed.month == 10
    assert parsed.day == 15
    assert parsed.hour == 8
    assert parsed.tzinfo == UTC


def test_parse_order_date_invalid_returns_none() -> None:
    assert parse_order_date("not-a-date") is None
    assert parse_order_date(None) is None
    assert parse_order_date("") is None
    assert parse_order_date("2026-09-29T11:37:42") is not None


def test_classify_line_item_known_catalog_ids() -> None:
    p_type, amount = classify_line_item("9NH6SMMZQHM9", "Item", "Consumable", OrderState.PURCHASED)
    assert p_type == TransactionProductType.ROBUX
    assert amount == 80

    p_type, amount = classify_line_item("9PH0VHQ4CNFF", "Item", "Consumable", OrderState.PURCHASED)
    assert p_type == TransactionProductType.ROBUX
    assert amount == 500

    p_type, amount = classify_line_item("9NRQLWSN0K89", "Item", "Consumable", OrderState.PURCHASED)
    assert p_type == TransactionProductType.ROBUX
    assert amount == 1000

    p_type, amount = classify_line_item("9NH22L8775FQ", "Item", "Consumable", OrderState.PURCHASED)
    assert p_type == TransactionProductType.ROBUX
    assert amount == 2000


def test_classify_line_item_regex_fallback() -> None:
    p_type, amount = classify_line_item(
        "UNKNOWN_PID", "4500 Robux:Roblox Pack", "Consumable", OrderState.PURCHASED
    )
    assert p_type == TransactionProductType.ROBUX
    assert amount == 4500


def test_classify_line_item_giftcard_and_redeemed() -> None:
    p_type, _ = classify_line_item(
        "PID1", "Xbox Variable Load POSA Gift Card", "Durable", OrderState.PURCHASED
    )
    assert p_type == TransactionProductType.GIFTCARD_REDEEM

    p_type, _ = classify_line_item("PID2", "CSV - 15.00 USD", "Consumable", OrderState.REDEEMED)
    assert p_type == TransactionProductType.GIFTCARD_REDEEM


def test_classify_line_item_consumable_other() -> None:
    p_type, amount = classify_line_item(
        "PID3", "In-game coins pack", "Consumable", OrderState.PURCHASED
    )
    assert p_type == TransactionProductType.CONSUMABLE_OTHER
    assert amount is None


def test_parse_line_item_valid() -> None:
    item_raw = {
        "orderLineItemId": "d7a32bc0-34a5-4e87-90dd-3e5c6edf37f5",
        "productType": "Consumable",
        "description": "500 Robux:Roblox - Windows",
        "skuId": "0010",
        "productId": "9PH0VHQ4CNFF",
        "quantity": 2,
        "currency": "USD",
        "totalAmount": 9.98,
        "tax": 0.0,
    }
    line_item = parse_line_item(item_raw, OrderState.PURCHASED)
    assert line_item.line_item_id == "d7a32bc0-34a5-4e87-90dd-3e5c6edf37f5"
    assert line_item.product_id == "9PH0VHQ4CNFF"
    assert line_item.quantity == 2
    assert line_item.total_amount == 9.98
    assert line_item.classified_type == TransactionProductType.ROBUX
    assert line_item.robux_amount == 500


def test_parse_order_transaction_missing_id() -> None:
    assert parse_order_transaction({}) is None
    assert parse_order_transaction({"orderId": ""}) is None


def _raw_order() -> dict[str, object]:
    return {
        "orderId": "order-1",
        "orderedDate": "2026-09-29T11:37:42.0182515+00:00",
        "description": "500 Robux",
        "amount": 4.99,
        "currency": "USD",
        "orderState": "Purchased",
        "transactionStatus": 0,
        "orderLineItems": [
            {
                "orderLineItemId": "item-1",
                "productType": "Consumable",
                "description": "500 Robux:Roblox - Windows",
                "productId": "9PH0VHQ4CNFF",
                "quantity": 1,
                "totalAmount": 4.99,
                "tax": 0.0,
            }
        ],
    }


def test_parse_order_transaction_rejects_invalid_timestamp() -> None:
    order = _raw_order()
    order["orderedDate"] = "not-a-date"
    assert parse_order_transaction(order) is None

    del order["orderedDate"]
    assert parse_order_transaction(order) is None


def test_parse_order_transaction_rejects_invalid_monetary_values() -> None:
    order = _raw_order()
    order["amount"] = "not-a-number"
    assert parse_order_transaction(order) is None

    order = _raw_order()
    order["orderLineItems"] = [
        {
            "orderLineItemId": "item-1",
            "quantity": 0,
            "totalAmount": 4.99,
            "tax": 0.0,
        }
    ]
    assert parse_order_transaction(order) is None

    item = {
        "orderLineItemId": "item-1",
        "quantity": "many",
        "totalAmount": 4.99,
        "tax": 0.0,
    }
    assert parse_line_item(item, OrderState.PURCHASED) is None


def test_parse_payment_transactions_result_metadata() -> None:
    payload = {
        "hasMoreRecords": "false",
        "continuationToken": "",
        "orders": [_raw_order()],
    }
    result = parse_payment_transactions_result(payload)
    assert isinstance(result, OrderHistoryResult)
    assert len(result.orders) == 1
    assert result.has_more is False
    assert result.continuation_token is None

    payload["hasMoreRecords"] = True
    payload["continuationToken"] = "next-page"
    result = parse_payment_transactions_result(payload)
    assert result.has_more is True
    assert result.continuation_token == "next-page"


def test_parse_payment_transactions_real_fixture() -> None:
    fixture_path = Path(__file__).parents[2] / "docs" / "paymentTransaction.txt"
    if fixture_path.exists():
        content = fixture_path.read_text(encoding="utf-8")
        start_idx = content.find("{")
        payload = json.loads(content[start_idx:])
    else:
        payload = {
            "pageSize": 100,
            "hasMoreRecords": False,
            "orders": [
                {
                    "orderId": f"ord-{i:02d}",
                    "orderedDate": f"2026-09-29T11:{i:02d}:00.0000000+00:00",
                    "description": "Robux Bundle",
                    "amount": 9.99,
                    "currency": "USD",
                    "orderState": "Purchased",
                    "transactionStatus": 0,
                    "orderLineItems": [
                        {
                            "orderLineItemId": f"item-{i}",
                            "productId": "9NH22L8775FQ",
                            "skuId": "0010",
                            "productType": "Consumable",
                            "description": "2000 Robux:Roblox - Windows",
                            "quantity": 1,
                            "currency": "USD",
                            "totalAmount": 9.99,
                            "tax": 0.0,
                        }
                    ],
                }
                for i in range(15)
            ],
        }

    orders = parse_payment_transactions_payload(payload)
    assert len(orders) == 15
    assert all(isinstance(o, OrderTransactionDTO) for o in orders)

    first_order = orders[0]
    assert first_order.currency == "USD"
    assert first_order.order_state == OrderState.PURCHASED
    assert len(first_order.line_items) == 1
    assert first_order.line_items[0].classified_type == TransactionProductType.ROBUX

    total_amount = sum(o.amount for o in orders)
    assert round(total_amount, 2) == 149.85

    for i in range(len(orders) - 1):
        assert orders[i].ordered_date >= orders[i + 1].ordered_date

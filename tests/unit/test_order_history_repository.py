"""Unit tests for order_history database persistence and repository methods."""

from datetime import UTC, datetime

from xbox_manager.core.dto import OrderLineItemDTO, OrderTransactionDTO
from xbox_manager.core.entities import Account
from xbox_manager.core.value_objects import OrderState, TransactionProductType
from xbox_manager.infrastructure.db.connection import create_connection
from xbox_manager.infrastructure.db.migrations import initialize_database
from xbox_manager.infrastructure.db.sqlite_account_repo import SqliteAccountRepository


def _make_sample_order(
    order_id: str,
    ordered_date: datetime,
    amount: float = 4.99,
    description: str = "500 Robux",
    robux_amount: int | None = 500,
) -> OrderTransactionDTO:
    line_item = OrderLineItemDTO(
        line_item_id=f"item-{order_id}",
        product_id="9PH0VHQ4CNFF",
        sku_id="0010",
        product_type="Consumable",
        description=f"{description}:Roblox - Windows",
        quantity=1,
        total_amount=amount,
        tax=0.0,
        classified_type=TransactionProductType.ROBUX,
        robux_amount=robux_amount,
    )
    return OrderTransactionDTO(
        order_id=order_id,
        ordered_date=ordered_date,
        description=description,
        amount=amount,
        currency="USD",
        order_state=OrderState.PURCHASED,
        transaction_status=0,
        piid="piid-1234",
        user_id="user-5678",
        email="test@domain.com",
        country="US",
        line_items=(line_item,),
    )


def test_save_and_get_order_history() -> None:
    conn = create_connection(":memory:")
    initialize_database(conn)
    repo = SqliteAccountRepository(conn)

    account = repo.create(Account(identifier="tester1@outlook.com"))
    assert account.id is not None

    date1 = datetime(2026, 9, 29, 11, 10, 0, tzinfo=UTC)
    date2 = datetime(2026, 9, 29, 11, 30, 0, tzinfo=UTC)

    order1 = _make_sample_order("order-1", date1, 0.99, "80 Robux", 80)
    order2 = _make_sample_order("order-2", date2, 4.99, "500 Robux", 500)

    saved_count = repo.save_order_history(account.id, [order1, order2])
    assert saved_count == 2

    retrieved = repo.get_order_history(account.id)
    assert len(retrieved) == 2
    assert retrieved[0].order_id == "order-2"
    assert retrieved[0].amount == 4.99
    assert len(retrieved[0].line_items) == 1
    assert retrieved[0].line_items[0].robux_amount == 500
    assert retrieved[0].line_items[0].classified_type == TransactionProductType.ROBUX

    assert retrieved[1].order_id == "order-1"
    assert retrieved[1].amount == 0.99
    assert retrieved[1].line_items[0].robux_amount == 80


def test_save_order_history_upsert_conflict() -> None:
    conn = create_connection(":memory:")
    initialize_database(conn)
    repo = SqliteAccountRepository(conn)

    account = repo.create(Account(identifier="tester2@outlook.com"))
    assert account.id is not None

    date1 = datetime(2026, 9, 29, 12, 0, 0, tzinfo=UTC)
    order = _make_sample_order("order-unique", date1, 4.99, "500 Robux")
    repo.save_order_history(account.id, [order])

    order_updated = _make_sample_order("order-unique", date1, 9.99, "1000 Robux", 1000)
    saved_count = repo.save_order_history(account.id, [order_updated])
    assert saved_count == 1

    retrieved = repo.get_order_history(account.id)
    assert len(retrieved) == 1
    assert retrieved[0].amount == 9.99
    assert retrieved[0].description == "1000 Robux"
    assert retrieved[0].line_items[0].robux_amount == 1000


def test_save_empty_orders_returns_zero() -> None:
    conn = create_connection(":memory:")
    initialize_database(conn)
    repo = SqliteAccountRepository(conn)

    assert repo.save_order_history(1, []) == 0


def test_cascade_delete_order_history() -> None:
    conn = create_connection(":memory:")
    initialize_database(conn)
    repo = SqliteAccountRepository(conn)

    account = repo.create(Account(identifier="cascade@outlook.com"))
    assert account.id is not None

    order = _make_sample_order("order-cascade", datetime(2026, 9, 29, 10, 0, 0, tzinfo=UTC))
    repo.save_order_history(account.id, [order])
    assert len(repo.get_order_history(account.id)) == 1

    repo.delete(account.id)
    assert len(repo.get_order_history(account.id)) == 0

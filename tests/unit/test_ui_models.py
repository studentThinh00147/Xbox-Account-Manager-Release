from datetime import UTC, datetime

from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from xbox_manager.core.dto import AccountListItemDTO
from xbox_manager.core.value_objects import AuthState, ReconciliationStatus, SyncStatus, ViewState
from xbox_manager.ui.models.account_table_model import AccountTableModel


def make_item(
    account_id: int = 1,
    balance_amount: float | None = None,
    initial_balance: float | None = None,
    last_sync_status: SyncStatus = SyncStatus.IDLE,
    reconciliation_status: ReconciliationStatus = ReconciliationStatus.PENDING,
    received_at: datetime | None = None,
) -> AccountListItemDTO:
    now = datetime.now(UTC)
    return AccountListItemDTO(
        id=account_id,
        identifier=f"account{account_id}@outlook.com",
        display_name="Player",
        tags=None,
        auth_state=AuthState.NOT_AUTHENTICATED,
        balance_amount=balance_amount,
        balance_currency="USD" if balance_amount is not None else None,
        balance_updated_at=now if balance_amount is not None else None,
        last_sync_status=last_sync_status,
        created_at=now,
        updated_at=now,
        has_password=False,
        has_token=False,
        country="US",
        initial_balance=initial_balance,
        reconciliation_status=reconciliation_status,
        received_at=received_at,
    )


def test_account_table_projects_reconciliation_columns(qtbot: QtBot) -> None:
    qtbot.wait(0)
    model = AccountTableModel()
    model.set_items(
        [
            make_item(
                balance_amount=125.5,
                initial_balance=200.0,
                reconciliation_status=ReconciliationStatus.INTERNAL_LEAK,
            )
        ]
    )

    assert model.columnCount() == 10
    assert model.data(model.index(0, 1)) == "account1@outlook.com"
    assert model.data(model.index(0, 2)) == "—"
    assert model.data(model.index(0, 3)) == "Player"
    assert model.data(model.index(0, 4)) == "US"
    assert model.data(model.index(0, 5)) == "125.50 USD"
    assert model.data(model.index(0, 6)) == "200.00 USD"
    assert model.data(model.index(0, 7)) == "TỐT"
    assert model.data(model.index(0, 7), Qt.ItemDataRole.ForegroundRole) is not None
    assert model.data(model.index(0, 8)) == "RÒ RỈ NỘI BỘ"
    assert model.data(model.index(0, 9)) == ""


def test_account_table_preserves_missing_balance_and_checkbox_selection(qtbot: QtBot) -> None:
    qtbot.wait(0)
    model = AccountTableModel()
    model.set_items([make_item()])
    checkbox = model.index(0, 0)

    assert model.data(model.index(0, 5)) == "—"
    assert model.data(checkbox, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked
    assert model.setData(checkbox, Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
    assert model.data(checkbox, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
    assert model.selected_account_ids == {1}


def test_account_table_set_data_accepts_int_and_enum_check_states(qtbot: QtBot) -> None:
    qtbot.wait(0)
    model = AccountTableModel()
    model.set_items([make_item(), make_item(account_id=2)])
    first = model.index(0, 0)
    second = model.index(1, 0)

    assert model.setData(first, 2, Qt.ItemDataRole.CheckStateRole)
    assert model.selected_account_ids == {1}
    assert model.setData(second, Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
    assert model.selected_account_ids == {1, 2}
    assert model.setData(first, 0, Qt.ItemDataRole.CheckStateRole)
    assert model.selected_account_ids == {2}
    assert model.setData(second, Qt.CheckState.Unchecked.value, Qt.ItemDataRole.CheckStateRole)
    assert model.selected_account_ids == set()
    assert not model.setData(first, 2, Qt.ItemDataRole.DisplayRole)
    assert not model.setData(model.index(0, 1), 2, Qt.ItemDataRole.CheckStateRole)


def test_account_table_projects_error_state(qtbot: QtBot) -> None:
    qtbot.wait(0)
    model = AccountTableModel()
    model.set_items([make_item(last_sync_status=SyncStatus.FAILED)])

    assert model.data(model.index(0, 7)) == "LỖI"
    assert model.data(model.index(0, 7), Qt.ItemDataRole.ToolTipRole)
    assert model.item_at(0).view_state == ViewState.ERROR


def test_account_table_update_item_and_batch(qtbot: QtBot) -> None:
    qtbot.wait(0)
    model = AccountTableModel()
    initial_item = make_item(account_id=10, balance_amount=10.0)
    model.set_items([initial_item])

    updated_item = make_item(account_id=10, balance_amount=50.0)
    model.update_item(updated_item)
    assert model.data(model.index(0, 5)) == "50.00 USD"

    from xbox_manager.core.entities import Account

    account_entity = Account(
        identifier="account10@outlook.com",
        balance_amount=99.0,
        balance_currency="USD",
        last_sync_status=SyncStatus.SUCCESS,
    )
    account_entity.id = 10
    model.update_items_batch([account_entity])
    assert model.data(model.index(0, 5)) == "99.00 USD"


def test_account_table_update_items_batch_preserves_initial_balance_and_reconciliation(
    qtbot: QtBot,
) -> None:
    qtbot.wait(0)
    model = AccountTableModel()
    model.set_items(
        [
            make_item(
                account_id=12,
                balance_amount=15.0,
                initial_balance=250.0,
                reconciliation_status=ReconciliationStatus.PENDING,
            )
        ]
    )

    from xbox_manager.core.entities import Account

    account_entity = Account(
        identifier="account12@outlook.com",
        balance_amount=120.0,
        balance_currency="USD",
        initial_balance=250.0,
        reconciliation_status=ReconciliationStatus.INTERNAL_LEAK,
        last_sync_status=SyncStatus.SUCCESS,
    )
    account_entity.id = 12
    model.update_items_batch([account_entity])

    assert model.data(model.index(0, 5)) == "120.00 USD"
    assert model.data(model.index(0, 6)) == "250.00 USD"
    assert model.data(model.index(0, 8)) == "RÒ RỈ NỘI BỘ"


def test_account_table_update_items_batch_preserves_received_at(qtbot: QtBot) -> None:
    qtbot.wait(0)
    model = AccountTableModel()
    received_at = datetime(2026, 11, 1, 9, 30, tzinfo=UTC)
    model.set_items([make_item(account_id=15, received_at=received_at)])

    from xbox_manager.core.entities import Account

    account_entity = Account(
        identifier="account15@outlook.com",
        balance_amount=75.0,
        balance_currency="USD",
        last_sync_status=SyncStatus.SUCCESS,
        received_at=received_at,
    )
    account_entity.id = 15
    model.update_items_batch([account_entity])

    assert model.item_at(0).received_at == received_at


def test_account_table_mark_syncing_switches_view_state_and_emits_data_changed(
    qtbot: QtBot,
) -> None:
    qtbot.wait(0)
    model = AccountTableModel()
    model.set_items([make_item(account_id=1), make_item(account_id=2), make_item(account_id=3)])
    emitted: list[tuple[int, int, int, int, list[int]]] = []
    model.dataChanged.connect(
        lambda left, right, roles: emitted.append(
            (left.row(), left.column(), right.row(), right.column(), [int(role) for role in roles])
        )
    )

    model.mark_syncing([1, 3])

    assert model.item_at(0).view_state == ViewState.SYNCING
    assert model.item_at(2).view_state == ViewState.SYNCING
    assert model.item_at(0).last_sync_status == SyncStatus.SYNCING
    assert model.item_at(1).view_state != ViewState.SYNCING
    assert model.data(model.index(0, 7)) == "ĐANG CHECK"
    assert emitted == [
        (
            0,
            5,
            2,
            9,
            [
                int(Qt.ItemDataRole.DisplayRole),
                int(Qt.ItemDataRole.DecorationRole),
                int(Qt.ItemDataRole.ForegroundRole),
                int(Qt.ItemDataRole.ToolTipRole),
                int(Qt.ItemDataRole.UserRole),
                int(Qt.ItemDataRole.BackgroundRole),
            ],
        )
    ]


def test_account_table_mark_syncing_ignores_unknown_and_already_syncing_rows(
    qtbot: QtBot,
) -> None:
    qtbot.wait(0)
    model = AccountTableModel()
    model.set_items([make_item(account_id=7, last_sync_status=SyncStatus.SYNCING)])
    emitted: list[object] = []
    model.dataChanged.connect(lambda *args: emitted.append(args))

    model.mark_syncing([7, 99])
    model.mark_syncing([])

    assert emitted == []

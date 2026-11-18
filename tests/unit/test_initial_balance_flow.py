"""Initial-balance import, manual edit dialog and UTC boundary behaviour."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from PySide6.QtCore import QDateTime
from pytestqt.qtbot import QtBot

from tests.unit.test_account_service import InMemoryAccountRepository, SpySecretStore
from xbox_manager.services.account_service import AccountService
from xbox_manager.ui.views.account_window import AccountDialog, _qdatetime_to_utc

IMPORT_LINES = {
    "no_balance": "a@hotmail.com  TEPfbo10151  r@hc0210.top  QqaeBrPrK",
    "pipe_no_spaces": "a@hotmail.com|TEPfbo10151|r@hc0210.top|QqaeBrPrK|150",
    "pipe_with_spaces": "a@hotmail.com | TEPfbo10151 | r@hc0210.top | QqaeBrPrK | 150",
    "numeric_mailbox_password": "a@hotmail.com  TEPfbo10151  r@hc0210.top  987654321  150",
    "numeric_password_no_balance": "a@hotmail.com  TEPfbo10151  r@hc0210.top  987654321",
}


class _RecordingMailRepository:
    """Minimal mail repository: records credentials saved during import."""

    def __init__(self) -> None:
        self.saved: list[object] = []

    def save_credential(self, credential: object) -> None:
        self.saved.append(credential)

    def __getattr__(self, name: str) -> object:
        raise AttributeError(name)


@pytest.fixture
def import_service() -> AccountService:
    return AccountService(
        repository=InMemoryAccountRepository(),
        secret_store=SpySecretStore(),
        mail_repository=_RecordingMailRepository(),  # type: ignore[arg-type]
    )


@pytest.mark.unit
class TestImportInitialBalance:
    @pytest.mark.parametrize(
        ("key", "expected"),
        [
            ("no_balance", None),
            ("pipe_no_spaces", 150.0),
            ("pipe_with_spaces", 150.0),
            ("numeric_mailbox_password", 150.0),
            ("numeric_password_no_balance", None),
        ],
    )
    def test_import_sets_or_leaves_initial_balance(
        self, import_service: AccountService, key: str, expected: float | None
    ) -> None:
        inserted, duplicates, errors = import_service.import_credentials_bulk([IMPORT_LINES[key]])

        assert (inserted, duplicates, errors) == (1, 0, [])
        account = import_service.get_by_identifier("a@hotmail.com")
        assert account is not None
        assert account.initial_balance == expected

    def test_pipe_delimiter_selected_explicitly_still_imports(
        self, import_service: AccountService
    ) -> None:
        inserted, _, errors = import_service.import_credentials_bulk(
            [IMPORT_LINES["pipe_no_spaces"]], delimiter="|"
        )
        assert (inserted, errors) == (1, [])


@pytest.mark.unit
class TestInitialBalanceDialog:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [("", None), ("   ", None), ("150", 150.0), ("150.5", 150.5), ("150,5", 150.5), ("0", 0.0)],
    )
    def test_valid_values(self, qtbot: QtBot, text: str, expected: float | None) -> None:
        dialog = AccountDialog()
        qtbot.addWidget(dialog)
        dialog.initial_balance.setText(text)
        assert dialog.initial_balance_value() == expected

    @pytest.mark.parametrize("text", ["abc", "-5", "nan", "inf", "12 34"])
    def test_invalid_values_raise(self, qtbot: QtBot, text: str) -> None:
        dialog = AccountDialog()
        qtbot.addWidget(dialog)
        dialog.initial_balance.setText(text)
        with pytest.raises(ValueError):
            dialog.initial_balance_value()

    def test_invalid_value_blocks_save(
        self, qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        warnings: list[str] = []
        monkeypatch.setattr(
            "xbox_manager.ui.views.account_window.QMessageBox.warning",
            lambda _parent, title, _text: warnings.append(title),
        )
        dialog = AccountDialog()
        qtbot.addWidget(dialog)
        dialog.identifier.setText("player@example.com")
        dialog.initial_balance.setText("abc")

        dialog._validate()

        assert warnings == ["Số dư không hợp lệ"]
        assert dialog.result() == 0

    def test_lock_makes_field_read_only(self, qtbot: QtBot) -> None:
        dialog = AccountDialog()
        qtbot.addWidget(dialog)
        dialog.lock_initial_balance("locked")
        assert dialog.initial_balance.isReadOnly()
        assert dialog.initial_balance.toolTip() == "locked"


@pytest.mark.unit
class TestUtcBoundary:
    def test_qdatetime_converts_to_aware_utc(self) -> None:
        result = _qdatetime_to_utc(QDateTime.currentDateTime())

        assert result.tzinfo is not None
        assert result.utcoffset() == timedelta(0)
        assert abs(result - datetime.now(UTC)) < timedelta(seconds=5)

    def test_result_matches_epoch_of_source_value(self) -> None:
        local = QDateTime.fromSecsSinceEpoch(1_700_000_000)
        assert _qdatetime_to_utc(local).timestamp() == 1_700_000_000

    def test_result_is_comparable_with_aware_order_dates(self) -> None:
        result = _qdatetime_to_utc(QDateTime.currentDateTime())
        order_date = datetime.now(timezone(timedelta(hours=7)))
        assert result <= order_date + timedelta(seconds=1)

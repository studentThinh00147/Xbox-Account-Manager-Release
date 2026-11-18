"""Unit tests for Core Domain Entities and DTOs."""

from dataclasses import asdict
from datetime import UTC, datetime

import pytest

from xbox_manager.core.dto import (
    UNSET,
    AccountBalanceUpdateDTO,
    AccountBatchItemDTO,
    AccountCreateDTO,
    AccountFilterDTO,
    AccountListItemDTO,
    AccountPageDTO,
    AccountUpdateDTO,
)
from xbox_manager.core.entities import Account, SyncAccountError, SyncBatch
from xbox_manager.core.value_objects import (
    AccountSortField,
    AuthState,
    BalanceSource,
    BatchStatus,
    ReconciliationStatus,
    SyncStatus,
    TriggerType,
    ViewState,
)


@pytest.mark.unit
class TestAccountEntity:
    """Tests for Account entity behavior, normalization, and memory efficiency."""

    def test_identifier_normalization(self) -> None:
        account = Account(identifier="  User.Name@Example.COM  ")
        assert account.identifier == "user.name@example.com"

    def test_balance_currency_uppercase(self) -> None:
        account = Account(identifier="user@example.com", balance_currency="usd")
        assert account.balance_currency == "USD"

    def test_balance_amount_strictly_none_by_default(self) -> None:
        """Verify balance_amount is None and NEVER auto-converted to 0.00."""
        account = Account(identifier="user@example.com")
        assert account.balance_amount is None
        assert account.initial_balance is None
        assert account.reconciliation_status == ReconciliationStatus.PENDING
        assert account.auth_state == AuthState.NOT_AUTHENTICATED
        assert account.last_sync_status == SyncStatus.IDLE

    def test_slots_efficiency(self) -> None:
        """Verify __slots__ prevents dynamic attributes and saves memory."""
        account = Account(identifier="user@example.com")
        with pytest.raises(AttributeError):
            account.__setattr__("undefined_custom_field", "unexpected")

    def test_default_timestamps_are_utc(self) -> None:
        before = datetime.now(UTC)
        account = Account(identifier="user@example.com")
        after = datetime.now(UTC)

        assert account.created_at.tzinfo == UTC
        assert account.updated_at.tzinfo == UTC
        assert before <= account.created_at <= after


@pytest.mark.unit
class TestAccountPasswordBlob:
    """Tests for the durable encrypted password blob on the Account entity."""

    def test_encrypted_password_blob_defaults_to_none(self) -> None:
        account = Account(identifier="user@example.com")
        assert account.encrypted_password_blob is None

    def test_encrypted_password_blob_preserves_ciphertext_bytes(self) -> None:
        ciphertext = b"\x00\x01\x02dpapi-ciphertext\xff\xfe"
        account = Account(identifier="user@example.com", encrypted_password_blob=ciphertext)

        assert account.encrypted_password_blob == ciphertext
        assert account.encrypted_password_blob is ciphertext
        assert account.encrypted_password_blob != b""

    def test_encrypted_password_blob_is_independent_from_token_blob(self) -> None:
        account = Account(
            identifier="user@example.com",
            encrypted_secret_blob=b"token-ciphertext",
            encrypted_password_blob=b"password-ciphertext",
        )

        assert account.encrypted_secret_blob == b"token-ciphertext"
        assert account.encrypted_password_blob == b"password-ciphertext"
        assert account.encrypted_secret_blob != account.encrypted_password_blob

    def test_slots_declare_both_credential_blobs(self) -> None:
        assert "encrypted_password_blob" in Account.__slots__
        assert "encrypted_secret_blob" in Account.__slots__

    def test_password_blob_can_be_cleared_without_affecting_token(self) -> None:
        account = Account(
            identifier="user@example.com",
            encrypted_secret_blob=b"token-ciphertext",
            encrypted_password_blob=b"password-ciphertext",
        )

        account.encrypted_password_blob = None

        assert account.encrypted_password_blob is None
        assert account.encrypted_secret_blob == b"token-ciphertext"

    def test_password_blob_does_not_leak_between_instances(self) -> None:
        first = Account(identifier="first@example.com", encrypted_password_blob=b"first-blob")
        second = Account(identifier="second@example.com")

        assert first.encrypted_password_blob == b"first-blob"
        assert second.encrypted_password_blob is None


@pytest.mark.unit
class TestAccountPasswordDTOs:
    """Tests for password-carrying input DTOs used by create, update, and bulk import."""

    def test_create_dto_accepts_password(self) -> None:
        dto = AccountCreateDTO(identifier="user@example.com", password="S3cret!Pass")

        assert dto.password == "S3cret!Pass"
        assert dto.identifier == "user@example.com"

    def test_create_dto_password_defaults_to_none(self) -> None:
        assert AccountCreateDTO(identifier="user@example.com").password is None

    def test_create_dto_accepts_initial_balance(self) -> None:
        dto = AccountCreateDTO(identifier="user@example.com", initial_balance=25.5)

        assert dto.initial_balance == 25.5

    def test_update_dto_accepts_password(self) -> None:
        dto = AccountUpdateDTO(password="Rotated!Pass", display_name="Player")

        assert dto.password == "Rotated!Pass"
        assert dto.display_name == "Player"

    def test_update_dto_password_defaults_to_unset(self) -> None:
        assert AccountUpdateDTO(display_name="Player").password is UNSET

    def test_batch_item_dto_exposes_all_import_fields(self) -> None:
        dto = AccountBatchItemDTO(
            identifier="bulk@example.com",
            password="Bulk!Pass",
            initial_balance=15.25,
            display_name="Bulk Player",
            note="Imported",
            tags="BULK",
        )

        assert dto.identifier == "bulk@example.com"
        assert dto.password == "Bulk!Pass"
        assert dto.initial_balance == 15.25
        assert dto.display_name == "Bulk Player"
        assert dto.note == "Imported"
        assert dto.tags == "BULK"

    def test_batch_item_dto_defaults(self) -> None:
        dto = AccountBatchItemDTO(identifier="bulk@example.com")

        assert dto.password is None
        assert dto.initial_balance is None
        assert dto.display_name is None
        assert dto.note is None
        assert dto.tags is None

    def test_batch_item_dto_is_immutable(self) -> None:
        dto = AccountBatchItemDTO(identifier="bulk@example.com", password="Bulk!Pass")

        with pytest.raises((AttributeError, TypeError)):
            dto.__setattr__("password", "Changed")

    def test_batch_item_dto_uses_slots(self) -> None:
        assert AccountBatchItemDTO.__slots__ == (
            "identifier",
            "password",
            "initial_balance",
            "received_at",
            "display_name",
            "note",
            "tags",
        )


@pytest.mark.unit
class TestSyncBatchEntity:
    """Tests for SyncBatch entity."""

    def test_sync_batch_defaults(self) -> None:
        batch = SyncBatch()
        assert batch.id is None
        assert batch.trigger_type == TriggerType.MANUAL_ALL
        assert batch.status == BatchStatus.RUNNING
        assert batch.total_accounts == 0
        assert batch.success_count == 0
        assert batch.failed_count == 0
        assert batch.cancelled_count == 0
        assert batch.finished_at is None
        assert batch.started_at.tzinfo == UTC


@pytest.mark.unit
class TestSyncAccountErrorEntity:
    """Tests for SyncAccountError entity."""

    def test_sync_error_creation(self) -> None:
        error = SyncAccountError(
            batch_id=1,
            account_id=42,
            error_code="RATE_LIMITED_429",
            error_message="Too many requests",
            raw_response_snippet='{"retry_after": 60}',
        )
        assert error.batch_id == 1
        assert error.account_id == 42
        assert error.error_code == "RATE_LIMITED_429"
        assert error.error_message == "Too many requests"
        assert error.occurred_at.tzinfo == UTC


@pytest.mark.unit
class TestAccountBalanceUpdateDTO:
    """Tests for AccountBalanceUpdateDTO immutability."""

    def test_dto_immutability(self) -> None:
        dto = AccountBalanceUpdateDTO(
            account_id=10,
            balance_amount=100.0,
            balance_currency="EUR",
            balance_updated_at=datetime.now(UTC),
            balance_source=BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
            last_sync_status=SyncStatus.SUCCESS,
        )
        assert dto.account_id == 10
        assert dto.balance_amount == 100.0
        with pytest.raises((AttributeError, TypeError)):
            dto.__setattr__("balance_amount", 200.0)


def _sample_list_item(account_id: int = 1) -> AccountListItemDTO:
    timestamp = datetime(2026, 10, 21, 12, 0, tzinfo=UTC)
    return AccountListItemDTO(
        id=account_id,
        identifier=f"player{account_id}@outlook.com",
        display_name=f"Player {account_id}",
        tags="VIP,US",
        auth_state=AuthState.AUTHENTICATED,
        balance_amount=125.5,
        balance_currency="USD",
        balance_updated_at=timestamp,
        last_sync_status=SyncStatus.SUCCESS,
        created_at=timestamp,
        updated_at=timestamp,
        has_password=True,
        has_token=True,
    )


@pytest.mark.unit
class TestUnsetSentinel:
    """Tests for the UNSET sentinel used by partial update DTOs."""

    def test_unset_is_a_unique_object(self) -> None:
        assert UNSET is not None
        assert UNSET is not False
        assert UNSET is not True

    def test_update_dto_uses_unset_for_all_default_fields(self) -> None:
        dto = AccountUpdateDTO()

        assert dto.display_name is UNSET
        assert dto.password is UNSET
        assert dto.note is UNSET
        assert dto.tags is UNSET

    def test_update_dto_preserves_explicit_none_for_clearing(self) -> None:
        dto = AccountUpdateDTO(display_name=None, password=None, note=None, tags=None)

        assert dto.display_name is None
        assert dto.password is None
        assert dto.note is None
        assert dto.tags is None

    def test_update_dto_accepts_partial_values(self) -> None:
        dto = AccountUpdateDTO(display_name="Renamed")

        assert dto.display_name == "Renamed"
        assert dto.password is UNSET
        assert dto.note is UNSET
        assert dto.tags is UNSET


@pytest.mark.unit
class TestAccountPageDTO:
    """Tests for the generic pagination envelope."""

    def test_page_dto_carries_pagination_metadata(self) -> None:
        item = _sample_list_item()
        page: AccountPageDTO[AccountListItemDTO] = AccountPageDTO(
            items=[item],
            total=37,
            offset=10,
            limit=5,
        )

        assert page.items == [item]
        assert page.total == 37
        assert page.offset == 10
        assert page.limit == 5

    def test_page_dto_supports_empty_items(self) -> None:
        page: AccountPageDTO[AccountListItemDTO] = AccountPageDTO(
            items=[],
            total=0,
            offset=0,
            limit=100,
        )

        assert page.items == []
        assert page.total == 0

    def test_page_dto_is_immutable(self) -> None:
        page: AccountPageDTO[AccountListItemDTO] = AccountPageDTO(
            items=[],
            total=0,
            offset=0,
            limit=100,
        )

        with pytest.raises((AttributeError, TypeError)):
            page.__setattr__("total", 1)


@pytest.mark.unit
class TestAccountListItemDTO:
    """Tests for the lightweight read model used by the virtualized table."""

    def test_projection_contains_display_fields(self) -> None:
        item = _sample_list_item(account_id=42)

        assert item.id == 42
        assert item.identifier == "player42@outlook.com"
        assert item.display_name == "Player 42"
        assert item.tags == "VIP,US"
        assert item.auth_state == AuthState.AUTHENTICATED
        assert item.balance_amount == 125.5
        assert item.balance_currency == "USD"
        assert item.last_sync_status == SyncStatus.SUCCESS
        assert item.has_password is True
        assert item.has_token is True

    def test_projection_excludes_credential_blobs(self) -> None:
        item = _sample_list_item()

        assert not hasattr(item, "encrypted_password_blob")
        assert not hasattr(item, "encrypted_secret_blob")
        assert not hasattr(item, "note")

    def test_projection_reports_missing_credentials(self) -> None:
        timestamp = datetime.now(UTC)
        item = AccountListItemDTO(
            id=7,
            identifier="nopassword@outlook.com",
            display_name=None,
            tags=None,
            auth_state=AuthState.NOT_AUTHENTICATED,
            balance_amount=None,
            balance_currency=None,
            balance_updated_at=None,
            last_sync_status=SyncStatus.IDLE,
            created_at=timestamp,
            updated_at=timestamp,
            has_password=False,
            has_token=False,
        )

        assert item.has_password is False
        assert item.has_token is False
        assert item.balance_amount is None

    def test_projection_serializes_with_asdict(self) -> None:
        payload = asdict(_sample_list_item(account_id=3))

        assert payload["id"] == 3
        assert payload["identifier"] == "player3@outlook.com"
        assert payload["auth_state"] == AuthState.AUTHENTICATED
        assert payload["last_sync_status"] == SyncStatus.SUCCESS
        assert "encrypted_password_blob" not in payload

    def test_projection_is_immutable(self) -> None:
        item = _sample_list_item()

        with pytest.raises((AttributeError, TypeError)):
            item.__setattr__("display_name", "Changed")

    def test_projection_computes_view_state(self) -> None:
        fresh_item = AccountListItemDTO(
            id=1,
            identifier="fresh@outlook.com",
            display_name="Fresh Player",
            tags=None,
            auth_state=AuthState.AUTHENTICATED,
            balance_amount=100.0,
            balance_currency="USD",
            balance_updated_at=datetime.now(UTC),
            last_sync_status=SyncStatus.SUCCESS,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            has_password=True,
            has_token=True,
        )
        assert fresh_item.view_state == ViewState.FRESH
        stale_item = _sample_list_item()
        assert stale_item.view_state == ViewState.STALE


@pytest.mark.unit
class TestAccountSortField:
    """Tests for the whitelisted sort enum."""

    def test_sort_field_values_match_database_columns(self) -> None:
        assert AccountSortField.ID.value == "id"
        assert AccountSortField.IDENTIFIER.value == "identifier"
        assert AccountSortField.DISPLAY_NAME.value == "display_name"
        assert AccountSortField.COUNTRY.value == "country"
        assert AccountSortField.BALANCE_AMOUNT.value == "balance_amount"
        assert AccountSortField.BALANCE_UPDATED_AT.value == "balance_updated_at"
        assert AccountSortField.LAST_SYNC_STATUS.value == "last_sync_status"
        assert AccountSortField.CREATED_AT.value == "created_at"
        assert AccountSortField.UPDATED_AT.value == "updated_at"

    def test_sort_field_is_string_enum(self) -> None:
        assert isinstance(AccountSortField.ID, str)
        assert str(AccountSortField.ID) == "id"
        assert len(set(AccountSortField)) == 11


@pytest.mark.unit
class TestAccountFilterDTO:
    """Tests for the extended account filter criteria."""

    def test_filter_defaults_to_unrestricted_query(self) -> None:
        dto = AccountFilterDTO()

        assert dto.search_query is None
        assert dto.sync_status is None
        assert dto.auth_state is None
        assert dto.tag is None
        assert dto.has_balance is None
        assert dto.balance_updated_before is None
        assert dto.balance_updated_after is None
        assert dto.country is None
        assert dto.display_name is None

    def test_filter_accepts_display_name(self) -> None:
        dto = AccountFilterDTO(display_name="Master Chief")
        assert dto.display_name == "Master Chief"

    def test_filter_accepts_balance_and_time_constraints(self) -> None:
        before = datetime(2026, 10, 20, tzinfo=UTC)
        after = datetime(2026, 10, 19, tzinfo=UTC)
        dto = AccountFilterDTO(
            has_balance=True,
            balance_updated_before=before,
            balance_updated_after=after,
        )

        assert dto.has_balance is True
        assert dto.balance_updated_before == before
        assert dto.balance_updated_after == after

    def test_filter_can_target_accounts_without_balance(self) -> None:
        dto = AccountFilterDTO(has_balance=False)

        assert dto.has_balance is False

    def test_filter_is_immutable(self) -> None:
        dto = AccountFilterDTO()

        with pytest.raises((AttributeError, TypeError)):
            dto.__setattr__("tag", "VIP")

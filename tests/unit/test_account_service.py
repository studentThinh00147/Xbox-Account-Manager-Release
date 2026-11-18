"""Unit tests for AccountService using an in-memory repository and spy secret store."""

import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

import xbox_manager.services.account_service as account_service_module
from xbox_manager.core.dto import (
    AccountBalanceUpdateDTO,
    AccountBatchItemDTO,
    AccountCreateDTO,
    AccountFilterDTO,
    AccountListItemDTO,
    AccountUpdateDTO,
    OrderTransactionDTO,
)
from xbox_manager.core.entities import Account, SyncAccountError, SyncBatch
from xbox_manager.core.exceptions import (
    AccountDuplicateError,
    AccountLimitExceededError,
    DecryptionError,
    InvalidIdentifierError,
    InvalidPasswordError,
    RecordNotFoundError,
    ValidationError,
)
from xbox_manager.core.protocols import AccountRepositoryProtocol, SecretStoreProtocol
from xbox_manager.core.value_objects import (
    AccountSortField,
    AuthState,
    BalanceSource,
    BatchStatus,
    ReconciliationResolutionReason,
    ReconciliationStatus,
    SyncStatus,
    TriggerType,
)
from xbox_manager.services.account_service import (
    MAX_ACCOUNT_LIMIT,
    MAX_PASSWORD_LENGTH,
    AccountService,
)


def _contains(value: str | None, needle: str) -> bool:
    return value is not None and needle in value.lower()


@pytest.mark.unit
class TestReconciliationResolutionFlow:
    def test_service_marks_account_resolved_when_required_fields_are_present(self) -> None:
        service = AccountService(InMemoryAccountRepository(), SecretStore())
        account = service.create_account(AccountCreateDTO(identifier="buyer@example.com"))
        account.reconciliation_status = ReconciliationStatus.DISPUTED_DIFF
        service.repository.update(account)

        resolved = service.resolve_reconciliation(
            account.id,
            reason=ReconciliationResolutionReason.SELLER_FRAUD,
            resolved_by="Nguyễn Văn A",
            note="Người bán đã hoàn tiền và xác nhận gian lận",
        )

        assert resolved.reconciliation_status == ReconciliationStatus.RESOLVED
        assert (
            resolved.reconciliation_resolution_reason == ReconciliationResolutionReason.SELLER_FRAUD
        )
        assert resolved.reconciliation_resolved_by == "Nguyễn Văn A"
        assert resolved.reconciliation_note == "Người bán đã hoàn tiền và xác nhận gian lận"

    def test_service_rejects_resolving_from_invalid_status_or_missing_fields(self) -> None:
        service = AccountService(InMemoryAccountRepository(), SecretStore())
        account = service.create_account(AccountCreateDTO(identifier="buyer2@example.com"))
        account.reconciliation_status = ReconciliationStatus.PENDING
        service.repository.update(account)

        with pytest.raises(ValidationError):
            service.resolve_reconciliation(
                account.id,
                reason=ReconciliationResolutionReason.SELLER_FRAUD,
                resolved_by="",
            )

        account.reconciliation_status = ReconciliationStatus.RESOLVED
        service.repository.update(account)

        with pytest.raises(ValidationError):
            service.resolve_reconciliation(
                account.id,
                reason=ReconciliationResolutionReason.OTHER,
                resolved_by="Nguyễn Văn B",
            )


def _to_list_item(account: Account) -> AccountListItemDTO:
    assert account.id is not None
    return AccountListItemDTO(
        id=account.id,
        identifier=account.identifier,
        display_name=account.display_name,
        tags=account.tags,
        auth_state=account.auth_state,
        balance_amount=account.balance_amount,
        balance_currency=account.balance_currency,
        balance_updated_at=account.balance_updated_at,
        last_sync_status=account.last_sync_status,
        created_at=account.created_at,
        updated_at=account.updated_at,
        has_password=account.encrypted_password_blob is not None,
        has_token=account.encrypted_secret_blob is not None,
    )


class SecretStore:
    def encrypt(self, plaintext: bytes) -> bytes:
        return b"enc:" + plaintext

    def decrypt(self, ciphertext: bytes) -> bytes:
        return ciphertext.removeprefix(b"enc:")

    def is_available(self) -> bool:
        return True


class InMemoryAccountRepository:
    """Deterministic AccountRepositoryProtocol fake backed by dictionaries."""

    def __init__(self) -> None:
        self._accounts: dict[int, Account] = {}
        self._batches: dict[int, SyncBatch] = {}
        self._errors: list[SyncAccountError] = []
        self._order_history: dict[int, dict[str, OrderTransactionDTO]] = {}
        self._next_account_id = 1
        self._next_batch_id = 1
        self.last_filter: AccountFilterDTO | None = None
        self.last_page_args: tuple[int, int, AccountSortField, bool] | None = None
        self.create_bulk_calls = 0
        self.update_password_blob_calls = 0

    def get_by_id(self, account_id: int) -> Account | None:
        stored = self._accounts.get(account_id)
        return replace(stored) if stored is not None else None

    def get_by_identifier(self, identifier: str) -> Account | None:
        normalized = identifier.strip().lower()
        for stored in self._accounts.values():
            if stored.identifier == normalized:
                return replace(stored)
        return None

    def list_all(self) -> list[Account]:
        return [replace(self._accounts[account_id]) for account_id in sorted(self._accounts)]

    def count_accounts(self) -> int:
        return len(self._accounts)

    def list_identifiers(self) -> list[str]:
        return sorted(account.identifier for account in self._accounts.values())

    def list_distinct_countries(self) -> list[tuple[str, int]]:
        counts: dict[str, int] = {}
        for account in self._accounts.values():
            if account.country is not None:
                counts[account.country] = counts.get(account.country, 0) + 1
        return sorted(counts.items(), key=lambda item: (-item[1], item[0]))

    def _apply_filters(self, filter_dto: AccountFilterDTO) -> list[Account]:
        results = self.list_all()

        if filter_dto.search_query and filter_dto.search_query.strip():
            query = filter_dto.search_query.strip().lower()
            results = [
                account
                for account in results
                if _contains(account.identifier, query)
                or _contains(account.display_name, query)
                or _contains(account.note, query)
            ]

        if filter_dto.sync_status is not None:
            results = [
                account for account in results if account.last_sync_status == filter_dto.sync_status
            ]

        if filter_dto.auth_state is not None:
            results = [
                account for account in results if account.auth_state == filter_dto.auth_state
            ]

        if filter_dto.display_name and filter_dto.display_name.strip():
            display_query = filter_dto.display_name.strip().lower()
            results = [
                account
                for account in results
                if account.display_name is not None
                and display_query in account.display_name.lower()
            ]

        if filter_dto.tag and filter_dto.tag.strip():
            tag = filter_dto.tag.strip().lower()
            results = [
                account
                for account in results
                if account.tags is not None
                and (tag in account.tags.lower() or account.tags.lower() == tag)
            ]

        if filter_dto.has_balance is not None:
            results = [
                account
                for account in results
                if (account.balance_amount is not None) is filter_dto.has_balance
            ]

        if filter_dto.balance_updated_before is not None:
            results = [
                account
                for account in results
                if account.balance_updated_at is not None
                and account.balance_updated_at < filter_dto.balance_updated_before
            ]

        if filter_dto.balance_updated_after is not None:
            results = [
                account
                for account in results
                if account.balance_updated_at is not None
                and account.balance_updated_at > filter_dto.balance_updated_after
            ]

        return results

    def count_and_filter(self, filter_dto: AccountFilterDTO) -> int:
        return len(self._apply_filters(filter_dto))

    def search_and_filter(
        self,
        filter_dto: AccountFilterDTO,
        offset: int = 0,
        limit: int = 1000,
    ) -> list[Account]:
        self.last_filter = filter_dto
        return self._apply_filters(filter_dto)[offset : offset + limit]

    def search_and_filter_rows(
        self,
        filter_dto: AccountFilterDTO,
        offset: int = 0,
        limit: int = 100,
        sort_field: AccountSortField = AccountSortField.ID,
        sort_desc: bool = False,
    ) -> list[AccountListItemDTO]:
        self.last_filter = filter_dto
        self.last_page_args = (offset, limit, sort_field, sort_desc)
        results = self._apply_filters(filter_dto)

        def sort_key(account: Account) -> tuple[bool, object]:
            assert account.id is not None
            if sort_field == AccountSortField.IDENTIFIER:
                return (False, account.identifier)
            if sort_field == AccountSortField.DISPLAY_NAME:
                return (account.display_name is None, account.display_name or "")
            if sort_field == AccountSortField.BALANCE_AMOUNT:
                return (account.balance_amount is None, account.balance_amount or 0.0)
            if sort_field == AccountSortField.BALANCE_UPDATED_AT:
                timestamp = account.balance_updated_at or datetime.min.replace(tzinfo=UTC)
                return (account.balance_updated_at is None, timestamp)
            if sort_field == AccountSortField.LAST_SYNC_STATUS:
                return (False, account.last_sync_status.value)
            if sort_field == AccountSortField.CREATED_AT:
                return (False, account.created_at)
            if sort_field == AccountSortField.UPDATED_AT:
                return (False, account.updated_at)
            return (False, account.id)

        results.sort(key=sort_key, reverse=sort_desc)
        return [_to_list_item(account) for account in results[offset : offset + limit]]

    def exists_by_identifier(self, identifier: str, exclude_id: int | None = None) -> bool:
        normalized = identifier.strip().lower()
        return any(
            stored.identifier == normalized and stored.id != exclude_id
            for stored in self._accounts.values()
        )

    def create(self, account: Account) -> Account:
        if self.exists_by_identifier(account.identifier):
            raise AccountDuplicateError(
                f"Account with identifier '{account.identifier}' already exists."
            )
        stored = replace(account)
        stored.id = self._next_account_id
        self._next_account_id += 1
        self._accounts[stored.id] = stored
        return replace(stored)

    def resolve_reconciliation(
        self,
        account_id: int,
        reconciliation_status: str,
        reason: str | None,
        resolved_by: str | None,
        resolved_at: datetime | None,
        note: str | None,
    ) -> Account | None:
        stored = self._accounts.get(account_id)
        if stored is None:
            return None
        stored.reconciliation_status = ReconciliationStatus(reconciliation_status)
        stored.reconciliation_resolution_reason = (
            ReconciliationResolutionReason(reason) if reason is not None else None
        )
        stored.reconciliation_resolved_by = resolved_by.strip() if resolved_by else None
        stored.reconciliation_resolved_at = resolved_at
        stored.reconciliation_note = note.strip() if note is not None else None
        return replace(stored)

    def create_bulk(self, accounts: list[Account]) -> int:
        self.create_bulk_calls += 1
        inserted = 0
        for account in accounts:
            try:
                self.create(account)
                inserted += 1
            except AccountDuplicateError:
                continue
        return inserted

    def create_bulk_ignore_duplicates(self, accounts: list[Account]) -> tuple[int, int]:
        self.create_bulk_calls += 1
        inserted = 0
        for account in accounts:
            try:
                self.create(account)
                inserted += 1
            except AccountDuplicateError:
                continue
        return inserted, len(accounts) - inserted

    def update(self, account: Account) -> Account:
        if account.id is None or account.id not in self._accounts:
            raise RecordNotFoundError(f"Account with id {account.id} not found.")
        self._accounts[account.id] = replace(account)
        return replace(account)

    def update_many(self, accounts: list[Account]) -> None:
        for account in accounts:
            self.update(account)

    def update_profile(
        self,
        account_id: int,
        display_name: str | None,
        note: str | None,
        tags: str | None,
    ) -> bool:
        stored = self._accounts.get(account_id)
        if stored is None:
            return False
        stored.display_name = display_name
        stored.note = note
        stored.tags = tags
        return True

    def update_auth_credentials(
        self,
        account_id: int,
        encrypted_secret_blob: bytes | None,
        auth_state: AuthState,
    ) -> None:
        stored = self._accounts.get(account_id)
        if stored is None:
            raise RecordNotFoundError(f"Account with id {account_id} not found.")
        stored.encrypted_secret_blob = encrypted_secret_blob
        stored.auth_state = auth_state

    def clear_auth_credentials(self, account_id: int) -> None:
        self.update_auth_credentials(account_id, None, AuthState.NOT_AUTHENTICATED)

    def clear_password_blob(self, account_id: int) -> bool:
        stored = self._accounts.get(account_id)
        if stored is None:
            return False
        stored.encrypted_password_blob = None
        return True

    def update_password_blob(self, account_id: int, encrypted_password_blob: bytes | None) -> None:
        self.update_password_blob_calls += 1
        stored = self._accounts.get(account_id)
        if stored is None:
            raise RecordNotFoundError(f"Account with id {account_id} not found.")
        stored.encrypted_password_blob = encrypted_password_blob

    def delete(self, account_id: int) -> bool:
        return self._accounts.pop(account_id, None) is not None

    def delete_by_identifier(self, identifier: str) -> bool:
        normalized = identifier.strip().lower()
        for account_id, stored in list(self._accounts.items()):
            if stored.identifier == normalized:
                del self._accounts[account_id]
                return True
        return False

    def delete_bulk(self, account_ids: list[int]) -> int:
        deleted = 0
        for account_id in account_ids:
            if self._accounts.pop(account_id, None) is not None:
                deleted += 1
        return deleted

    def update_balance_and_status(
        self,
        account_id: int,
        amount: float | None,
        currency: str | None,
        updated_at: datetime | None,
        source: BalanceSource | None,
        status: SyncStatus,
        country: str | None = None,
        display_name: str | None = None,
    ) -> None:
        stored = self._accounts.get(account_id)
        if stored is None:
            raise RecordNotFoundError(f"Account with id {account_id} not found.")
        stored.balance_amount = amount
        stored.balance_currency = currency.upper() if currency else None
        stored.balance_updated_at = updated_at
        stored.balance_source = source
        stored.last_sync_status = status
        if country is not None:
            stored.country = country.upper()
        if display_name is not None:
            stored.display_name = display_name

    def batch_update_balances(self, updates: list[AccountBalanceUpdateDTO]) -> None:
        for update in updates:
            self.update_balance_and_status(
                account_id=update.account_id,
                amount=update.balance_amount,
                currency=update.balance_currency,
                updated_at=update.balance_updated_at,
                source=update.balance_source,
                status=update.last_sync_status,
            )

    def save_order_history(self, account_id: int, orders: list[OrderTransactionDTO]) -> int:
        stored_orders = self._order_history.setdefault(account_id, {})
        created = 0
        for order in orders:
            if order.order_id not in stored_orders:
                created += 1
            stored_orders[order.order_id] = replace(order)
        return created

    def get_order_history(self, account_id: int) -> list[OrderTransactionDTO]:
        stored_orders = self._order_history.get(account_id, {})
        return sorted(
            (replace(order) for order in stored_orders.values()),
            key=lambda order: order.ordered_date,
            reverse=True,
        )

    def create_sync_batch(self, batch: SyncBatch) -> SyncBatch:
        stored = replace(batch)
        stored.id = self._next_batch_id
        self._next_batch_id += 1
        self._batches[stored.id] = stored
        return replace(stored)

    def update_sync_batch(self, batch: SyncBatch) -> None:
        if batch.id is None or batch.id not in self._batches:
            raise RecordNotFoundError(f"Sync batch with id {batch.id} not found.")
        self._batches[batch.id] = replace(batch)

    def get_sync_batch(self, batch_id: int) -> SyncBatch | None:
        stored = self._batches.get(batch_id)
        return replace(stored) if stored is not None else None

    def list_sync_batches(self, limit: int = 50) -> list[SyncBatch]:
        ordered = sorted(
            self._batches.values(),
            key=lambda batch: batch.started_at,
            reverse=True,
        )
        return [replace(batch) for batch in ordered[:limit]]

    def record_sync_error(self, error: SyncAccountError) -> None:
        self._errors.append(replace(error))

    def record_sync_errors_bulk(self, errors: list[SyncAccountError]) -> None:
        for error in errors:
            self.record_sync_error(error)

    def get_recent_errors(self, batch_id: int) -> list[SyncAccountError]:
        return [replace(error) for error in self._errors if error.batch_id == batch_id]

    def prune_old_batches(self, days: int = 60) -> int:
        cutoff = datetime.now(UTC) - timedelta(days=days)
        stale_ids = {
            batch_id for batch_id, batch in self._batches.items() if batch.started_at < cutoff
        }
        for batch_id in stale_ids:
            del self._batches[batch_id]
        self._errors = [error for error in self._errors if error.batch_id not in stale_ids]
        return len(stale_ids)


class SpySecretStore:
    """SecretStoreProtocol spy that records plaintext payloads and XOR-encrypts bytes."""

    _KEY = 0x5A

    def __init__(self) -> None:
        self.encrypted_payloads: list[bytes] = []

    def encrypt(self, plaintext: bytes) -> bytes:
        self.encrypted_payloads.append(plaintext)
        return bytes(byte ^ self._KEY for byte in plaintext)

    def decrypt(self, ciphertext: bytes) -> bytes:
        if not ciphertext:
            raise DecryptionError("Ciphertext must not be empty.")
        return bytes(byte ^ self._KEY for byte in ciphertext)

    def is_available(self) -> bool:
        return True


@pytest.fixture
def repository() -> InMemoryAccountRepository:
    return InMemoryAccountRepository()


@pytest.fixture
def secret_store() -> SpySecretStore:
    return SpySecretStore()


@pytest.fixture
def service(repository: InMemoryAccountRepository, secret_store: SpySecretStore) -> AccountService:
    return AccountService(repository=repository, secret_store=secret_store)


@pytest.mark.unit
class TestAccountService:
    """Verify account use cases, validation rules, and credential orchestration."""

    def test_create_account_success(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
        secret_store: SpySecretStore,
    ) -> None:
        assert isinstance(repository, AccountRepositoryProtocol)
        assert isinstance(secret_store, SecretStoreProtocol)

        dto = AccountCreateDTO(
            identifier="  Gamer.One@Outlook.COM  ",
            display_name="Master Chief",
            note="Primary account",
            tags="VIP,US",
        )

        created = service.create_account(dto)

        assert created.id is not None
        assert created.identifier == "gamer.one@outlook.com"
        assert created.display_name == "Master Chief"
        assert created.note == "Primary account"
        assert created.tags == "VIP,US"
        assert created.balance_amount is None
        assert created.balance_currency is None
        assert created.balance_updated_at is None
        assert created.auth_state == AuthState.NOT_AUTHENTICATED
        assert created.encrypted_secret_blob is None
        assert created.last_sync_status == SyncStatus.IDLE

        persisted = repository.get_by_id(created.id)
        assert persisted is not None
        assert persisted.identifier == "gamer.one@outlook.com"
        assert secret_store.encrypted_payloads == []

    @pytest.mark.parametrize("identifier", ["", "   ", "\t\n", "missing-at-sign"])
    def test_create_account_empty_identifier_raises_validation_error(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
        identifier: str,
    ) -> None:
        with pytest.raises(ValidationError):
            service.create_account(AccountCreateDTO(identifier=identifier))
        assert repository.list_all() == []

    def test_create_account_empty_identifier_raises_invalid_identifier_error(
        self, service: AccountService
    ) -> None:
        with pytest.raises(InvalidIdentifierError):
            service.create_account(AccountCreateDTO(identifier="   "))

    def test_create_account_duplicate_identifier_raises_duplicate_error(
        self, service: AccountService
    ) -> None:
        service.create_account(AccountCreateDTO(identifier="user@outlook.com"))

        with pytest.raises(AccountDuplicateError):
            service.create_account(AccountCreateDTO(identifier="USER@outlook.com"))

        with pytest.raises(AccountDuplicateError):
            service.create_account(AccountCreateDTO(identifier="  user@OUTLOOK.com  "))

    def test_max_account_limit_is_raised_to_fifty_thousand(self) -> None:
        assert MAX_ACCOUNT_LIMIT == 50_000

    def test_create_account_limit_exceeded_raises_error(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(account_service_module, "MAX_ACCOUNT_LIMIT", 2)
        service.create_account(AccountCreateDTO(identifier="bulk.user1@outlook.com"))
        service.create_account(AccountCreateDTO(identifier="bulk.user2@outlook.com"))

        with pytest.raises(AccountLimitExceededError):
            service.create_account(AccountCreateDTO(identifier="one.too.many@outlook.com"))

        assert len(repository.list_all()) == 2

    def test_create_account_allowed_below_limit(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(account_service_module, "MAX_ACCOUNT_LIMIT", 2)
        service.create_account(AccountCreateDTO(identifier="bulk.user1@outlook.com"))

        created = service.create_account(AccountCreateDTO(identifier="last.slot@outlook.com"))

        assert created.id is not None
        assert len(repository.list_all()) == 2

    @pytest.mark.parametrize(
        ("display_name", "note", "tags"),
        [
            ("x" * 256, None, None),
            (None, "x" * 5001, None),
            (None, None, "x" * 1001),
        ],
    )
    def test_create_account_rejects_oversized_fields(
        self,
        service: AccountService,
        display_name: str | None,
        note: str | None,
        tags: str | None,
    ) -> None:
        dto = AccountCreateDTO(
            identifier="oversized@outlook.com",
            display_name=display_name,
            note=note,
            tags=tags,
        )
        with pytest.raises(ValidationError):
            service.create_account(dto)

    def test_create_account_rejects_oversized_identifier(self, service: AccountService) -> None:
        identifier = f"{'a' * 250}@outlook.com"
        with pytest.raises(InvalidIdentifierError):
            service.create_account(AccountCreateDTO(identifier=identifier))

    def test_get_account_found_and_not_found(self, service: AccountService) -> None:
        created = service.create_account(AccountCreateDTO(identifier="lookup@outlook.com"))
        assert created.id is not None

        found = service.get_account(created.id)
        assert found.id == created.id
        assert found.identifier == "lookup@outlook.com"

        with pytest.raises(RecordNotFoundError):
            service.get_account(999_999)

    def test_get_by_identifier_normalizes_input(self, service: AccountService) -> None:
        service.create_account(AccountCreateDTO(identifier="normalize@outlook.com"))

        found = service.get_by_identifier("  NORMALIZE@Outlook.com  ")
        assert found is not None
        assert found.identifier == "normalize@outlook.com"

        assert service.get_by_identifier("unknown@outlook.com") is None

    def test_list_accounts_returns_all_in_order(
        self, service: AccountService, repository: InMemoryAccountRepository
    ) -> None:
        assert repository.list_all() == []

        first = service.create_account(AccountCreateDTO(identifier="first@outlook.com"))
        second = service.create_account(AccountCreateDTO(identifier="second@outlook.com"))

        accounts = repository.list_all()
        assert [account.id for account in accounts] == [first.id, second.id]

    def test_update_account_info_only_modifies_user_fields(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(
                identifier="update.me@outlook.com",
                display_name="Old Name",
                note="Old note",
                tags="OLD",
            )
        )
        assert created.id is not None

        stored = repository.get_by_id(created.id)
        assert stored is not None
        stored.auth_state = AuthState.AUTHENTICATED
        stored.encrypted_secret_blob = b"encrypted-token"
        stored.balance_amount = 42.75
        stored.balance_currency = "USD"
        stored.balance_updated_at = datetime.now(UTC)
        stored.balance_source = BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API
        stored.last_sync_status = SyncStatus.SUCCESS
        repository.update(stored)

        updated = service.update_account_info(
            created.id,
            AccountUpdateDTO(display_name="New Name", note="New note", tags="NEW,US"),
        )

        assert updated.id == created.id
        assert updated.display_name == "New Name"
        assert updated.note == "New note"
        assert updated.tags == "NEW,US"
        assert updated.auth_state == AuthState.AUTHENTICATED
        assert updated.encrypted_secret_blob == b"encrypted-token"
        assert updated.balance_amount == 42.75
        assert updated.balance_currency == "USD"
        assert updated.balance_source == BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API
        assert updated.last_sync_status == SyncStatus.SUCCESS

        persisted = repository.get_by_id(created.id)
        assert persisted is not None
        assert persisted.display_name == "New Name"
        assert persisted.balance_amount == 42.75
        assert persisted.auth_state == AuthState.AUTHENTICATED

    def test_update_account_info_received_at_is_persisted(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        created = service.create_account(AccountCreateDTO(identifier="received@outlook.com"))
        assert created.id is not None

        received_at = datetime(2026, 11, 1, 9, 30, tzinfo=UTC)
        updated = service.update_account_info(
            created.id,
            AccountUpdateDTO(received_at=received_at),
        )

        assert updated.received_at == received_at
        persisted = repository.get_by_id(created.id)
        assert persisted is not None
        assert persisted.received_at == received_at

    def test_update_account_info_not_found_raises(self, service: AccountService) -> None:
        with pytest.raises(RecordNotFoundError):
            service.update_account_info(404, AccountUpdateDTO(display_name="Ghost"))

    def test_delete_account_success_and_not_found(
        self, service: AccountService, repository: InMemoryAccountRepository
    ) -> None:
        created = service.create_account(AccountCreateDTO(identifier="delete.me@outlook.com"))
        assert created.id is not None

        assert service.delete_account(created.id) is True
        assert repository.get_by_id(created.id) is None

        with pytest.raises(RecordNotFoundError):
            service.delete_account(created.id)

    def test_delete_accounts_bulk(
        self, service: AccountService, repository: InMemoryAccountRepository
    ) -> None:
        first = service.create_account(AccountCreateDTO(identifier="bulk1@outlook.com"))
        second = service.create_account(AccountCreateDTO(identifier="bulk2@outlook.com"))
        third = service.create_account(AccountCreateDTO(identifier="bulk3@outlook.com"))
        assert first.id is not None and second.id is not None and third.id is not None

        assert service.delete_accounts_bulk([]) == 0
        assert service.delete_accounts_bulk([first.id, second.id]) == 2
        assert repository.get_by_id(first.id) is None
        assert repository.get_by_id(second.id) is None
        assert repository.get_by_id(third.id) is not None

    def test_delete_accounts_bulk_deduplicates_and_ignores_invalid_ids(
        self, service: AccountService, repository: InMemoryAccountRepository
    ) -> None:
        first = service.create_account(AccountCreateDTO(identifier="dedupe1@outlook.com"))
        second = service.create_account(AccountCreateDTO(identifier="dedupe2@outlook.com"))
        assert first.id is not None and second.id is not None

        deleted = service.delete_accounts_bulk([first.id, first.id, 0, -5, 999_999])

        assert deleted == 1
        assert repository.get_by_id(first.id) is None
        assert repository.get_by_id(second.id) is not None
        assert service.delete_accounts_bulk([0, -1]) == 0

    def test_update_and_clear_auth_credentials(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
        secret_store: SpySecretStore,
    ) -> None:
        created = service.create_account(AccountCreateDTO(identifier="auth@outlook.com"))
        assert created.id is not None
        token = b"refresh-token-secret-123"

        authenticated = service.update_auth_credentials(created.id, token)

        assert authenticated.auth_state == AuthState.AUTHENTICATED
        assert authenticated.encrypted_secret_blob is not None
        assert authenticated.encrypted_secret_blob != token
        assert token not in authenticated.encrypted_secret_blob
        assert secret_store.encrypted_payloads == [token]
        assert secret_store.decrypt(authenticated.encrypted_secret_blob) == token

        persisted = repository.get_by_id(created.id)
        assert persisted is not None
        assert persisted.auth_state == AuthState.AUTHENTICATED
        assert persisted.encrypted_secret_blob == authenticated.encrypted_secret_blob

        cleared = service.clear_auth_credentials(created.id)

        assert cleared.auth_state == AuthState.NOT_AUTHENTICATED
        assert cleared.encrypted_secret_blob is None

        refetched = repository.get_by_id(created.id)
        assert refetched is not None
        assert refetched.auth_state == AuthState.NOT_AUTHENTICATED
        assert refetched.encrypted_secret_blob is None

    def test_auth_credentials_validation_and_missing_account(self, service: AccountService) -> None:
        created = service.create_account(AccountCreateDTO(identifier="auth.guard@outlook.com"))
        assert created.id is not None

        with pytest.raises(ValidationError):
            service.update_auth_credentials(created.id, b"")

        with pytest.raises(RecordNotFoundError):
            service.update_auth_credentials(999_999, b"token")

        with pytest.raises(RecordNotFoundError):
            service.clear_auth_credentials(999_999)

    def test_search_accounts_with_various_filters(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        alpha = service.create_account(
            AccountCreateDTO(
                identifier="alpha.gamer@outlook.com",
                display_name="Alpha Gamer",
                note="Main profile",
                tags="VIP,US",
            )
        )
        beta = service.create_account(
            AccountCreateDTO(
                identifier="beta.gamer@outlook.com",
                display_name="Beta Gamer",
                note="Secondary profile",
                tags="EU",
            )
        )
        gamma = service.create_account(
            AccountCreateDTO(
                identifier="gamma@outlook.com",
                display_name="Gamma",
                note="Alpha family sharing",
                tags="FAMILY",
            )
        )
        assert alpha.id is not None and beta.id is not None and gamma.id is not None

        alpha_record = repository.get_by_id(alpha.id)
        beta_record = repository.get_by_id(beta.id)
        assert alpha_record is not None and beta_record is not None
        alpha_record.last_sync_status = SyncStatus.SUCCESS
        alpha_record.auth_state = AuthState.AUTHENTICATED
        beta_record.last_sync_status = SyncStatus.FAILED
        beta_record.auth_state = AuthState.NEEDS_REAUTH
        repository.update(alpha_record)
        repository.update(beta_record)

        assert [account.identifier for account in repository.list_all()] == [
            "alpha.gamer@outlook.com",
            "beta.gamer@outlook.com",
            "gamma@outlook.com",
        ]

        query_result = repository.search_and_filter(AccountFilterDTO(search_query="alpha"))
        assert [account.id for account in query_result] == [alpha.id, gamma.id]
        assert repository.last_filter == AccountFilterDTO(search_query="alpha")

        sync_result = repository.search_and_filter(AccountFilterDTO(sync_status=SyncStatus.FAILED))
        assert [account.id for account in sync_result] == [beta.id]

        auth_result = repository.search_and_filter(
            AccountFilterDTO(auth_state=AuthState.NEEDS_REAUTH)
        )
        assert [account.id for account in auth_result] == [beta.id]

        tag_result = repository.search_and_filter(AccountFilterDTO(tag="VIP"))
        assert [account.id for account in tag_result] == [alpha.id]

        combined_result = repository.search_and_filter(
            AccountFilterDTO(
                search_query="gamer",
                sync_status=SyncStatus.SUCCESS,
                auth_state=AuthState.AUTHENTICATED,
                tag="VIP",
            )
        )
        assert [account.id for account in combined_result] == [alpha.id]

        assert repository.search_and_filter(AccountFilterDTO()) == repository.list_all()
        assert repository.search_and_filter(AccountFilterDTO(search_query="   ")) == (
            repository.list_all()
        )
        assert repository.search_and_filter(AccountFilterDTO(search_query="no-match")) == []

    def test_search_accounts_page_returns_total_and_items(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        first = service.create_account(AccountCreateDTO(identifier="page1@outlook.com"))
        second = service.create_account(AccountCreateDTO(identifier="page2@outlook.com"))
        third = service.create_account(AccountCreateDTO(identifier="page3@outlook.com"))
        assert first.id is not None and second.id is not None and third.id is not None

        page = service.search_accounts_page(AccountFilterDTO(), offset=1, limit=1)

        assert page.total == 3
        assert page.offset == 1
        assert page.limit == 1
        assert len(page.items) == 1
        assert page.items[0].id == second.id
        assert isinstance(page.items[0], AccountListItemDTO)
        assert repository.last_page_args == (1, 1, AccountSortField.ID, False)

    def test_search_accounts_page_clamps_offset_and_limit(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        for index in range(3):
            service.create_account(AccountCreateDTO(identifier=f"clamp{index}@outlook.com"))

        first_page = service.search_accounts_page(AccountFilterDTO(), offset=-20, limit=0)

        assert first_page.offset == 0
        assert first_page.limit == 1
        assert len(first_page.items) == 1
        assert repository.last_page_args == (0, 1, AccountSortField.ID, False)

        second_page = service.search_accounts_page(AccountFilterDTO(), offset=1, limit=5000)

        assert second_page.offset == 1
        assert second_page.limit == 1000
        assert len(second_page.items) == 2
        assert repository.last_page_args == (1, 1000, AccountSortField.ID, False)

    def test_search_accounts_page_applies_sorting(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        first = service.create_account(AccountCreateDTO(identifier="sort1@outlook.com"))
        second = service.create_account(AccountCreateDTO(identifier="sort2@outlook.com"))
        third = service.create_account(AccountCreateDTO(identifier="sort3@outlook.com"))
        assert first.id is not None and second.id is not None and third.id is not None
        repository.update_balance_and_status(
            first.id,
            10.0,
            "USD",
            datetime.now(UTC),
            BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
            SyncStatus.SUCCESS,
        )
        repository.update_balance_and_status(
            second.id,
            30.0,
            "USD",
            datetime.now(UTC),
            BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
            SyncStatus.SUCCESS,
        )
        repository.update_balance_and_status(
            third.id,
            20.0,
            "USD",
            datetime.now(UTC),
            BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
            SyncStatus.SUCCESS,
        )

        page = service.search_accounts_page(
            AccountFilterDTO(),
            sort_field=AccountSortField.BALANCE_AMOUNT,
            sort_desc=True,
        )

        assert [item.id for item in page.items] == [second.id, third.id, first.id]
        assert [item.balance_amount for item in page.items] == [30.0, 20.0, 10.0]
        assert repository.last_page_args == (0, 100, AccountSortField.BALANCE_AMOUNT, True)

    def test_search_accounts_page_returns_lightweight_items(
        self,
        service: AccountService,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(
                identifier="lightweight@outlook.com",
                password="Secret!123",
                display_name="Lightweight",
            )
        )
        assert created.id is not None
        service.update_auth_credentials(created.id, b"session-token")

        page = service.search_accounts_page(AccountFilterDTO(), limit=10)

        assert len(page.items) == 1
        item = page.items[0]
        assert item.identifier == "lightweight@outlook.com"
        assert item.display_name == "Lightweight"
        assert item.has_password is True
        assert item.has_token is True
        assert not hasattr(item, "encrypted_password_blob")
        assert not hasattr(item, "encrypted_secret_blob")

    def test_search_accounts_page_supports_extended_filters(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        with_balance = service.create_account(
            AccountCreateDTO(identifier="with.balance@outlook.com")
        )
        without_balance = service.create_account(
            AccountCreateDTO(identifier="without.balance@outlook.com")
        )
        assert with_balance.id is not None and without_balance.id is not None
        repository.update_balance_and_status(
            with_balance.id,
            15.0,
            "USD",
            datetime.now(UTC),
            BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
            SyncStatus.SUCCESS,
        )

        missing_page = service.search_accounts_page(AccountFilterDTO(has_balance=False))

        assert missing_page.total == 1
        assert [item.id for item in missing_page.items] == [without_balance.id]

        present_page = service.search_accounts_page(AccountFilterDTO(has_balance=True))

        assert present_page.total == 1
        assert [item.id for item in present_page.items] == [with_balance.id]

    def test_count_accounts_returns_filtered_totals(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        first = service.create_account(AccountCreateDTO(identifier="count1@outlook.com"))
        service.create_account(AccountCreateDTO(identifier="count2@outlook.com"))
        assert first.id is not None
        repository.update_balance_and_status(
            first.id,
            12.5,
            "USD",
            datetime.now(UTC),
            BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
            SyncStatus.SUCCESS,
        )

        assert service.count_accounts() == 2
        assert service.count_accounts(AccountFilterDTO()) == 2
        assert service.count_accounts(AccountFilterDTO(has_balance=True)) == 1
        assert service.count_accounts(AccountFilterDTO(has_balance=False)) == 1
        assert service.count_accounts(AccountFilterDTO(sync_status=SyncStatus.FAILED)) == 0

    def test_clear_account_password_only_clears_password(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(identifier="clear.password@outlook.com", password="KeepToken!1")
        )
        assert created.id is not None
        authenticated = service.update_auth_credentials(created.id, b"session-token")
        token_blob = authenticated.encrypted_secret_blob
        assert token_blob is not None

        cleared = service.clear_account_password(created.id)

        assert cleared.encrypted_password_blob is None
        assert cleared.encrypted_secret_blob == token_blob
        assert cleared.auth_state == AuthState.AUTHENTICATED
        assert service.get_account_password(created.id) is None

        persisted = repository.get_by_id(created.id)
        assert persisted is not None
        assert persisted.encrypted_password_blob is None
        assert persisted.encrypted_secret_blob == token_blob

    def test_clear_account_password_missing_account_raises(self, service: AccountService) -> None:
        with pytest.raises(RecordNotFoundError):
            service.clear_account_password(999_999)

    def test_update_account_info_preserves_unset_fields(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(
                identifier="unset.fields@outlook.com",
                password="Original!1",
                display_name="Original Name",
                note="Original note",
                tags="ORIGINAL",
            )
        )
        assert created.id is not None
        repository.update_balance_and_status(
            created.id,
            50.0,
            "USD",
            datetime.now(UTC),
            BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
            SyncStatus.SUCCESS,
        )

        updated = service.update_account_info(
            created.id,
            AccountUpdateDTO(display_name="Renamed"),
        )

        assert updated.display_name == "Renamed"
        assert updated.note == "Original note"
        assert updated.tags == "ORIGINAL"
        assert updated.balance_amount == 50.0
        assert updated.balance_currency == "USD"
        assert updated.last_sync_status == SyncStatus.SUCCESS
        assert service.get_account_password(created.id) == "Original!1"

    def test_update_account_info_explicit_none_clears_fields(
        self,
        service: AccountService,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(
                identifier="clear.fields@outlook.com",
                display_name="Keep Name",
                note="Remove note",
                tags="REMOVE",
            )
        )
        assert created.id is not None

        updated = service.update_account_info(
            created.id,
            AccountUpdateDTO(note=None, tags=None),
        )

        assert updated.display_name == "Keep Name"
        assert updated.note is None
        assert updated.tags is None

    def test_update_account_info_unset_password_preserves_existing(
        self,
        service: AccountService,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(identifier="unset.password@outlook.com", password="Original!1")
        )
        assert created.id is not None

        updated = service.update_account_info(
            created.id,
            AccountUpdateDTO(display_name="Only Name"),
        )

        assert updated.display_name == "Only Name"
        assert service.get_account_password(created.id) == "Original!1"

    def test_update_account_info_explicit_none_password_clears_existing(
        self,
        service: AccountService,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(identifier="none.password@outlook.com", password="Original!1")
        )
        assert created.id is not None

        updated = service.update_account_info(
            created.id,
            AccountUpdateDTO(password=None),
        )

        assert updated.encrypted_password_blob is None
        assert service.get_account_password(created.id) is None

    def test_repository_sync_protocol_methods_remain_consistent(
        self, repository: InMemoryAccountRepository, service: AccountService
    ) -> None:
        created = service.create_account(AccountCreateDTO(identifier="batch@outlook.com"))
        assert created.id is not None

        batch = repository.create_sync_batch(SyncBatch(trigger_type=TriggerType.MANUAL_SINGLE))
        assert batch.id is not None

        batch.status = BatchStatus.COMPLETED
        batch.finished_at = datetime.now(UTC)
        batch.success_count = 1
        repository.update_sync_batch(batch)

        fetched = repository.get_sync_batch(batch.id)
        assert fetched is not None
        assert fetched.status == BatchStatus.COMPLETED

        repository.record_sync_errors_bulk(
            [
                SyncAccountError(
                    batch_id=batch.id,
                    account_id=created.id,
                    error_code="ERR_1",
                    error_message="First failure",
                ),
                SyncAccountError(
                    batch_id=batch.id,
                    account_id=created.id,
                    error_code="ERR_2",
                    error_message="Second failure",
                ),
            ]
        )
        assert len(repository.get_recent_errors(batch.id)) == 2
        assert [existing.id for existing in repository.list_sync_batches()] == [batch.id]

        repository.batch_update_balances(
            [
                AccountBalanceUpdateDTO(
                    account_id=created.id,
                    balance_amount=10.0,
                    balance_currency="usd",
                    balance_updated_at=datetime.now(UTC),
                    balance_source=BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API,
                    last_sync_status=SyncStatus.SUCCESS,
                )
            ]
        )
        refreshed = repository.get_by_id(created.id)
        assert refreshed is not None
        assert refreshed.balance_amount == 10.0
        assert refreshed.balance_currency == "USD"

        assert repository.prune_old_batches(days=60) == 0


def _account_id(account: Account) -> int:
    assert account.id is not None
    return account.id


@pytest.mark.unit
class TestAccountPasswordUseCases:
    """Verify password encryption, rotation, JIT decryption, and bulk import."""

    def test_create_account_encrypts_password_before_persistence(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
        secret_store: SpySecretStore,
    ) -> None:
        password = "S3cret!Pass"

        created = service.create_account(
            AccountCreateDTO(identifier="password.user@outlook.com", password=password)
        )
        account_id = _account_id(created)

        assert secret_store.encrypted_payloads == [password.encode("utf-8")]
        assert created.encrypted_password_blob is not None
        assert created.encrypted_password_blob != password.encode("utf-8")
        assert password.encode("utf-8") not in created.encrypted_password_blob
        assert secret_store.decrypt(created.encrypted_password_blob) == password.encode("utf-8")

        persisted = repository.get_by_id(account_id)
        assert persisted is not None
        assert persisted.encrypted_password_blob == created.encrypted_password_blob
        assert service.get_account_password(account_id) == password

    def test_create_account_without_password_leaves_blob_none(
        self,
        service: AccountService,
        secret_store: SpySecretStore,
    ) -> None:
        created = service.create_account(AccountCreateDTO(identifier="no.password@outlook.com"))

        assert created.encrypted_password_blob is None
        assert secret_store.encrypted_payloads == []
        assert service.get_account_password(_account_id(created)) is None

    @pytest.mark.parametrize("password", ["", "   ", "\t\n"])
    def test_create_account_rejects_blank_password(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
        secret_store: SpySecretStore,
        password: str,
    ) -> None:
        with pytest.raises(InvalidPasswordError):
            service.create_account(
                AccountCreateDTO(identifier="blank.password@outlook.com", password=password)
            )

        assert repository.list_all() == []
        assert secret_store.encrypted_payloads == []

    def test_create_account_rejects_password_over_maximum_length(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        oversized = "p" * (MAX_PASSWORD_LENGTH + 1)

        with pytest.raises(InvalidPasswordError):
            service.create_account(
                AccountCreateDTO(identifier="oversized.password@outlook.com", password=oversized)
            )

        assert repository.list_all() == []

    def test_create_account_accepts_password_at_maximum_length(
        self,
        service: AccountService,
    ) -> None:
        boundary = "p" * MAX_PASSWORD_LENGTH

        created = service.create_account(
            AccountCreateDTO(identifier="boundary.password@outlook.com", password=boundary)
        )

        assert MAX_PASSWORD_LENGTH == 1024
        assert service.get_account_password(_account_id(created)) == boundary

    def test_update_account_password_rotates_ciphertext(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
        secret_store: SpySecretStore,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(identifier="rotate.me@outlook.com", password="OldPassword!1")
        )
        account_id = _account_id(created)
        old_blob = created.encrypted_password_blob
        assert old_blob is not None

        updated = service.update_account_password(account_id, "NewPassword!2")

        assert updated.encrypted_password_blob is not None
        assert updated.encrypted_password_blob != old_blob
        assert secret_store.encrypted_payloads == [
            b"OldPassword!1",
            b"NewPassword!2",
        ]
        assert service.get_account_password(account_id) == "NewPassword!2"

        persisted = repository.get_by_id(account_id)
        assert persisted is not None
        assert persisted.encrypted_password_blob == updated.encrypted_password_blob

    def test_update_account_password_preserves_session_token(
        self,
        service: AccountService,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(identifier="keep.token@outlook.com", password="OldPassword!1")
        )
        account_id = _account_id(created)
        authenticated = service.update_auth_credentials(account_id, b"refresh-token")
        token_blob = authenticated.encrypted_secret_blob
        assert token_blob is not None

        updated = service.update_account_password(account_id, "NewPassword!2")

        assert updated.encrypted_secret_blob == token_blob
        assert updated.auth_state == AuthState.AUTHENTICATED
        assert service.get_account_password(account_id) == "NewPassword!2"

    @pytest.mark.parametrize("password", ["", "   ", "p" * 1025])
    def test_update_account_password_rejects_invalid_password(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
        password: str,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(identifier="invalid.rotate@outlook.com", password="OldPassword!1")
        )
        account_id = _account_id(created)
        before = repository.get_by_id(account_id)
        assert before is not None

        with pytest.raises(InvalidPasswordError):
            service.update_account_password(account_id, password)

        after = repository.get_by_id(account_id)
        assert after is not None
        assert after.encrypted_password_blob == before.encrypted_password_blob

    def test_update_account_password_missing_account_raises(
        self,
        service: AccountService,
    ) -> None:
        with pytest.raises(RecordNotFoundError):
            service.update_account_password(999_999, "NewPassword!2")

    def test_get_account_password_missing_account_raises(
        self,
        service: AccountService,
    ) -> None:
        with pytest.raises(RecordNotFoundError):
            service.get_account_password(999_999)

    def test_update_account_info_can_rotate_password(
        self,
        service: AccountService,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(identifier="info.rotate@outlook.com", password="OldPassword!1")
        )
        account_id = _account_id(created)

        updated = service.update_account_info(
            account_id,
            AccountUpdateDTO(display_name="Renamed", password="NewPassword!2"),
        )

        assert updated.display_name == "Renamed"
        assert service.get_account_password(account_id) == "NewPassword!2"

    def test_clear_auth_credentials_preserves_password_for_auto_login(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        created = service.create_account(
            AccountCreateDTO(identifier="auto.login@outlook.com", password="KeepMe!123")
        )
        account_id = _account_id(created)
        password_blob = created.encrypted_password_blob
        assert password_blob is not None

        service.update_auth_credentials(account_id, b"session-token")
        cleared = service.clear_auth_credentials(account_id)

        assert cleared.encrypted_secret_blob is None
        assert cleared.auth_state == AuthState.NOT_AUTHENTICATED
        assert cleared.encrypted_password_blob == password_blob
        assert service.get_account_password(account_id) == "KeepMe!123"

        persisted = repository.get_by_id(account_id)
        assert persisted is not None
        assert persisted.encrypted_password_blob == password_blob

    def test_import_accounts_bulk_encrypts_every_password(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
        secret_store: SpySecretStore,
    ) -> None:
        batch = [
            AccountBatchItemDTO(
                identifier=f"bulk.user{index:03d}@outlook.com",
                password=f"BulkPass!{index:03d}",
                display_name=f"Bulk {index}",
            )
            for index in range(100)
        ]

        inserted, duplicates, errors = service.import_accounts_bulk(batch)

        assert (inserted, duplicates, errors) == (100, 0, [])
        assert repository.create_bulk_calls == 1
        assert len(secret_store.encrypted_payloads) == 100
        assert secret_store.encrypted_payloads[0] == b"BulkPass!000"
        assert secret_store.encrypted_payloads[-1] == b"BulkPass!099"
        assert len(repository.list_all()) == 100

        first = repository.get_by_identifier("bulk.user000@outlook.com")
        last = repository.get_by_identifier("bulk.user099@outlook.com")
        assert first is not None and last is not None
        assert first.encrypted_password_blob is not None
        assert b"BulkPass!000" not in first.encrypted_password_blob
        assert last.encrypted_password_blob is not None
        assert b"BulkPass!099" not in last.encrypted_password_blob

    def test_import_accounts_bulk_counts_existing_and_repeated_identifiers(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        service.create_account(AccountCreateDTO(identifier="existing@outlook.com"))

        batch = [
            AccountBatchItemDTO(identifier="existing@outlook.com", password="Pass!1"),
            AccountBatchItemDTO(identifier="fresh@outlook.com", password="Pass!2"),
            AccountBatchItemDTO(identifier="FRESH@outlook.com", password="Pass!3"),
        ]

        inserted, duplicates, errors = service.import_accounts_bulk(batch)

        assert (inserted, duplicates, errors) == (1, 2, [])
        assert len(repository.list_all()) == 2
        assert repository.get_by_identifier("fresh@outlook.com") is not None

    def test_import_accounts_bulk_collects_validation_errors(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
        secret_store: SpySecretStore,
    ) -> None:
        batch = [
            AccountBatchItemDTO(identifier="valid@outlook.com", password="Valid!Pass"),
            AccountBatchItemDTO(identifier="missing.at.sign", password="Valid!Pass"),
            AccountBatchItemDTO(identifier="blank.password@outlook.com", password="   "),
            AccountBatchItemDTO(
                identifier="oversized.password@outlook.com",
                password="p" * (MAX_PASSWORD_LENGTH + 1),
            ),
        ]

        inserted, duplicates, errors = service.import_accounts_bulk(batch)

        assert inserted == 1
        assert duplicates == 0
        assert len(errors) == 3
        assert all(error.startswith("Row ") for error in errors)
        assert secret_store.encrypted_payloads == [b"Valid!Pass"]
        assert len(repository.list_all()) == 1
        assert repository.get_by_identifier("valid@outlook.com") is not None

    def test_import_accounts_bulk_accepts_items_without_passwords(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        inserted, duplicates, errors = service.import_accounts_bulk(
            [AccountBatchItemDTO(identifier="no.secret@outlook.com")]
        )

        assert (inserted, duplicates, errors) == (1, 0, [])
        account = repository.get_by_identifier("no.secret@outlook.com")
        assert account is not None
        assert account.encrypted_password_blob is None

    def test_import_accounts_bulk_empty_batch(self, service: AccountService) -> None:
        assert service.import_accounts_bulk([]) == (0, 0, [])

    def test_import_accounts_bulk_respects_account_limit(
        self,
        service: AccountService,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        service.create_account(AccountCreateDTO(identifier="already.here@outlook.com"))
        monkeypatch.setattr(account_service_module, "MAX_ACCOUNT_LIMIT", 2)

        batch = [
            AccountBatchItemDTO(identifier="overflow.one@outlook.com", password="Pass!1"),
            AccountBatchItemDTO(identifier="overflow.two@outlook.com", password="Pass!2"),
        ]

        with pytest.raises(AccountLimitExceededError):
            service.import_accounts_bulk(batch)

    def test_password_plaintext_never_appears_in_service_logs(
        self,
        service: AccountService,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.DEBUG, logger="xbox_manager.accounts")
        password = "LogLeak!CannotHappen"

        created = service.create_account(
            AccountCreateDTO(identifier="log.guard@outlook.com", password=password)
        )
        service.update_account_password(_account_id(created), "SecondLogLeak!Nope")
        service.get_account_password(_account_id(created))

        assert password not in caplog.text
        assert "SecondLogLeak!Nope" not in caplog.text
        assert "has_password=True" in caplog.text
        assert "log.guard@outlook.com" not in caplog.text
        assert "lo***@outlook.com" in caplog.text

    def test_list_distinct_countries(self, service: AccountService) -> None:
        service.create_account(AccountCreateDTO(identifier="us@outlook.com"))
        summary = service.list_distinct_countries()
        assert isinstance(summary, list)

    def test_import_credentials_bulk_parsing(self, service: AccountService) -> None:
        lines = [
            "valid.one@outlook.com:Pass123",
            "valid.two@outlook.com,Pass456",
            "invalid-line-without-separator",
            "valid.one@outlook.com:DuplicatePass",
        ]
        inserted, dupes, errors = service.import_credentials_bulk(lines)
        assert inserted == 2
        assert dupes == 1
        assert len(errors) == 1
        assert "Row 3" in errors[0]

    def test_import_credentials_bulk_skips_header_and_parses_csv(
        self, service: AccountService
    ) -> None:
        lines = [
            "Email,Password,Tên hiển thị,Quốc gia,Số dư,Trạng thái",
            "csv.one@outlook.com,PassOne!123,Display One,US,15.50,Fresh",
            "csv.two@outlook.com,PassTwo!456,Display Two,VN,0.00,Stale",
        ]
        inserted, dupes, errors = service.import_credentials_bulk(lines)
        assert inserted == 2
        assert dupes == 0
        assert errors == []
        assert service.get_password_by_identifier("csv.one@outlook.com") == "PassOne!123"
        assert service.get_password_by_identifier("csv.two@outlook.com") == "PassTwo!456"

    def test_import_credentials_bulk_restores_exported_fields(
        self, service: AccountService
    ) -> None:
        lines = [
            "Email,Password,Tên hiển thị,Quốc gia,Số dư,Trạng thái",
            "restored@outlook.com,PassRestore!1,Restored Player,US,25.75,SUCCESS",
            "fallback@outlook.com,PassFallback!1,Fallback Player,VN,,Fresh",
        ]

        inserted, duplicates, errors = service.import_credentials_bulk(lines)

        assert (inserted, duplicates, errors) == (2, 0, [])
        restored = service.get_by_identifier("restored@outlook.com")
        assert restored is not None
        assert restored.display_name == "Restored Player"
        assert restored.country == "US"
        assert restored.balance_amount is None
        assert restored.balance_currency is None
        assert restored.last_sync_status == SyncStatus.SUCCESS
        fallback = service.get_by_identifier("fallback@outlook.com")
        assert fallback is not None
        assert fallback.balance_amount is None
        assert fallback.balance_currency is None
        assert fallback.last_sync_status == SyncStatus.IDLE

    def test_list_distinct_countries_returns_counts_per_country(
        self,
        service: AccountService,
        repository: InMemoryAccountRepository,
    ) -> None:
        repository.create(Account(identifier="us.one@outlook.com", country="US"))
        repository.create(Account(identifier="us.two@outlook.com", country="US"))
        repository.create(Account(identifier="ca.one@outlook.com", country="CA"))

        assert service.list_distinct_countries() == [("US", 2), ("CA", 1)]

    def test_create_bulk_with_mixed_dtos(self, service: AccountService) -> None:
        items: list[AccountBatchItemDTO | AccountCreateDTO] = [
            AccountCreateDTO(identifier="one@outlook.com", password="Pass1", display_name="One"),
            AccountBatchItemDTO(identifier="two@outlook.com", password="Pass2", display_name="Two"),
        ]
        inserted, dupes, errors = service.create_bulk(items)
        assert inserted == 2
        assert dupes == 0
        assert errors == []

    def test_update_by_identifier_found_and_not_found(self, service: AccountService) -> None:
        service.create_account(
            AccountCreateDTO(identifier="edit.me@outlook.com", display_name="Before")
        )
        updated = service.update_by_identifier(
            "edit.me@outlook.com", AccountUpdateDTO(display_name="After")
        )
        assert updated.display_name == "After"

        with pytest.raises(RecordNotFoundError):
            service.update_by_identifier(
                "nonexistent@outlook.com", AccountUpdateDTO(display_name="Never")
            )

    def test_delete_by_identifier_found_and_not_found(self, service: AccountService) -> None:
        service.create_account(AccountCreateDTO(identifier="delete.me@outlook.com"))
        assert service.delete_by_identifier("delete.me@outlook.com") is True
        assert service.get_by_identifier("delete.me@outlook.com") is None

        with pytest.raises(RecordNotFoundError):
            service.delete_by_identifier("delete.me@outlook.com")

    def test_delete_accounts_bulk_by_identifiers(self, service: AccountService) -> None:
        service.create_account(AccountCreateDTO(identifier="del1@outlook.com"))
        service.create_account(AccountCreateDTO(identifier="del2@outlook.com"))
        deleted = service.delete_accounts_bulk_by_identifiers(
            ["del1@outlook.com", "del2@outlook.com", "unknown@outlook.com"]
        )
        assert deleted == 2
        assert service.get_by_identifier("del1@outlook.com") is None
        assert service.get_by_identifier("del2@outlook.com") is None

    def test_password_operations_by_identifier(self, service: AccountService) -> None:
        service.create_account(
            AccountCreateDTO(identifier="secret.user@outlook.com", password="OldPassword!")
        )
        assert service.get_password_by_identifier("secret.user@outlook.com") == "OldPassword!"

        service.update_password_by_identifier("secret.user@outlook.com", "NewPassword!")
        assert service.get_password_by_identifier("secret.user@outlook.com") == "NewPassword!"

        service.clear_password_by_identifier("secret.user@outlook.com")
        assert service.get_password_by_identifier("secret.user@outlook.com") is None

        with pytest.raises(RecordNotFoundError):
            service.get_password_by_identifier("ghost@outlook.com")

        with pytest.raises(RecordNotFoundError):
            service.update_password_by_identifier("ghost@outlook.com", "Pass")

        with pytest.raises(RecordNotFoundError):
            service.clear_password_by_identifier("ghost@outlook.com")

    def test_search_accounts_by_display_name_filter(self, service: AccountService) -> None:
        service.create_account(
            AccountCreateDTO(identifier="u1@outlook.com", display_name="Alice Wonder")
        )
        service.create_account(
            AccountCreateDTO(identifier="u2@outlook.com", display_name="Bob Builder")
        )
        page = service.search_accounts_page(AccountFilterDTO(display_name="Alice"))
        assert page.total == 1
        assert page.items[0].identifier == "u1@outlook.com"


@pytest.mark.unit
class TestManualInitialBalanceEdit:
    """Initial balance can be supplied later, but only before first reconciliation."""

    def _create(self, service: AccountService) -> Account:
        return service.create_account(
            AccountCreateDTO(identifier="user@hotmail.com", password="pw")
        )

    def test_set_initial_balance_while_pending(self, service: AccountService) -> None:
        account = self._create(service)
        assert account.initial_balance is None
        assert account.id is not None

        updated = service.update_account_info(account.id, AccountUpdateDTO(initial_balance=150.5))

        assert updated.initial_balance == 150.5
        assert updated.reconciliation_status == ReconciliationStatus.PENDING

    def test_unset_initial_balance_is_left_untouched(self, service: AccountService) -> None:
        account = service.create_account(
            AccountCreateDTO(identifier="user@hotmail.com", password="pw", initial_balance=20)
        )
        assert account.id is not None

        updated = service.update_account_info(account.id, AccountUpdateDTO(display_name="X"))

        assert updated.initial_balance == 20

    @pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), "abc"])
    def test_invalid_initial_balance_rejected(self, service: AccountService, value: object) -> None:
        account = self._create(service)
        assert account.id is not None
        with pytest.raises(ValidationError):
            service.update_account_info(account.id, AccountUpdateDTO(initial_balance=value))

    def test_initial_balance_locked_after_reconciliation(
        self, service: AccountService, repository: InMemoryAccountRepository
    ) -> None:
        account = service.create_account(
            AccountCreateDTO(identifier="user@hotmail.com", password="pw", initial_balance=100)
        )
        assert account.id is not None
        account.reconciliation_status = ReconciliationStatus.VERIFIED_MATCH
        repository.update(account)

        with pytest.raises(ValidationError):
            service.update_account_info(account.id, AccountUpdateDTO(initial_balance=500))
        # Re-submitting the same value is a no-op, not an error.
        service.update_account_info(account.id, AccountUpdateDTO(initial_balance=100))

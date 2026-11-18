"""Account management use cases and business validation."""

import logging
import math
from datetime import UTC, datetime
from typing import Any

from xbox_manager.core.dto import (
    UNSET,
    AccountBatchItemDTO,
    AccountCreateDTO,
    AccountFilterDTO,
    AccountListItemDTO,
    AccountPageDTO,
    AccountUpdateDTO,
    MailAccountCredential,
)
from xbox_manager.core.entities import (
    Account,
)
from xbox_manager.core.exceptions import (
    AccountDuplicateError,
    AccountLimitExceededError,
    InvalidIdentifierError,
    InvalidPasswordError,
    PersistenceError,
    RecordNotFoundError,
    ValidationError,
)
from xbox_manager.core.protocols import (
    AccountRepositoryProtocol,
    MailRepositoryProtocol,
    SecretStoreProtocol,
)
from xbox_manager.core.sanitizer import mask_email
from xbox_manager.core.value_objects import (
    AccountSortField,
    AuthState,
    ReconciliationResolutionReason,
    ReconciliationStatus,
    SyncStatus,
)
from xbox_manager.services.credential_line_parser import CredentialLineParser

MAX_ACCOUNT_LIMIT = 50_000
MAX_PASSWORD_LENGTH = 1024
MAX_IDENTIFIER_LENGTH = 255
MAX_DISPLAY_NAME_LENGTH = 255
MAX_NOTE_LENGTH = 5000
MAX_TAGS_LENGTH = 1000


class AccountService:
    """Coordinate account CRUD, credential protection, and safe audit logging."""

    def __init__(
        self,
        repository: AccountRepositoryProtocol,
        secret_store: SecretStoreProtocol,
        mail_repository: MailRepositoryProtocol | None = None,
    ) -> None:
        self._repo = repository
        self._secret_store = secret_store
        self._mail_repository = mail_repository
        self._logger = logging.getLogger("xbox_manager.accounts")
        self._credential_line_parser = CredentialLineParser()

    @property
    def repository(self) -> AccountRepositoryProtocol:
        return self._repo

    @property
    def mail_repository(self) -> MailRepositoryProtocol | None:
        return self._mail_repository

    def get_mailbox_credential(self, account_id: int) -> MailAccountCredential | None:
        if self._mail_repository is None:
            return None
        return self._mail_repository.get_credential(account_id)

    def get_mailbox_password(self, account_id: int) -> str | None:
        if self._mail_repository is None:
            return None
        return self._mail_repository.get_mailbox_password(account_id)

    def save_mailbox_credential(
        self,
        account_id: int,
        mailbox_address: str,
        password: str | None = None,
    ) -> MailAccountCredential | None:
        if self._mail_repository is None:
            return None
        existing = self._mail_repository.get_credential(account_id)
        if password:
            cred = MailAccountCredential(
                account_id=account_id,
                mailbox_address=mailbox_address,
                password=password,
            )
            return self._mail_repository.save_credential(cred)
        if existing is not None and existing.encrypted_mail_password_blob is not None:
            cred = MailAccountCredential(
                account_id=account_id,
                mailbox_address=mailbox_address,
                encrypted_mail_password_blob=existing.encrypted_mail_password_blob,
            )
            return self._mail_repository.save_credential(cred)
        return None

    def create_account(self, dto: AccountCreateDTO) -> Account:
        """Validate and persist a new account with secure default state."""
        identifier = dto.identifier.strip().lower()
        if not identifier or len(identifier) > MAX_IDENTIFIER_LENGTH or "@" not in identifier:
            raise InvalidIdentifierError("Account identifier is empty or invalid.")
        self._validate_fields(dto.display_name, dto.note, dto.tags)
        encrypted_password_blob = (
            self._encrypt_password(dto.password) if dto.password is not None else None
        )
        if self._repo.count_accounts() >= MAX_ACCOUNT_LIMIT:
            raise AccountLimitExceededError("The maximum of 50000 accounts has been reached.")
        if self._repo.exists_by_identifier(identifier):
            raise AccountDuplicateError("An account with this identifier already exists.")
        account = Account(
            identifier=identifier,
            display_name=dto.display_name,
            note=dto.note,
            tags=dto.tags,
            balance_amount=None,
            initial_balance=dto.initial_balance,
            balance_currency=None,
            auth_state=AuthState.NOT_AUTHENTICATED,
            encrypted_password_blob=encrypted_password_blob,
            last_sync_status=SyncStatus.IDLE,
        )
        created_account = self._repo.create(account)
        self._logger.info(
            "Created account %s (has_password=%s)",
            mask_email(created_account.identifier),
            bool(dto.password),
        )
        return created_account

    def get_account(self, account_id: int) -> Account:
        """Return an account by ID or raise a not-found error."""
        account = self._repo.get_by_id(account_id)
        if account is None:
            raise RecordNotFoundError(f"Account with id {account_id} not found.")
        return account

    def resolve_reconciliation(
        self,
        account_id: int,
        reason: ReconciliationResolutionReason | str,
        resolved_by: str,
        note: str | None = None,
    ) -> Account:
        """Resolve a disputed or leaked account case when manual verification is complete."""
        account = self.get_account(account_id)
        if account.reconciliation_status not in {
            ReconciliationStatus.DISPUTED_DIFF,
            ReconciliationStatus.INTERNAL_LEAK,
        }:
            raise ValidationError(
                "Chỉ được đánh dấu giải quyết khi tài khoản đang ở trạng thái "
                "chênh lệch hoặc rò rỉ nội bộ."
            )

        if isinstance(reason, str):
            try:
                resolution_reason = ReconciliationResolutionReason(reason)
            except ValueError as exc:
                raise ValidationError("Lý do giải quyết không hợp lệ.") from exc
        else:
            resolution_reason = reason

        resolver_name = (resolved_by or "").strip()
        if not resolver_name:
            raise ValidationError("Thông tin người giải quyết là bắt buộc.")

        normalized_note = note.strip() if note is not None else None
        account.reconciliation_status = ReconciliationStatus.RESOLVED
        account.reconciliation_resolution_reason = resolution_reason
        account.reconciliation_resolved_by = resolver_name
        account.reconciliation_resolved_at = datetime.now(UTC)
        account.reconciliation_note = normalized_note
        if account.id is None:
            raise ValidationError("Không thể giải quyết tài khoản chưa được lưu.")
        updated = self._repo.update(account)
        self._logger.info(
            "Resolved account %s with reason=%s by=%s",
            mask_email(updated.identifier),
            updated.reconciliation_resolution_reason,
            updated.reconciliation_resolved_by,
        )
        return updated

    def get_by_identifier(self, identifier: str) -> Account | None:
        """Find an account by a normalized identifier."""
        return self._repo.get_by_identifier(identifier.strip().lower())

    def list_distinct_countries(self) -> list[tuple[str, int]]:
        return self._repo.list_distinct_countries()

    def search_accounts_page(
        self,
        filter_dto: AccountFilterDTO,
        offset: int = 0,
        limit: int = 100,
        sort_field: AccountSortField = AccountSortField.ID,
        sort_desc: bool = False,
    ) -> AccountPageDTO[AccountListItemDTO]:
        safe_offset = max(0, offset)
        safe_limit = max(1, min(limit, 1000))
        total = self._repo.count_and_filter(filter_dto)
        items = self._repo.search_and_filter_rows(
            filter_dto, safe_offset, safe_limit, sort_field, sort_desc
        )
        return AccountPageDTO(items, total, safe_offset, safe_limit)

    def count_accounts(self, filter_dto: AccountFilterDTO | None = None) -> int:
        return (
            self._repo.count_accounts()
            if filter_dto is None
            else self._repo.count_and_filter(filter_dto)
        )

    def update_account_info(self, account_id: int, dto: AccountUpdateDTO) -> Account:
        """Update user-managed fields while preserving system-managed fields."""
        existing = self.get_account(account_id)
        display_name = existing.display_name if dto.display_name is UNSET else dto.display_name
        note = existing.note if dto.note is UNSET else dto.note
        tags = existing.tags if dto.tags is UNSET else dto.tags
        received_at = existing.received_at if dto.received_at is UNSET else dto.received_at
        self._validate_fields(display_name, note, tags)
        initial_balance_changed = False
        if dto.initial_balance is not UNSET:
            initial_balance = self._validate_initial_balance_update(existing, dto.initial_balance)
            initial_balance_changed = initial_balance != existing.initial_balance
        password_blob = (
            self._encrypt_password(dto.password)
            if dto.password is not UNSET and dto.password is not None
            else None
        )
        if not self._repo.update_profile(account_id, display_name, note, tags):
            raise RecordNotFoundError(f"Account with id {account_id} not found.")
        if dto.password is not UNSET:
            self._repo.update_password_blob(account_id, password_blob)
        updated_account = self.get_account(account_id)
        if dto.received_at is not UNSET or initial_balance_changed:
            if dto.received_at is not UNSET:
                updated_account.received_at = received_at
            if initial_balance_changed:
                updated_account.initial_balance = initial_balance
            self._repo.update(updated_account)
        self._logger.info("Updated account %s", mask_email(updated_account.identifier))
        return updated_account

    @staticmethod
    def _validate_initial_balance_update(existing: Account, value: Any) -> float | None:
        """Validate a manual initial-balance edit.

        Only accounts still awaiting their first reconciliation may change it; once
        the status leaves PENDING the baseline is locked (prevents false positives).
        """
        if value is None:
            normalized: float | None = None
        else:
            try:
                normalized = float(value)
            except (TypeError, ValueError) as exc:
                raise ValidationError("Số dư khởi tạo không hợp lệ.") from exc
            if not math.isfinite(normalized) or normalized < 0:
                raise ValidationError("Số dư khởi tạo phải là số không âm.")
        if (
            normalized != existing.initial_balance
            and existing.reconciliation_status != ReconciliationStatus.PENDING
        ):
            raise ValidationError(
                "Không thể sửa số dư khởi tạo sau khi tài khoản đã được đối soát."
            )
        return normalized

    def update_by_identifier(self, identifier: str, dto: AccountUpdateDTO) -> Account:
        account = self.get_by_identifier(identifier)
        if account is None or account.id is None:
            raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
        return self.update_account_info(account.id, dto)

    def delete_account(self, account_id: int) -> bool:
        """Delete an account and its encrypted credentials."""
        account = self.get_account(account_id)
        self._repo.delete(account_id)
        self._logger.info("Deleted account %s", mask_email(account.identifier))
        return True

    def delete_accounts_bulk(self, account_ids: list[int]) -> int:
        """Delete distinct positive account IDs in one repository transaction."""
        valid_ids = list(dict.fromkeys(account_id for account_id in account_ids if account_id > 0))
        if not valid_ids:
            return 0
        return self._repo.delete_bulk(valid_ids)

    def delete_by_identifier(self, identifier: str) -> bool:
        account = self.get_by_identifier(identifier)
        if account is None or account.id is None:
            raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
        return self.delete_account(account.id)

    def delete_accounts_bulk_by_identifiers(self, identifiers: list[str]) -> int:
        valid_ids: list[int] = []
        for identifier in identifiers:
            account = self.get_by_identifier(identifier)
            if account is not None and account.id is not None:
                valid_ids.append(account.id)
        return self.delete_accounts_bulk(valid_ids)

    def update_auth_credentials(self, account_id: int, token_bytes: bytes) -> Account:
        """Encrypt and persist authentication credentials for an account."""
        if not token_bytes:
            raise ValidationError("Authentication credentials must not be empty.")
        account = self.get_account(account_id)
        self._repo.update_auth_credentials(
            account_id, self._secret_store.encrypt(token_bytes), AuthState.AUTHENTICATED
        )
        updated_account = self.get_account(account_id)
        self._logger.info("Updated credentials for account %s", mask_email(account.identifier))
        return updated_account

    def update_account_password(self, account_id: int, new_password: str) -> Account:
        """Encrypt and save a replacement password while preserving token state."""
        encrypted_password_blob = self._encrypt_password(new_password)
        self._repo.update_password_blob(account_id, encrypted_password_blob)
        return self.get_account(account_id)

    def update_password_by_identifier(self, identifier: str, new_password: str) -> Account:
        account = self.get_by_identifier(identifier)
        if account is None or account.id is None:
            raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
        return self.update_account_password(account.id, new_password)

    def clear_account_password(self, account_id: int) -> Account:
        account = self.get_account(account_id)
        if not self._repo.clear_password_blob(account_id):
            raise RecordNotFoundError(f"Account with id {account_id} not found.")
        self._logger.info("Cleared password for account %s", mask_email(account.identifier))
        return self.get_account(account_id)

    def clear_password_by_identifier(self, identifier: str) -> Account:
        account = self.get_by_identifier(identifier)
        if account is None or account.id is None:
            raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
        return self.clear_account_password(account.id)

    def get_account_password(self, account_id: int) -> str | None:
        """Decrypt the password for one account when an authentication worker needs it."""
        account = self.get_account(account_id)
        if account.encrypted_password_blob is None:
            return None
        return self._secret_store.decrypt(account.encrypted_password_blob).decode("utf-8")

    def get_password_by_identifier(self, identifier: str) -> str | None:
        account = self.get_by_identifier(identifier)
        if account is None or account.id is None:
            raise RecordNotFoundError(f"Account with identifier '{identifier}' not found.")
        return self.get_account_password(account.id)

    def import_accounts_bulk(
        self,
        batch_dtos: list[AccountBatchItemDTO],
    ) -> tuple[int, int, list[str]]:
        """Validate, encrypt, and insert a batch of accounts in one repository call."""
        existing_identifiers = set(self._repo.list_identifiers())
        seen_identifiers: set[str] = set()
        accounts_to_create: list[Account] = []
        duplicate_count = 0
        validation_errors: list[str] = []
        for index, dto in enumerate(batch_dtos, start=1):
            identifier = dto.identifier.strip().lower()
            try:
                if (
                    not identifier
                    or len(identifier) > MAX_IDENTIFIER_LENGTH
                    or "@" not in identifier
                ):
                    raise InvalidIdentifierError("Account identifier is empty or invalid.")
                self._validate_fields(dto.display_name, dto.note, dto.tags)
                encrypted_password_blob = (
                    self._encrypt_password(dto.password) if dto.password is not None else None
                )
            except ValidationError as exc:
                validation_errors.append(f"Row {index}: {exc.message}")
                continue
            if identifier in existing_identifiers or identifier in seen_identifiers:
                duplicate_count += 1
                continue
            seen_identifiers.add(identifier)
            accounts_to_create.append(
                Account(
                    identifier=identifier,
                    display_name=dto.display_name,
                    note=dto.note,
                    tags=dto.tags,
                    initial_balance=dto.initial_balance,
                    received_at=dto.received_at,
                    encrypted_password_blob=encrypted_password_blob,
                    balance_amount=None,
                    balance_currency=None,
                    auth_state=AuthState.NOT_AUTHENTICATED,
                    last_sync_status=SyncStatus.IDLE,
                )
            )
        if self._repo.count_accounts() + len(accounts_to_create) > MAX_ACCOUNT_LIMIT:
            raise AccountLimitExceededError("The maximum of 50000 accounts has been reached.")
        inserted_count, skipped_count = self._repo.create_bulk_ignore_duplicates(accounts_to_create)
        duplicate_count += skipped_count
        return inserted_count, duplicate_count, validation_errors

    def create_bulk(
        self,
        items: list[AccountBatchItemDTO | AccountCreateDTO],
    ) -> tuple[int, int, list[str]]:
        batch_dtos = [
            AccountBatchItemDTO(
                identifier=item.identifier,
                password=item.password,
                display_name=item.display_name,
                note=item.note,
                tags=item.tags,
            )
            if isinstance(item, AccountCreateDTO)
            else item
            for item in items
        ]
        return self.import_accounts_bulk(batch_dtos)

    def import_credentials_bulk(
        self,
        lines: list[str],
        delimiter: str | None = None,
    ) -> tuple[int, int, list[str]]:
        accounts_to_create: list[Account] = []
        parsed_mailboxes: dict[str, tuple[int, str, str]] = {}
        error_lines: list[str] = []
        existing_identifiers = set(self._repo.list_identifiers())
        first_non_empty = True
        selected_delimiter = self._credential_line_parser.normalize_delimiter(delimiter)
        for index, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            if first_non_empty and self._credential_line_parser.is_header(line, selected_delimiter):
                first_non_empty = False
                continue
            first_non_empty = False
            parsed_line = self._credential_line_parser.parse_extended(
                line,
                delimiter=selected_delimiter,
            )
            if parsed_line is None:
                expected_format = selected_delimiter or "một hoặc nhiều khoảng trắng"
                error_lines.append(
                    f"Row {index}: Missing or invalid delimiter; "
                    f"expected '{expected_format}' format."
                )
                continue
            identifier = parsed_line.identifier
            try:
                if (
                    not identifier
                    or len(identifier) > MAX_IDENTIFIER_LENGTH
                    or "@" not in identifier
                ):
                    raise InvalidIdentifierError("Account identifier is empty or invalid.")
                if (
                    parsed_line.mailbox_address is not None
                    and parsed_line.mailbox_password is not None
                    and self._mail_repository is None
                ):
                    raise PersistenceError(
                        "A mail repository is required to import 2FA mailbox credentials."
                    )
                encrypted_password_blob = self._encrypt_password(parsed_line.password)
                if parsed_line.mailbox_address is not None:
                    if parsed_line.mailbox_password is None:
                        raise InvalidPasswordError("Mailbox password must not be empty.")
                    self._validate_mailbox_credential(
                        parsed_line.mailbox_address, parsed_line.mailbox_password
                    )
            except ValidationError as exc:
                error_lines.append(f"Row {index}: {exc.message}")
                continue
            accounts_to_create.append(
                Account(
                    identifier=identifier,
                    display_name=parsed_line.display_name,
                    country=parsed_line.country,
                    encrypted_password_blob=encrypted_password_blob,
                    balance_amount=None,
                    initial_balance=(
                        float(parsed_line.balance_amount)
                        if parsed_line.balance_amount is not None
                        else None
                    ),
                    balance_currency=None,
                    auth_state=AuthState.NOT_AUTHENTICATED,
                    last_sync_status=self._normalize_sync_status(parsed_line.status),
                )
            )
            if parsed_line.mailbox_address is not None and parsed_line.mailbox_password is not None:
                parsed_mailboxes[identifier] = (
                    index,
                    parsed_line.mailbox_address,
                    parsed_line.mailbox_password,
                )
        if self._repo.count_accounts() + len(accounts_to_create) > MAX_ACCOUNT_LIMIT:
            raise AccountLimitExceededError("The maximum of 50000 accounts has been reached.")
        inserted_count, duplicate_count = self._repo.create_bulk_ignore_duplicates(
            accounts_to_create
        )
        self._save_imported_mailboxes(parsed_mailboxes, existing_identifiers, error_lines)
        return inserted_count, duplicate_count, error_lines

    def _save_imported_mailboxes(
        self,
        parsed_mailboxes: dict[str, tuple[int, str, str]],
        existing_identifiers: set[str],
        error_lines: list[str],
    ) -> None:
        if self._mail_repository is None:
            return
        for identifier, (
            row_number,
            mailbox_address,
            mailbox_password,
        ) in parsed_mailboxes.items():
            if identifier in existing_identifiers:
                continue
            account = self._repo.get_by_identifier(identifier)
            if account is None or account.id is None:
                error_lines.append(
                    f"Row {row_number}: Account was imported but its mailbox could not be linked."
                )
                continue
            try:
                self._mail_repository.save_credential(
                    MailAccountCredential(
                        account_id=account.id,
                        mailbox_address=mailbox_address,
                        password=mailbox_password,
                    )
                )
            except (PersistenceError, ValidationError) as exc:
                error_lines.append(f"Row {row_number}: {exc.message}")

    @staticmethod
    def _validate_mailbox_credential(mailbox_address: str, password: str) -> None:
        if "@" not in mailbox_address or not password.strip():
            raise InvalidPasswordError("Mailbox address and password must not be empty.")
        if len(password) > MAX_PASSWORD_LENGTH:
            raise InvalidPasswordError("Mailbox password must not exceed 1024 characters.")

    def clear_auth_credentials(self, account_id: int) -> Account:
        """Remove encrypted credentials and mark the account unauthenticated."""
        account = self.get_account(account_id)
        self._repo.clear_auth_credentials(account_id)
        updated_account = self.get_account(account_id)
        self._logger.info("Cleared credentials for account %s", mask_email(account.identifier))
        return updated_account

    @staticmethod
    def _normalize_sync_status(value: str | None) -> SyncStatus:
        if value is None:
            return SyncStatus.IDLE
        try:
            return SyncStatus(value.strip().upper())
        except ValueError:
            return SyncStatus.IDLE

    def _encrypt_password(self, password: str) -> bytes:
        if not password.strip() or len(password) > MAX_PASSWORD_LENGTH:
            raise InvalidPasswordError(
                "Password must not be empty and must not exceed 1024 characters."
            )
        return self._secret_store.encrypt(password.encode("utf-8"))

    @staticmethod
    def _validate_fields(
        display_name: str | None,
        note: str | None,
        tags: str | None,
    ) -> None:
        if display_name is not None and len(display_name) > MAX_DISPLAY_NAME_LENGTH:
            raise ValidationError("Display name exceeds the maximum length of 255 characters.")
        if note is not None and len(note) > MAX_NOTE_LENGTH:
            raise ValidationError("Note exceeds the maximum length of 5000 characters.")
        if tags is not None and len(tags) > MAX_TAGS_LENGTH:
            raise ValidationError("Tags exceed the maximum length of 1000 characters.")

"""Core Domain Protocols (Ports & Interfaces).

Pure Python with zero external framework dependencies.
Uses typing.Protocol and @runtime_checkable for dependency inversion.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol, runtime_checkable

from xbox_manager.core.dto import (
    AccountBalanceUpdateDTO,
    AccountFilterDTO,
    AccountListItemDTO,
    MailAccountCredential,
    MailConnectionTestResult,
    MailDomainDiscoveryReport,
    MailHostProposalDTO,
    MailServerConfig,
    MailServerConfigInputDTO,
    MailServerConfigListItemDTO,
    OrderTransactionDTO,
    UnconfiguredMailDomainDTO,
)
from xbox_manager.core.entities import Account, SyncAccountError, SyncBatch
from xbox_manager.core.value_objects import AccountSortField, AuthState, BalanceSource, SyncStatus


@runtime_checkable
class AccountReaderProtocol(Protocol):
    def get_by_id(self, account_id: int) -> Account | None: ...

    def get_by_identifier(self, identifier: str) -> Account | None: ...

    def list_all(self) -> list[Account]: ...

    def count_accounts(self) -> int: ...

    def count_and_filter(self, filter_dto: AccountFilterDTO) -> int: ...

    def list_identifiers(self) -> list[str]: ...

    def list_distinct_countries(self) -> list[tuple[str, int]]: ...

    def search_and_filter_rows(
        self,
        filter_dto: AccountFilterDTO,
        offset: int = 0,
        limit: int = 100,
        sort_field: AccountSortField = AccountSortField.ID,
        sort_desc: bool = False,
    ) -> list[AccountListItemDTO]: ...

    def search_and_filter(
        self, filter_dto: AccountFilterDTO, offset: int = 0, limit: int = 1000
    ) -> list[Account]: ...

    def exists_by_identifier(self, identifier: str, exclude_id: int | None = None) -> bool: ...


@runtime_checkable
class AccountWriterProtocol(Protocol):
    def update_profile(
        self, account_id: int, display_name: str | None, note: str | None, tags: str | None
    ) -> bool: ...

    def update_auth_credentials(
        self, account_id: int, encrypted_secret_blob: bytes | None, auth_state: AuthState
    ) -> None: ...

    def clear_auth_credentials(self, account_id: int) -> None: ...

    def clear_password_blob(self, account_id: int) -> bool: ...

    def create_bulk_ignore_duplicates(self, accounts: list[Account]) -> tuple[int, int]: ...

    def create(self, account: Account) -> Account: ...

    def create_bulk(self, accounts: list[Account]) -> int: ...

    def update_password_blob(
        self, account_id: int, encrypted_password_blob: bytes | None
    ) -> None: ...

    def resolve_reconciliation(
        self,
        account_id: int,
        reconciliation_status: str,
        reason: str | None,
        resolved_by: str | None,
        resolved_at: datetime | None,
        note: str | None,
    ) -> Account | None: ...

    def update(self, account: Account) -> Account: ...

    def delete(self, account_id: int) -> bool: ...

    def delete_by_identifier(self, identifier: str) -> bool: ...

    def delete_bulk(self, account_ids: list[int]) -> int: ...


@runtime_checkable
class AccountBalanceSyncProtocol(Protocol):
    def update(self, account: Account) -> Account: ...

    def update_many(self, accounts: list[Account]) -> None: ...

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
    ) -> None: ...

    def batch_update_balances(self, updates: list[AccountBalanceUpdateDTO]) -> None: ...


@runtime_checkable
class BalanceCheckRepositoryProtocol(AccountReaderProtocol, AccountBalanceSyncProtocol, Protocol):
    def create_sync_batch(self, batch: SyncBatch) -> SyncBatch: ...

    def update_sync_batch(self, batch: SyncBatch) -> None: ...

    def record_sync_errors_bulk(self, errors: list[SyncAccountError]) -> None: ...


@runtime_checkable
class SyncBatchRepositoryProtocol(Protocol):
    def create_sync_batch(self, batch: SyncBatch) -> SyncBatch: ...

    def update_sync_batch(self, batch: SyncBatch) -> None: ...

    def get_sync_batch(self, batch_id: int) -> SyncBatch | None: ...

    def list_sync_batches(self, limit: int = 50) -> list[SyncBatch]: ...

    def record_sync_error(self, error: SyncAccountError) -> None: ...

    def record_sync_errors_bulk(self, errors: list[SyncAccountError]) -> None: ...

    def get_recent_errors(self, batch_id: int) -> list[SyncAccountError]: ...

    def prune_old_batches(self, days: int = 60) -> int: ...


@runtime_checkable
class AccountLookupProtocol(Protocol):
    def get_by_id(self, account_id: int) -> Account | None: ...


@runtime_checkable
class OrderHistoryRepositoryProtocol(Protocol):
    def save_order_history(self, account_id: int, orders: list[OrderTransactionDTO]) -> int: ...

    def get_order_history(self, account_id: int) -> list[OrderTransactionDTO]: ...


class OrderHistoryUseCaseProtocol(Protocol):
    """Application-level order history use cases consumed by the presentation layer."""

    def get_order_history(self, account_id: int) -> list[OrderTransactionDTO]:
        """Return persisted order transactions for an account."""
        ...

    async def sync_order_history(self, account_id: int) -> list[OrderTransactionDTO]:
        """Fetch upstream transactions, persist them, and return the result."""
        ...

    async def sync_order_history_for_account(self, account: Account) -> list[OrderTransactionDTO]:
        """Sync transactions using an already-authenticated in-memory account."""
        ...


@runtime_checkable
class AccountRepositoryProtocol(
    AccountReaderProtocol,
    AccountWriterProtocol,
    AccountBalanceSyncProtocol,
    SyncBatchRepositoryProtocol,
    OrderHistoryRepositoryProtocol,
    Protocol,
):
    pass


@runtime_checkable
class OrderHistorySourceProtocol(Protocol):
    """Port for retrieving order history from an external provider."""

    async def fetch_order_history(self, account: Account) -> list[OrderTransactionDTO]:
        """Retrieve order history transactions for account."""
        ...


@runtime_checkable
class SecretStoreProtocol(Protocol):
    """Port for encrypting and decrypting sensitive credentials."""

    def encrypt(self, plaintext: bytes) -> bytes:
        """Encrypt plaintext bytes into ciphertext blob."""
        ...

    def decrypt(self, ciphertext: bytes) -> bytes:
        """Decrypt ciphertext blob back into plaintext bytes."""
        ...

    def is_available(self) -> bool:
        """Check if encryption backend is operational on the current platform."""
        ...


@runtime_checkable
class BalanceSourceProtocol(Protocol):
    """Port for retrieving balance information from an external provider."""

    async def fetch_balance(
        self, account: Account
    ) -> tuple[float | None, str | None, BalanceSource]:
        """Retrieve balance amount, 3-char currency, and source for account."""
        ...


@runtime_checkable
class MailOtpProviderProtocol(Protocol):
    """Port for retrieving an email OTP for a pending Microsoft challenge."""

    async def fetch_otp(
        self,
        credential: MailAccountCredential,
        requested_at: datetime,
        timeout_seconds: float = 30.0,
    ) -> str | None: ...

    async def fetch_otp_or_raise(
        self,
        credential: MailAccountCredential,
        requested_at: datetime,
        timeout_seconds: float = 30.0,
    ) -> str: ...


@runtime_checkable
class SessionHarvesterProtocol(Protocol):
    async def harvest_session(
        self,
        identifier: str,
        password: str,
        recovery_email: str | None = None,
        otp_credential: MailAccountCredential | None = None,
        otp_provider: MailOtpProviderProtocol | None = None,
    ) -> dict[str, str]: ...

    async def close(self) -> None: ...


@runtime_checkable
class MailRepositoryProtocol(Protocol):
    """Port for mail server configuration and encrypted mailbox credential storage."""

    def upsert_server_config(self, config: MailServerConfig) -> MailServerConfig: ...

    def get_server_config_by_domain(self, domain: str) -> MailServerConfig | None: ...

    def resolve_server_config(self, mailbox_address: str) -> MailServerConfig: ...

    def list_server_configs(self, enabled_only: bool = True) -> list[MailServerConfig]: ...

    def delete_server_config(self, config_id: int) -> bool: ...

    def save_credential(self, credential: MailAccountCredential) -> MailAccountCredential: ...

    def get_credential(self, account_id: int) -> MailAccountCredential | None: ...

    def get_credential_by_mailbox(self, mailbox_address: str) -> MailAccountCredential | None: ...

    def list_credentials(self) -> list[MailAccountCredential]: ...

    def get_mailbox_password(self, account_id: int) -> str | None: ...

    def delete_credential(self, account_id: int) -> bool: ...


@runtime_checkable
class MailServerConfigReaderProtocol(Protocol):
    """Read-only port for mail server configuration records."""

    def get_server_config(self, config_id: int) -> MailServerConfig | None: ...

    def get_server_config_by_domain(self, domain: str) -> MailServerConfig | None: ...

    def list_server_configs(self, enabled_only: bool = False) -> list[MailServerConfig]: ...

    def list_server_config_items(
        self, query: str | None = None
    ) -> list[MailServerConfigListItemDTO]: ...

    def list_unconfigured_domains(self) -> list[UnconfiguredMailDomainDTO]: ...

    def count_credentials_by_domain(self, domain: str) -> int: ...


@runtime_checkable
class MailServerConfigRepositoryProtocol(MailServerConfigReaderProtocol, Protocol):
    """Write port for mail server configuration records."""

    def create_server_config(self, config: MailServerConfig) -> MailServerConfig: ...

    def update_server_config(self, config: MailServerConfig) -> MailServerConfig: ...

    def set_server_config_enabled(
        self, config_id: int, enabled: bool
    ) -> MailServerConfig | None: ...

    def delete_server_config(self, config_id: int) -> bool: ...

    def upsert_server_configs(
        self, configs: Sequence[MailServerConfig]
    ) -> list[MailServerConfig]: ...

    def insert_server_configs_ignore_existing(
        self, configs: Sequence[MailServerConfig]
    ) -> list[MailServerConfig]: ...


@runtime_checkable
class MailConnectionProbeProtocol(Protocol):
    """Port for checking DNS, TCP, TLS, and IMAP greeting availability."""

    def test(self, host: str, port: int) -> MailConnectionTestResult: ...


@runtime_checkable
class MailDomainDiscoveryProtocol(Protocol):
    """Port for building mail server configuration proposals."""

    def build_report(self, auto_create: bool | None = None) -> MailDomainDiscoveryReport: ...

    def proposals_for_domains(self, domains: Sequence[str]) -> list[MailHostProposalDTO]: ...


class MailServerConfigUseCaseProtocol(Protocol):
    """Application-level mail server configuration use cases."""

    def list_configs(self, query: str | None = None) -> list[MailServerConfigListItemDTO]: ...

    def get_config(self, config_id: int) -> MailServerConfig: ...

    def create_config(self, input_dto: MailServerConfigInputDTO) -> MailServerConfig: ...

    def update_config(
        self, config_id: int, input_dto: MailServerConfigInputDTO
    ) -> MailServerConfig: ...

    def set_enabled(self, config_id: int, enabled: bool) -> MailServerConfig: ...

    def delete_config(self, config_id: int) -> None: ...

    def test_connection(self, input_dto: MailServerConfigInputDTO) -> MailConnectionTestResult: ...

    def discovery_report(self, auto_create: bool = True) -> MailDomainDiscoveryReport: ...

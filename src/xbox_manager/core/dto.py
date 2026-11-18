"""Core data transfer objects for service and persistence boundaries."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from xbox_manager.core.exceptions import ValidationError
from xbox_manager.core.mail_validation import (
    DEFAULT_IMAP_PORT,
    normalize_domain,
    normalize_host,
    validate_domain,
    validate_host,
    validate_port,
)
from xbox_manager.core.value_objects import (
    AuthState,
    BalanceSource,
    OrderState,
    ReconciliationResolutionReason,
    ReconciliationStatus,
    SyncStatus,
    TransactionProductType,
    ViewState,
    evaluate_view_state,
)

UNSET: Any = object()

MICROSOFT_OTP_SENDER_DOMAIN = "accountprotection.microsoft.com"
MICROSOFT_OTP_SENDER_ADDRESS = "accountprotection@accountprotection.microsoft.com"

SUPPORTED_MAIL_PORT = DEFAULT_IMAP_PORT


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
    initial_balance: float | None = None
    reconciliation_status: ReconciliationStatus = ReconciliationStatus.PENDING
    reconciliation_resolution_reason: ReconciliationResolutionReason | None = None
    reconciliation_resolved_by: str | None = None
    reconciliation_resolved_at: datetime | None = None
    reconciliation_note: str | None = None
    last_error_code: str | None = None
    last_error_message: str | None = None
    mailbox_address: str | None = None
    received_at: datetime | None = None

    @property
    def view_state(self) -> ViewState:
        return evaluate_view_state(
            self.last_sync_status,
            self.auth_state,
            self.balance_amount,
            self.balance_updated_at,
            last_error_code=self.last_error_code,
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
    last_error_code: str | None = None
    last_error_message: str | None = None


@dataclass(slots=True, frozen=True)
class AccountCreateDTO:
    identifier: str
    password: str | None = None
    initial_balance: float | None = None
    received_at: datetime | None = None
    display_name: str | None = None
    note: str | None = None
    tags: str | None = None


@dataclass(slots=True, frozen=True)
class AccountUpdateDTO:
    display_name: str | Any | None = UNSET
    password: str | Any | None = UNSET
    note: str | Any | None = UNSET
    tags: str | Any | None = UNSET
    received_at: datetime | Any | None = UNSET
    initial_balance: float | Any | None = UNSET


@dataclass(slots=True, frozen=True)
class AccountBatchItemDTO:
    identifier: str
    password: str | None = None
    initial_balance: float | None = None
    received_at: datetime | None = None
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


@dataclass(slots=True, frozen=True)
class MailServerConfig:
    domain: str
    mail_host: str
    id: int | None = None
    port: int = SUPPORTED_MAIL_PORT
    use_ssl: bool = True
    enabled: bool = True
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        domain = normalize_domain(self.domain)
        mail_host = normalize_host(self.mail_host)
        validate_domain(domain)
        validate_host(mail_host)
        validate_port(self.port)
        if not self.use_ssl:
            raise ValidationError("Phiên bản này chỉ hỗ trợ IMAP SSL (implicit TLS).")
        if self.id is not None and self.id <= 0:
            raise ValidationError("ID cấu hình máy chủ mail phải là số dương.")
        object.__setattr__(self, "domain", domain)
        object.__setattr__(self, "mail_host", mail_host)
        object.__setattr__(self, "created_at", _coerce_utc(self.created_at))
        object.__setattr__(self, "updated_at", _coerce_utc(self.updated_at))


@dataclass(slots=True, frozen=True)
class MailServerConfigInputDTO:
    domain: str
    mail_host: str
    port: int = DEFAULT_IMAP_PORT
    use_ssl: bool = True
    enabled: bool = True


@dataclass(slots=True, frozen=True)
class MailServerConfigListItemDTO:
    id: int
    domain: str
    mail_host: str
    port: int
    use_ssl: bool
    enabled: bool
    credential_count: int
    updated_at: datetime


class MailProbeStage(StrEnum):
    DNS = "dns"
    TCP = "tcp"
    TLS = "tls"
    GREETING = "greeting"
    DONE = "done"


class MailProbeErrorCode(StrEnum):
    DNS_NOT_FOUND = "dns_not_found"
    CONNECTION_REFUSED = "connection_refused"
    TIMEOUT = "timeout"
    TLS_HANDSHAKE_FAILED = "tls_handshake_failed"
    TLS_CERTIFICATE_INVALID = "tls_certificate_invalid"
    IMAP_GREETING_INVALID = "imap_greeting_invalid"
    HOST_UNREACHABLE = "host_unreachable"
    UNKNOWN = "unknown"


@dataclass(slots=True, frozen=True)
class MailConnectionTestResult:
    ok: bool
    stage: MailProbeStage
    latency_ms: int | None
    error_code: MailProbeErrorCode | None = None
    error_message: str | None = None
    tested_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class DiscoveryConfidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


@dataclass(slots=True, frozen=True)
class UnconfiguredMailDomainDTO:
    domain: str
    credential_count: int
    sample_mailbox: str | None = None


@dataclass(slots=True, frozen=True)
class MailHostProposalDTO:
    domain: str
    mail_host: str
    port: int = DEFAULT_IMAP_PORT
    use_ssl: bool = True
    confidence: DiscoveryConfidence = DiscoveryConfidence.MEDIUM
    provider_name: str | None = None
    credential_count: int = 0
    auto_created: bool = False
    requires_confirmation: bool = True
    reason: str | None = None


@dataclass(slots=True, frozen=True)
class MailDomainDiscoveryReport:
    scanned_at: datetime
    unconfigured_domains: list[UnconfiguredMailDomainDTO]
    proposals: list[MailHostProposalDTO]
    auto_created: list[MailServerConfig]
    pending_confirmation: list[MailHostProposalDTO]


@dataclass(slots=True, frozen=True)
class MailAccountCredential:
    account_id: int
    mailbox_address: str
    encrypted_mail_password_blob: bytes | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    password: str | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.account_id <= 0:
            raise ValidationError("Mail credential requires a positive account id.")
        mailbox = self.mailbox_address.strip().lower()
        if "@" not in mailbox or mailbox.startswith("@") or mailbox.endswith("@"):
            raise ValidationError("Mailbox address must contain a local part and a domain.")
        if self.encrypted_mail_password_blob is None and not self.password:
            raise ValidationError("Mail credential requires a password or an encrypted blob.")
        object.__setattr__(self, "mailbox_address", mailbox)
        object.__setattr__(self, "updated_at", _coerce_utc(self.updated_at))


def _coerce_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)

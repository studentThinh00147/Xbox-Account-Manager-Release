"""Microsoft/Xbox internal and reverse login adapter package."""

from xbox_manager.core.circuit_breaker import AccountCircuitBreaker
from xbox_manager.infrastructure.microsoft.auth_flow import MicrosoftAuthFlow
from xbox_manager.infrastructure.microsoft.balance_adapter import MicrosoftBalanceAdapter
from xbox_manager.infrastructure.microsoft.cookie_gate import CookieAuthenticityGate
from xbox_manager.infrastructure.microsoft.cooldown import (
    HostCooldownTracker,
    parse_retry_after,
)
from xbox_manager.infrastructure.microsoft.harvester import (
    PatchrightSessionHarvester,
    configure_browser_environment,
)
from xbox_manager.infrastructure.microsoft.jitter import JitterPolicy, JitterStage, apply_jitter
from xbox_manager.infrastructure.microsoft.order_parser import (
    ROBUX_CATALOG_MAP,
    classify_line_item,
    parse_order_date,
    parse_order_transaction,
    parse_payment_transactions_payload,
    parse_payment_transactions_result,
)
from xbox_manager.infrastructure.microsoft.parser import (
    BalancedBraceParser,
    extract_fmhf_params,
    extract_ppft_and_url_post,
    extract_server_data,
)
from xbox_manager.infrastructure.microsoft.profile_parser import (
    MicrosoftProfileData,
    extract_profile_from_jwt,
)
from xbox_manager.infrastructure.microsoft.session import MicrosoftSessionData
from xbox_manager.infrastructure.microsoft.transport import (
    CaseInsensitiveDict,
    CurlCffiTransport,
    HttpResponseDTO,
    HttpTransportProtocol,
)
from xbox_manager.infrastructure.microsoft.url_utils import (
    ALLOWED_MICROSOFT_REDIRECT_HOSTS,
    MicrosoftUrlCategory,
    MicrosoftUrlClassifier,
    resolve_microsoft_redirect,
    validate_microsoft_redirect_url,
)

__all__ = [
    "ALLOWED_MICROSOFT_REDIRECT_HOSTS",
    "ROBUX_CATALOG_MAP",
    "AccountCircuitBreaker",
    "BalancedBraceParser",
    "CaseInsensitiveDict",
    "CookieAuthenticityGate",
    "CurlCffiTransport",
    "HostCooldownTracker",
    "HttpResponseDTO",
    "HttpTransportProtocol",
    "JitterPolicy",
    "JitterStage",
    "MicrosoftAuthFlow",
    "MicrosoftBalanceAdapter",
    "MicrosoftProfileData",
    "MicrosoftSessionData",
    "MicrosoftUrlCategory",
    "MicrosoftUrlClassifier",
    "PatchrightSessionHarvester",
    "apply_jitter",
    "classify_line_item",
    "configure_browser_environment",
    "extract_fmhf_params",
    "extract_ppft_and_url_post",
    "extract_profile_from_jwt",
    "extract_server_data",
    "parse_order_date",
    "parse_order_transaction",
    "parse_payment_transactions_payload",
    "parse_payment_transactions_result",
    "parse_retry_after",
    "resolve_microsoft_redirect",
    "validate_microsoft_redirect_url",
]

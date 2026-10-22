"""Microsoft/Xbox internal and reverse login adapter package."""

from xbox_manager.infrastructure.microsoft.auth_flow import MicrosoftAuthFlow
from xbox_manager.infrastructure.microsoft.balance_adapter import MicrosoftBalanceAdapter
from xbox_manager.infrastructure.microsoft.cookie_gate import CookieAuthenticityGate
from xbox_manager.infrastructure.microsoft.harvester import PatchrightSessionHarvester
from xbox_manager.infrastructure.microsoft.jitter import JitterPolicy, JitterStage, apply_jitter
from xbox_manager.infrastructure.microsoft.parser import (
    BalancedBraceParser,
    extract_fmhf_params,
    extract_ppft_and_url_post,
    extract_server_data,
)
from xbox_manager.infrastructure.microsoft.session import MicrosoftSessionData
from xbox_manager.infrastructure.microsoft.transport import (
    CaseInsensitiveDict,
    CurlCffiTransport,
    HttpResponseDTO,
    HttpTransportProtocol,
    MockHttpTransport,
)
from xbox_manager.infrastructure.microsoft.url_utils import (
    MicrosoftUrlCategory,
    MicrosoftUrlClassifier,
)

__all__ = [
    "BalancedBraceParser",
    "CaseInsensitiveDict",
    "CookieAuthenticityGate",
    "CurlCffiTransport",
    "HttpResponseDTO",
    "HttpTransportProtocol",
    "JitterPolicy",
    "JitterStage",
    "MicrosoftAuthFlow",
    "MicrosoftBalanceAdapter",
    "MicrosoftSessionData",
    "MicrosoftUrlCategory",
    "MicrosoftUrlClassifier",
    "MockHttpTransport",
    "PatchrightSessionHarvester",
    "apply_jitter",
    "extract_fmhf_params",
    "extract_ppft_and_url_post",
    "extract_server_data",
]

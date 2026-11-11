"""URL classification utilities for Microsoft authentication flows."""

from enum import StrEnum
from typing import ClassVar
from urllib.parse import parse_qs, urljoin, urlparse

from xbox_manager.core.exceptions import UntrustedRedirectError

ALLOWED_MICROSOFT_REDIRECT_HOSTS: frozenset[str] = frozenset(
    {
        "account.microsoft.com",
        "login.microsoftonline.com",
        "login.live.com",
    }
)


def validate_microsoft_redirect_url(url: str) -> str:
    """Return the URL only when it is an allowlisted HTTPS Microsoft destination."""
    candidate = url.strip()
    if not candidate or candidate.startswith("//"):
        raise UntrustedRedirectError("Đích chuyển hướng Microsoft không hợp lệ.")
    parsed = urlparse(candidate)
    if parsed.scheme.lower() != "https":
        raise UntrustedRedirectError("Đích chuyển hướng Microsoft không dùng HTTPS.")
    if parsed.username is not None or parsed.password is not None:
        raise UntrustedRedirectError("Đích chuyển hướng Microsoft chứa thông tin đăng nhập.")
    try:
        port = parsed.port
    except ValueError as error:
        raise UntrustedRedirectError("Đích chuyển hướng Microsoft có cổng không hợp lệ.") from error
    if port not in (None, 443):
        raise UntrustedRedirectError("Đích chuyển hướng Microsoft dùng cổng không được phép.")
    hostname = parsed.hostname
    if hostname is None or hostname.lower() not in ALLOWED_MICROSOFT_REDIRECT_HOSTS:
        raise UntrustedRedirectError(
            "Đích chuyển hướng Microsoft không nằm trong danh sách cho phép."
        )
    return candidate


def resolve_microsoft_redirect(base_url: str, location: str) -> str:
    """Resolve a redirect location against its base and validate the destination."""
    candidate = location.strip()
    if not candidate or candidate.startswith("//"):
        raise UntrustedRedirectError("Đích chuyển hướng Microsoft không hợp lệ.")
    return validate_microsoft_redirect_url(urljoin(base_url, candidate))


class MicrosoftUrlCategory(StrEnum):
    LOGIN_INTERMEDIATE = "LOGIN_INTERMEDIATE"
    OAUTH_DESKTOP_SUCCESS = "OAUTH_DESKTOP_SUCCESS"
    ACCOUNT_RESTRICTED = "ACCOUNT_RESTRICTED"
    STEP_UP_CHALLENGE = "STEP_UP_CHALLENGE"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    UNKNOWN = "UNKNOWN"


class MicrosoftUrlClassifier:
    RESTRICTED_PATHS: ClassVar[frozenset[str]] = frozenset({"/abuse", "/serviceabuse", "/recover"})
    CHALLENGE_PATHS: ClassVar[frozenset[str]] = frozenset(
        {
            "/identity/confirm",
            "/mfa",
            "/proofs/verify",
            "/arkose",
            "/arkoselabs",
            "/captcha",
        }
    )

    @classmethod
    def classify(cls, url: str) -> MicrosoftUrlCategory:
        if not url:
            return MicrosoftUrlCategory.UNKNOWN
        normalized_path = urlparse(url).path.lower().rstrip("/")
        if normalized_path.endswith("/oauth20_desktop.srf"):
            return MicrosoftUrlCategory.OAUTH_DESKTOP_SUCCESS
        if any(
            normalized_path == path or normalized_path.startswith(f"{path}/")
            for path in cls.RESTRICTED_PATHS
        ):
            return MicrosoftUrlCategory.ACCOUNT_RESTRICTED
        if any(
            normalized_path == path or normalized_path.startswith(f"{path}/")
            for path in cls.CHALLENGE_PATHS
        ):
            return MicrosoftUrlCategory.STEP_UP_CHALLENGE
        if normalized_path.endswith("/login.srf"):
            return MicrosoftUrlCategory.SESSION_EXPIRED
        return MicrosoftUrlCategory.LOGIN_INTERMEDIATE

    @classmethod
    def is_oauth_desktop_redirect(cls, url: str) -> bool:
        return cls.classify(url) == MicrosoftUrlCategory.OAUTH_DESKTOP_SUCCESS

    @classmethod
    def extract_fragment_params(cls, url: str) -> dict[str, str]:
        raw_params = parse_qs(urlparse(url).fragment)
        return {key: values[0] for key, values in raw_params.items() if values and values[0]}

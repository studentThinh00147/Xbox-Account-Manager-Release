"""URL classification utilities for Microsoft authentication flows."""

from enum import StrEnum
from typing import ClassVar
from urllib.parse import parse_qs, urlparse


class MicrosoftUrlCategory(StrEnum):
    LOGIN_INTERMEDIATE = "LOGIN_INTERMEDIATE"
    OAUTH_DESKTOP_SUCCESS = "OAUTH_DESKTOP_SUCCESS"
    ACCOUNT_RESTRICTED = "ACCOUNT_RESTRICTED"
    STEP_UP_CHALLENGE = "STEP_UP_CHALLENGE"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    UNKNOWN = "UNKNOWN"


class MicrosoftUrlClassifier:
    RESTRICTED_PATHS: ClassVar[frozenset[str]] = frozenset(
        {"/identity/confirm", "/abuse", "/serviceabuse"}
    )
    CHALLENGE_PATHS: ClassVar[frozenset[str]] = frozenset(
        {"/mfa", "/proofs/verify", "/arkose", "/arkoselabs", "/captcha"}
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

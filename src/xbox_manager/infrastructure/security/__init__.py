"""Security and credential management package."""

from xbox_manager.infrastructure.security.dpapi_store import (
    DevFallbackSecretStore,
    WindowsDpapiSecretStore,
    get_default_secret_store,
)
from xbox_manager.infrastructure.security.sanitizer import (
    mask_email,
    mask_token_patterns,
    sanitize_error_message,
)

__all__ = [
    "DevFallbackSecretStore",
    "WindowsDpapiSecretStore",
    "get_default_secret_store",
    "mask_email",
    "mask_token_patterns",
    "sanitize_error_message",
]

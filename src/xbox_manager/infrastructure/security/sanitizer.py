"""Data sanitization utilities for safe logging and error reporting (TechSpec §7).

Enforces zero plaintext tokens, passwords, or cookies in application logs,
database error snippets, or exception messages.
"""

import re

_JWT_PATTERN = re.compile(r"eyJ[A-Za-z0-9_\-]+\.eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+")
_BEARER_PATTERN = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_\-\.]+")
_DELEGATE_PATTERN = re.compile(r"(?i)\bMSADELEGATE1\.0=[A-Za-z0-9_\-\.]+")
_PPFT_PATTERN = re.compile(r"(?i)(\bPPFT\s*[=:]\s*)[^&\s\"']+")
_COOKIE_PATTERN = re.compile(r"(?i)\b(Cookie|Set-Cookie):\s*[^\r\n]+")
_PASSWORD_JSON_PATTERN = re.compile(
    r'(?i)(["\'](?:password|passwd|pwd|secret|client_secret)["\']\s*[:=]\s*)'
    r'("[^"\r\n]*"|\'[^\'\r\n]*\'|[^&,\s}]+)',
)
_PASSWORD_KEY_VALUE_PATTERN = re.compile(
    r"(?i)(\b(?:password|passwd|pwd|secret|client_secret)\s*[:=]\s*)"
    r'("[^"\r\n]*"|\'[^\'\r\n]*\'|[^&,\s}]+)',
)
_QUERY_PARAM_PATTERN = re.compile(
    r"(?i)([?&](?:code|token|access_token|refresh_token|secret|password|client_secret)=)[^&\s]+"
)
_CREDENTIAL_PAIR_PATTERN = re.compile(r"(?i)([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}:)[^\s,;]+")


def mask_email(email: str) -> str:
    """Mask email address for safe logging (e.g. user@outlook.com -> us***@outlook.com)."""
    clean_email = email.strip()
    if "@" not in clean_email:
        if len(clean_email) <= 2:
            return "***"
        return clean_email[:2] + "***"

    username, domain = clean_email.split("@", 1)
    masked_user = username + "***" if len(username) <= 2 else username[:2] + "***"

    return f"{masked_user}@{domain}"


def mask_token_patterns(text: str) -> str:
    """Scan and redact JWT, Bearer tokens, cookies, passwords, and sensitive query params."""
    if not text:
        return text

    sanitized = _JWT_PATTERN.sub("[REDACTED_JWT]", text)
    sanitized = _BEARER_PATTERN.sub("Bearer [REDACTED_TOKEN]", sanitized)
    sanitized = _DELEGATE_PATTERN.sub("MSADELEGATE1.0=[REDACTED_DELEGATE_TOKEN]", sanitized)
    sanitized = _PPFT_PATTERN.sub(r"\1[REDACTED_PPFT]", sanitized)
    sanitized = _COOKIE_PATTERN.sub("Cookie: [REDACTED]", sanitized)
    sanitized = _CREDENTIAL_PAIR_PATTERN.sub(r"\1[REDACTED_PASSWORD]", sanitized)
    sanitized = _PASSWORD_JSON_PATTERN.sub(r'\1"[REDACTED_PASSWORD]"', sanitized)
    sanitized = _PASSWORD_KEY_VALUE_PATTERN.sub(r'\1"[REDACTED_PASSWORD]"', sanitized)
    sanitized = _QUERY_PARAM_PATTERN.sub(r"\1[REDACTED_PASSWORD]", sanitized)
    return sanitized


def sanitize_error_message(message: str, max_length: int = 500) -> str:
    """Sanitize and constrain error message length for safe persistent storage."""
    if not message:
        return ""

    sanitized = mask_token_patterns(message)
    if len(sanitized) > max_length:
        return sanitized[: max_length - 3] + "..."
    return sanitized

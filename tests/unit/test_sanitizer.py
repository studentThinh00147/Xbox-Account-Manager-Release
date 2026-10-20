"""Unit tests for Data Sanitizer and Redaction logic."""

import pytest

from xbox_manager.infrastructure.security.sanitizer import (
    mask_email,
    mask_token_patterns,
    sanitize_error_message,
)


@pytest.mark.unit
class TestDataSanitizer:
    """Verify email masking, token/cookie redaction, and length constraints."""

    def test_mask_email_standard(self) -> None:
        assert mask_email("johndoe@outlook.com") == "jo***@outlook.com"
        assert mask_email("gamer123@hotmail.com") == "ga***@hotmail.com"

    def test_mask_email_short_username(self) -> None:
        assert mask_email("ab@domain.com") == "ab***@domain.com"
        assert mask_email("a@domain.com") == "a***@domain.com"

    def test_mask_email_without_at_symbol(self) -> None:
        assert mask_email("invalidemail") == "in***"
        assert mask_email("x") == "***"

    def test_mask_jwt_tokens(self) -> None:
        jwt_sample = (
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
            "eyJzdWIiOiIxMjM0NTY3ODkwIn0."
            "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
        )
        text = f"Received token: {jwt_sample} in payload."
        sanitized = mask_token_patterns(text)
        assert "[REDACTED_JWT]" in sanitized
        assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in sanitized

    def test_mask_bearer_tokens(self) -> None:
        text = "Authorization: Bearer secret_access_token_xyz123"
        sanitized = mask_token_patterns(text)
        assert sanitized == "Authorization: Bearer [REDACTED_TOKEN]"

    def test_mask_cookie_headers(self) -> None:
        text = "Request headers: Cookie: session_id=abc123xyz; auth_ticket=secret"
        sanitized = mask_token_patterns(text)
        assert sanitized == "Request headers: Cookie: [REDACTED]"

    def test_mask_password_json(self) -> None:
        text = '{"username": "admin", "password": "super_secret_password_123"}'
        sanitized = mask_token_patterns(text)
        assert '"password": "[REDACTED]"' in sanitized
        assert "super_secret_password_123" not in sanitized

    def test_mask_sensitive_query_parameters(self) -> None:
        url = "https://login.live.com/oauth20_token.srf?client_id=123&code=SECRET_AUTH_CODE&redirect_uri=..."
        sanitized = mask_token_patterns(url)
        assert "code=[REDACTED]" in sanitized
        assert "SECRET_AUTH_CODE" not in sanitized

    def test_sanitize_error_message_truncation(self) -> None:
        long_message = "Error: " + ("x" * 600)
        sanitized = sanitize_error_message(long_message, max_length=100)
        assert len(sanitized) == 100
        assert sanitized.endswith("...")

    def test_sanitize_empty_message(self) -> None:
        assert sanitize_error_message("") == ""

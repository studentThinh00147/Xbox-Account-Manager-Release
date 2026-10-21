"""Unit tests for Data Sanitizer and password redaction logic."""

import json

import pytest

from xbox_manager.infrastructure.security.sanitizer import (
    mask_email,
    mask_token_patterns,
    sanitize_error_message,
)

REDACTED_PASSWORD = "[REDACTED_PASSWORD]"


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
        assert f'"password": "{REDACTED_PASSWORD}"' in sanitized
        assert "super_secret_password_123" not in sanitized

    def test_mask_sensitive_query_parameters(self) -> None:
        url = "https://login.live.com/oauth20_token.srf?client_id=123&code=SECRET_AUTH_CODE&x=1"
        sanitized = mask_token_patterns(url)
        assert "[REDACTED" in sanitized
        assert "SECRET_AUTH_CODE" not in sanitized

    def test_sanitize_error_message_truncation(self) -> None:
        long_message = "Error: " + ("x" * 600)
        sanitized = sanitize_error_message(long_message, max_length=100)
        assert len(sanitized) == 100
        assert sanitized.endswith("...")

    def test_sanitize_empty_message(self) -> None:
        assert sanitize_error_message("") == ""


@pytest.mark.unit
class TestCredentialPairRedaction:
    """Verify user:password credential pairs are redacted end to end."""

    def test_redacts_email_password_pair(self) -> None:
        text = "login attempt user@outlook.com:MySecretPass123!"

        sanitized = mask_token_patterns(text)

        assert sanitized == f"login attempt user@outlook.com:{REDACTED_PASSWORD}"
        assert "MySecretPass123!" not in sanitized

    def test_redacts_multiple_credential_pairs(self) -> None:
        text = "batch a.gamer@outlook.com:FirstPass! b.gamer@outlook.com:SecondPass@"

        sanitized = mask_token_patterns(text)

        assert "FirstPass!" not in sanitized
        assert "SecondPass@" not in sanitized
        assert sanitized.count(REDACTED_PASSWORD) == 2
        assert "a.gamer@outlook.com" in sanitized
        assert "b.gamer@outlook.com" in sanitized

    def test_redacts_credential_pair_with_special_characters(self) -> None:
        password = "P@ssw0rd!$%^&*()_+-={}[]"
        text = f"credentials admin@outlook.com:{password}"

        sanitized = mask_token_patterns(text)

        assert password not in sanitized
        assert sanitized == f"credentials admin@outlook.com:{REDACTED_PASSWORD}"

    def test_redacts_credential_pair_terminated_by_comma(self) -> None:
        text = "user@outlook.com:Hunter2!, next entry"

        sanitized = mask_token_patterns(text)

        assert "Hunter2!" not in sanitized
        assert sanitized == f"user@outlook.com:{REDACTED_PASSWORD}, next entry"

    def test_preserves_email_without_password(self) -> None:
        text = "Contact user@outlook.com for support."

        assert mask_token_patterns(text) == text

    def test_does_not_treat_plain_colon_text_as_credentials(self) -> None:
        text = "Sync window 10:30 to 11:45"

        assert mask_token_patterns(text) == text


@pytest.mark.unit
class TestJsonPasswordRedaction:
    """Verify password fields in JSON payloads never survive sanitization."""

    @pytest.mark.parametrize("field", ["password", "passwd", "pwd", "PASSWORD"])
    def test_redacts_json_password_fields(self, field: str) -> None:
        payload = json.dumps(
            {"email": "user@outlook.com", field: "Json!Secret$42"},
            ensure_ascii=False,
        )

        sanitized = mask_token_patterns(payload)

        assert "Json!Secret$42" not in sanitized
        assert REDACTED_PASSWORD in sanitized

    def test_redacts_nested_json_password_payload(self) -> None:
        payload = '{"payload": {"credentials": {"password": "Nested:P@ss!"}}}'

        sanitized = mask_token_patterns(payload)

        assert "Nested:P@ss!" not in sanitized
        assert REDACTED_PASSWORD in sanitized

    def test_redacts_single_quoted_json_password(self) -> None:
        payload = "{'user': 'gamer@outlook.com', 'password': 'SingleQuoted!123'}"

        sanitized = mask_token_patterns(payload)

        assert "SingleQuoted!123" not in sanitized
        assert REDACTED_PASSWORD in sanitized

    def test_redacts_password_key_value_without_json_quotes(self) -> None:
        text = "submit password=TopSecret123 and continue"

        sanitized = mask_token_patterns(text)

        assert "TopSecret123" not in sanitized
        assert REDACTED_PASSWORD in sanitized

    def test_redacts_password_query_parameter(self) -> None:
        url = "https://login.example.test/authorize?user=gamer&password=Sup3rSecret&state=xyz"

        sanitized = mask_token_patterns(url)

        assert "Sup3rSecret" not in sanitized
        assert REDACTED_PASSWORD in sanitized
        assert "state=xyz" in sanitized

    def test_redacts_password_in_sanitized_error_message(self) -> None:
        message = "Login rejected for user@outlook.com:LeakedPass99! during token exchange"

        sanitized = sanitize_error_message(message)

        assert "LeakedPass99!" not in sanitized
        assert f"user@outlook.com:{REDACTED_PASSWORD}" in sanitized


@pytest.mark.unit
class TestJsonPayloadPasswordJson:
    """Verify JSON bodies mixing identifiers and passwords are fully redacted."""

    def test_full_login_payload_is_redacted(self) -> None:
        payload = json.dumps(
            {
                "email": "target@outlook.com",
                "password": "FullPayload!Secret",
                "client_secret": "client-secret-value",
            }
        )

        sanitized = mask_token_patterns(payload)

        assert "FullPayload!Secret" not in sanitized
        assert "client-secret-value" not in sanitized
        assert REDACTED_PASSWORD in sanitized

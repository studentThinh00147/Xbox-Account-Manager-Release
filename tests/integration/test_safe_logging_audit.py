"""Integration tests auditing log files to guarantee zero sensitive data leaks (TechSpec §7.2)."""

import logging
from pathlib import Path

import pytest

from xbox_manager.utils.logging_config import setup_logging


@pytest.mark.integration
class TestSafeLoggingAudit:
    """Verify that sensitive secrets pumped into logger never appear in plain text on disk."""

    def test_zero_leakage_audit(self, tmp_path: Path) -> None:
        log_file = tmp_path / "audit_test.log"
        logger = setup_logging(
            log_level=logging.DEBUG,
            log_file_path=log_file,
            console_output=False,
        )

        secret_jwt = (
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
            "eyJzdWIiOiIxMjM0NTY3ODkwIn0."
            "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
        )
        secret_bearer = "secret_bearer_token_xyz999"
        secret_cookie = "auth_session=very_secret_cookie_val123"
        secret_password = "super_top_secret_password_abc"
        secret_query_code = "oauth_code_topsecret_777"

        logger.info(f"User login attempt with token: {secret_jwt}")
        logger.warning(f"Failed authorization with Bearer {secret_bearer}")
        logger.error(f"Incoming request headers: Cookie: {secret_cookie}")
        logger.info('Payload dump: {"user": "test", "password": "%s"}', secret_password)
        logger.debug(
            f"Redirect URL: https://login.live.com/callback?code={secret_query_code}&state=xyz"
        )

        for handler in logger.handlers:
            handler.flush()
            handler.close()

        assert log_file.exists()
        log_content = log_file.read_text(encoding="utf-8")

        assert secret_jwt not in log_content
        assert secret_bearer not in log_content
        assert secret_cookie not in log_content
        assert secret_password not in log_content
        assert secret_query_code not in log_content

        assert "[REDACTED_JWT]" in log_content
        assert "Bearer [REDACTED_TOKEN]" in log_content
        assert "Cookie: [REDACTED]" in log_content
        assert '"password": "[REDACTED]"' in log_content
        assert "code=[REDACTED]" in log_content

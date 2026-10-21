"""Integration tests auditing log files for zero plaintext password leaks (TechSpec §7.2)."""

import logging
import sqlite3
from pathlib import Path

import pytest

from xbox_manager.core.entities import AccountCreateDTO
from xbox_manager.infrastructure.db.sqlite_account_repo import SqliteAccountRepository
from xbox_manager.infrastructure.security.dpapi_store import DevFallbackSecretStore
from xbox_manager.services.account_service import AccountService
from xbox_manager.utils.logging_config import setup_logging


def _close_handlers(logger: logging.Logger) -> None:
    for handler in logger.handlers:
        handler.flush()
        handler.close()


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
        secret_credential_password = "CredentialPair!Pass42"

        logger.info(f"User login attempt with token: {secret_jwt}")
        logger.warning(f"Failed authorization with Bearer {secret_bearer}")
        logger.error(f"Incoming request headers: Cookie: {secret_cookie}")
        logger.info('Payload dump: {"user": "test", "password": "%s"}', secret_password)
        logger.debug(
            f"Redirect URL: https://login.live.com/callback?code={secret_query_code}&state=xyz"
        )
        logger.info(f"Import line gamer@outlook.com:{secret_credential_password}")

        _close_handlers(logger)

        assert log_file.exists()
        log_content = log_file.read_text(encoding="utf-8")

        assert secret_jwt not in log_content
        assert secret_bearer not in log_content
        assert secret_cookie not in log_content
        assert secret_password not in log_content
        assert secret_query_code not in log_content
        assert secret_credential_password not in log_content

        assert "[REDACTED_JWT]" in log_content
        assert "Bearer [REDACTED_TOKEN]" in log_content
        assert "Cookie: [REDACTED]" in log_content
        assert '"[REDACTED_PASSWORD]"' in log_content
        assert "[REDACTED_PASSWORD]" in log_content

    @pytest.mark.parametrize(
        "level",
        [logging.DEBUG, logging.INFO, logging.WARNING, logging.ERROR, logging.CRITICAL],
    )
    def test_password_redacted_at_every_log_level(self, tmp_path: Path, level: int) -> None:
        log_file = tmp_path / f"level_{level}.log"
        logger = setup_logging(
            log_level=logging.DEBUG,
            log_file_path=log_file,
            console_output=False,
        )
        password = f"LevelLeak!{level}Secret"

        logger.log(level, "Authentication payload user@outlook.com:%s", password)
        logger.log(level, 'JSON payload {"password": "%s"}', password)

        _close_handlers(logger)

        content = log_file.read_text(encoding="utf-8")
        assert password not in content
        assert "[REDACTED_PASSWORD]" in content

    def test_physical_log_file_has_no_plaintext_password_bytes(self, tmp_path: Path) -> None:
        log_file = tmp_path / "binary_audit.log"
        logger = setup_logging(
            log_level=logging.DEBUG,
            log_file_path=log_file,
            console_output=False,
        )
        password = "BinaryAudit!Password99"

        logger.info("credentials user@outlook.com:%s", password)
        logger.info('{"user": "user@outlook.com", "password": "%s"}', password)
        logger.info("url https://example.test/login?password=%s", password)

        _close_handlers(logger)

        raw_bytes = log_file.read_bytes()
        assert password.encode("utf-8") not in raw_bytes
        assert b"[REDACTED_PASSWORD]" in raw_bytes

    def test_service_password_never_reaches_log_file(
        self,
        tmp_path: Path,
        temp_disk_db: sqlite3.Connection,
    ) -> None:
        log_file = tmp_path / "service_audit.log"
        logger = setup_logging(
            log_level=logging.DEBUG,
            log_file_path=log_file,
            console_output=False,
        )
        repository = SqliteAccountRepository(temp_disk_db)
        service = AccountService(
            repository=repository,
            secret_store=DevFallbackSecretStore(xor_key=0x5A),
        )
        original_password = "ServiceAudit!Original77"
        rotated_password = "ServiceAudit!Rotated88"

        created = service.create_account(
            AccountCreateDTO(
                identifier="audited.user@outlook.com",
                password=original_password,
            )
        )
        assert created.id is not None
        service.update_account_password(created.id, rotated_password)
        assert service.get_account_password(created.id) == rotated_password
        service.update_auth_credentials(created.id, b"session-token-value")
        service.clear_auth_credentials(created.id)

        _close_handlers(logger)

        assert log_file.exists()
        content = log_file.read_text(encoding="utf-8")
        assert original_password not in content
        assert rotated_password not in content
        assert "session-token-value" not in content
        assert "audited.user@outlook.com" not in content
        assert "audited.user@outlook.com" not in log_file.read_bytes().decode("utf-8")
        assert "au***@outlook.com" in content

    def test_multiline_and_exception_payloads_are_redacted(self, tmp_path: Path) -> None:
        log_file = tmp_path / "multiline_audit.log"
        logger = setup_logging(
            log_level=logging.DEBUG,
            log_file_path=log_file,
            console_output=False,
        )
        password = "Multiline!Leak42"

        logger.error("First line user@outlook.com:%s\nSecond line password=%s", password, password)
        try:
            raise ValueError(f"Authentication failed for user@outlook.com:{password}")
        except ValueError:
            logger.exception("Login exception captured")

        _close_handlers(logger)

        content = log_file.read_text(encoding="utf-8")
        assert password not in content
        assert content.count("[REDACTED_PASSWORD]") >= 2

"""Unit tests for Core Domain Exception Hierarchy."""

import pytest

from xbox_manager.core.exceptions import (
    AccessDeniedError,
    AccountDuplicateError,
    AppError,
    AuthenticationError,
    BalanceApiError,
    DatabaseCorruptedError,
    DatabaseUnavailableError,
    DecryptionError,
    EncryptionError,
    OperationCancelledError,
    PersistenceError,
    RateLimitedError,
    RecordNotFoundError,
    SecurityError,
    TokenExpiredError,
    UntrustedRedirectError,
    ValidationError,
)


@pytest.mark.unit
class TestExceptionHierarchy:
    """Verify exception inheritance and string formatting safety."""

    def test_app_error_base(self) -> None:
        err = AppError("An error occurred", safe_details="Code: 101")
        assert str(err) == "An error occurred (Code: 101)"

    def test_validation_error_inheritance(self) -> None:
        err = AccountDuplicateError("Account already exists")
        assert isinstance(err, ValidationError)
        assert isinstance(err, AppError)

    def test_persistence_error_inheritance(self) -> None:
        assert issubclass(DatabaseUnavailableError, PersistenceError)
        assert issubclass(DatabaseCorruptedError, PersistenceError)
        assert issubclass(RecordNotFoundError, PersistenceError)

    def test_security_error_inheritance(self) -> None:
        assert issubclass(EncryptionError, SecurityError)
        assert issubclass(DecryptionError, SecurityError)

    def test_balance_api_error_inheritance(self) -> None:
        assert issubclass(AuthenticationError, BalanceApiError)
        assert issubclass(TokenExpiredError, AuthenticationError)
        assert issubclass(RateLimitedError, BalanceApiError)

    def test_rate_limited_retry_after(self) -> None:
        err = RateLimitedError("Too many requests", retry_after_seconds=60)
        assert err.retry_after_seconds == 60
        assert issubclass(RateLimitedError, BalanceApiError)

    def test_access_denied_is_not_authentication_failure(self) -> None:
        err = AccessDeniedError("Blocked by WAF", retry_after_seconds=30)

        assert err.retry_after_seconds == 30
        assert issubclass(AccessDeniedError, BalanceApiError)
        assert not issubclass(AccessDeniedError, AuthenticationError)

    def test_untrusted_redirect_is_security_error(self) -> None:
        assert issubclass(UntrustedRedirectError, SecurityError)

    def test_cancellation_error(self) -> None:
        err = OperationCancelledError("Sync was cancelled by user")
        assert isinstance(err, AppError)

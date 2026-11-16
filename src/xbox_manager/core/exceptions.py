"""Core Domain Exception Hierarchy (TechSpec §1.3).

Pure Python with zero external framework dependencies.
Exceptions represent runtime execution errors.
"""


class AppError(Exception):
    """Base exception for all application domain errors."""

    def __init__(self, message: str, safe_details: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.safe_details = safe_details

    def __str__(self) -> str:
        if self.safe_details:
            return f"{self.message} ({self.safe_details})"
        return self.message


class ValidationError(AppError):
    """Input validation or business constraint violation."""


class InvalidReconciliationTransitionError(ValidationError):
    """A reconciliation status transition violates the lifecycle rules."""


class AccountDuplicateError(ValidationError):
    """Attempted to create an account with an existing identifier (FR-01)."""


class InvalidIdentifierError(ValidationError):
    """Account identifier is empty or invalid."""


class InvalidPasswordError(ValidationError):
    """Supplied password is empty, whitespace-only, or exceeds the maximum length."""


class AccountLimitExceededError(ValidationError):
    """The maximum number of managed accounts has been reached."""


class PersistenceError(AppError):
    """Database persistence failure."""


class DatabaseUnavailableError(PersistenceError):
    """Database file or connection is unavailable."""


class DatabaseCorruptedError(PersistenceError):
    """Database integrity check failed or corrupted schema detected."""


class RecordNotFoundError(PersistenceError):
    """Target record not found in repository."""


class SecurityError(AppError):
    """Security or credential protection failure."""


class EncryptionError(SecurityError):
    """Failed to encrypt secret payload."""


class DecryptionError(SecurityError):
    """Failed to decrypt secret payload."""


class BalanceApiError(AppError):
    """Errors originating from external balance data retrieval."""


class BalanceApiUnavailableError(BalanceApiError):
    """Balance API endpoint is unreachable or returning server error."""


class AuthenticationError(BalanceApiError):
    """Authentication or token rejection error."""


class TokenExpiredError(AuthenticationError):
    """Authentication token has expired and requires refresh or re-login."""


class InvalidOtpError(AuthenticationError):
    """Provided one-time passcode was rejected or expired."""


class StepUpRequiredError(AuthenticationError):
    """Interactive authentication step-up required (MFA / CAPTCHA challenge)."""


class RateLimitedError(BalanceApiError):
    """Request was throttled or rate limited (HTTP 429)."""

    def __init__(
        self,
        message: str,
        retry_after_seconds: int | None = None,
        safe_details: str | None = None,
    ) -> None:
        super().__init__(message, safe_details=safe_details)
        self.retry_after_seconds = retry_after_seconds


class AccessDeniedError(BalanceApiError):
    """Request was denied by a WAF, policy, or access-control layer (HTTP 403)."""

    def __init__(
        self,
        message: str,
        retry_after_seconds: int | None = None,
        safe_details: str | None = None,
    ) -> None:
        super().__init__(message, safe_details=safe_details)
        self.retry_after_seconds = retry_after_seconds


class UntrustedRedirectError(SecurityError):
    """Redirect destination is not an allowlisted secure Microsoft origin."""


class AccountRestrictedError(BalanceApiError):
    """Account has been suspended, locked, or restricted."""


class InvalidBalancePayloadError(BalanceApiError):
    """Response payload could not be parsed into expected balance format."""


class UnsupportedBalanceError(BalanceApiError):
    """Account or region does not support balance retrieval."""


class OperationCancelledError(AppError):
    """Operation was cancelled gracefully by user request."""


class UnsupportedProofTypeError(AppError):
    """Account requires a 2FA proof type that this application does not support."""


class MailConfigError(AppError):
    """Base class for mail server configuration errors."""


class MailConfigNotFoundError(MailConfigError):
    """Mail server configuration could not be found."""


class MailConfigConflictError(MailConfigError):
    """A mail server configuration already exists for the domain."""


class MailServerConfigMissingError(MailConfigError):
    """No mail server configuration exists for a required domain."""


class MailServerConfigDisabledError(MailConfigError):
    """Mail server configuration exists but is disabled."""


class MailAuthError(AppError):
    """Mailbox authentication was rejected by the mail server."""


class MailServerError(AppError):
    """Mail server is unreachable or returned an invalid protocol response."""


class OtpTimeoutError(AppError):
    """No verification email containing a valid OTP arrived before the deadline."""

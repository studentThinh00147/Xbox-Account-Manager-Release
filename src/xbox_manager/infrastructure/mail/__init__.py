"""IMAP OTP infrastructure package."""

from xbox_manager.infrastructure.mail.imap_client import (
    DEFAULT_COMMAND_TIMEOUT_SECONDS,
    DEFAULT_IMAP_PORT,
    ImapClient,
    ImapClientProtocol,
    format_imap_date,
    utc_today,
)
from xbox_manager.infrastructure.mail.imap_otp_provider import (
    DEFAULT_POLL_INTERVAL_SECONDS,
    DEFAULT_TIMEOUT_SECONDS,
    MAX_CONCURRENCY_PER_HOST,
    ImapOtpProvider,
)
from xbox_manager.infrastructure.mail.otp_parser import (
    DEFAULT_CLOCK_SKEW_SECONDS,
    DEFAULT_DATE_GRACE_SECONDS,
    MICROSOFT_SENDER_ADDRESS,
    MICROSOFT_SENDER_DOMAIN,
    OTP_PATTERN,
    decode_email,
    extract_otp,
    extract_otp_from_message,
    extract_otp_from_raw_email,
    extract_text_body,
    is_allowed_sender,
    is_date_within_window,
    parse_message_date,
    strip_html,
)

__all__ = [
    "DEFAULT_CLOCK_SKEW_SECONDS",
    "DEFAULT_COMMAND_TIMEOUT_SECONDS",
    "DEFAULT_DATE_GRACE_SECONDS",
    "DEFAULT_IMAP_PORT",
    "DEFAULT_POLL_INTERVAL_SECONDS",
    "DEFAULT_TIMEOUT_SECONDS",
    "MAX_CONCURRENCY_PER_HOST",
    "MICROSOFT_SENDER_ADDRESS",
    "MICROSOFT_SENDER_DOMAIN",
    "OTP_PATTERN",
    "ImapClient",
    "ImapClientProtocol",
    "ImapOtpProvider",
    "decode_email",
    "extract_otp",
    "extract_otp_from_message",
    "extract_otp_from_raw_email",
    "extract_text_body",
    "format_imap_date",
    "is_allowed_sender",
    "is_date_within_window",
    "parse_message_date",
    "strip_html",
    "utc_today",
]

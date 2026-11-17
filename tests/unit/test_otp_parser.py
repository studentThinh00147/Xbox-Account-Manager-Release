"""Unit tests for multilingual OTP parsing, MIME decoding, sender and date filters."""

from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime

import pytest

from xbox_manager.infrastructure.mail.otp_parser import (
    MICROSOFT_SENDER_DOMAIN,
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

REQUESTED_AT = datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC)


def _raw_email(
    body: str,
    *,
    sender: str = f"Microsoft account team <accountprotection@{MICROSOFT_SENDER_DOMAIN}>",
    date_value: str | None = None,
    content_type: str = "text/plain; charset=utf-8",
) -> bytes:
    date_header = date_value if date_value is not None else format_datetime(REQUESTED_AT)
    return (
        f"From: {sender}\r\n"
        "To: mailbox@example.com\r\n"
        "Subject: Microsoft account security code\r\n"
        f"Date: {date_header}\r\n"
        "MIME-Version: 1.0\r\n"
        f"Content-Type: {content_type}\r\n"
        "Content-Transfer-Encoding: 8bit\r\n"
        "\r\n"
        f"{body}"
    ).encode()


@pytest.mark.unit
class TestOtpExtraction:
    def test_extracts_english_verification_code(self) -> None:
        text = "Your Microsoft account verification code is 123456. Do not share it."
        assert extract_otp(text) == "123456"

    def test_extracts_vietnamese_code_and_preserves_leading_zero(self) -> None:
        text = "Mã xác minh của bạn là 012345. Vui lòng không chia sẻ mã này."
        assert extract_otp(text) == "012345"

    def test_extracts_chinese_code(self) -> None:
        text = "您的验证码是 654321, 请勿泄露此代码。"
        assert extract_otp(text) == "654321"

    def test_extracts_traditional_chinese_code(self) -> None:
        text = "您的驗證碼是 246810, 請勿洩露。"
        assert extract_otp(text) == "246810"

    def test_rejects_five_and_seven_digit_numbers(self) -> None:
        assert extract_otp("Your verification code is 12345.") is None
        assert extract_otp("Your verification code is 1234567.") is None

    def test_rejects_six_digits_without_otp_context(self) -> None:
        assert extract_otp("Order 123456 has shipped yesterday.") is None

    def test_rejects_calendar_date_without_otp_context(self) -> None:
        assert extract_otp("Report generated on 2026-11-10 for 150000.") is None

    def test_ambiguous_multiple_codes_are_rejected(self) -> None:
        text = "Your verification code is 111111 or maybe 222222."
        assert extract_otp(text) is None

    def test_repeated_same_code_is_not_ambiguous(self) -> None:
        text = "Verification code 333333. Use 333333 to continue."
        assert extract_otp(text) == "333333"

    def test_numeric_order_reference_does_not_win_over_otp(self) -> None:
        text = "Order 123456 has shipped. Your verification code is 777777."
        assert extract_otp(text) == "777777"

    def test_html_body_is_stripped(self) -> None:
        html = "<html><body><p>Your security code is <b>876543</b></p></body></html>"
        assert extract_otp(html) == "876543"

    def test_script_content_is_ignored(self) -> None:
        html = (
            "<html><script>var code = '111111';</script>"
            "<body>Your verification code is 222222</body></html>"
        )
        assert extract_otp(html) == "222222"


@pytest.mark.unit
class TestSenderFilter:
    def test_accepts_exact_microsoft_domain(self) -> None:
        assert is_allowed_sender("Microsoft <accountprotection@accountprotection.microsoft.com>")

    def test_accepts_uppercase_and_trailing_dot(self) -> None:
        assert is_allowed_sender("ACCOUNTPROTECTION@ACCOUNTPROTECTION.MICROSOFT.COM.")

    def test_rejects_forged_suffix_domain(self) -> None:
        assert not is_allowed_sender(
            "Microsoft <accountprotection@accountprotection.microsoft.com.attacker.tld>"
        )

    def test_rejects_lookalike_domain(self) -> None:
        assert not is_allowed_sender("Evil <accountprotection@accountprotection-microsft.com>")

    def test_rejects_empty_or_malformed_header(self) -> None:
        assert not is_allowed_sender("")
        assert not is_allowed_sender("Microsoft account team")


@pytest.mark.unit
class TestMessageDate:
    def test_parses_offset_date_into_utc(self) -> None:
        parsed = parse_message_date("Tue, 10 Nov 2026 10:30:00 +0700")
        assert parsed == datetime(2026, 11, 10, 3, 30, 0, tzinfo=UTC)

    def test_rejects_missing_or_malformed_date(self) -> None:
        assert parse_message_date(None) is None
        assert parse_message_date("not a date") is None

    def test_rejects_date_without_timezone(self) -> None:
        assert parse_message_date("Tue, 10 Nov 2026 10:30:00 -0000") is None

    def test_boundary_is_inclusive_at_minus_thirty_seconds(self) -> None:
        boundary = REQUESTED_AT - timedelta(seconds=30)
        assert is_date_within_window(boundary, REQUESTED_AT, now=REQUESTED_AT)

    def test_message_just_before_boundary_is_rejected(self) -> None:
        too_old = REQUESTED_AT - timedelta(seconds=30.5)
        assert not is_date_within_window(too_old, REQUESTED_AT, now=REQUESTED_AT)

    def test_future_message_within_clock_skew_is_accepted(self) -> None:
        future = REQUESTED_AT + timedelta(seconds=120)
        assert is_date_within_window(future, REQUESTED_AT, now=REQUESTED_AT)

    def test_far_future_message_is_rejected(self) -> None:
        future = REQUESTED_AT + timedelta(seconds=301)
        assert not is_date_within_window(future, REQUESTED_AT, now=REQUESTED_AT)

    def test_naive_message_date_is_rejected(self) -> None:
        naive = datetime(2026, 11, 10, 12, 0, 0)
        assert not is_date_within_window(naive, REQUESTED_AT, now=REQUESTED_AT)


@pytest.mark.unit
class TestMimeDecoding:
    def test_plain_text_is_preferred_over_html(self) -> None:
        message = EmailMessage()
        message["From"] = f"Microsoft <accountprotection@{MICROSOFT_SENDER_DOMAIN}>"
        message["Date"] = format_datetime(REQUESTED_AT)
        message.set_content("Your verification code is 111111")
        message.add_alternative(
            "<html><body>Your verification code is 222222</body></html>",
            subtype="html",
        )
        decoded = decode_email(message.as_bytes())
        assert "111111" in extract_text_body(decoded)
        assert extract_otp_from_message(decoded) == "111111"

    def test_html_only_body_falls_back_to_stripped_text(self) -> None:
        message = EmailMessage()
        message["From"] = f"Microsoft <accountprotection@{MICROSOFT_SENDER_DOMAIN}>"
        message["Date"] = format_datetime(REQUESTED_AT)
        message.set_content(
            "<html><body><p>Your security code is 333333</p></body></html>",
            subtype="html",
        )
        decoded = decode_email(message.as_bytes())
        assert extract_otp_from_message(decoded) == "333333"

    def test_base64_utf8_body_is_decoded(self) -> None:
        message = EmailMessage()
        message["From"] = f"Microsoft <accountprotection@{MICROSOFT_SENDER_DOMAIN}>"
        message["Date"] = format_datetime(REQUESTED_AT)
        message.set_content(
            "Mã xác minh của bạn là 012345",
            charset="utf-8",
            cte="base64",
        )
        decoded = decode_email(message.as_bytes())
        assert extract_otp_from_message(decoded) == "012345"

    def test_attachment_body_is_ignored(self) -> None:
        message = EmailMessage()
        message["From"] = f"Microsoft <accountprotection@{MICROSOFT_SENDER_DOMAIN}>"
        message["Date"] = format_datetime(REQUESTED_AT)
        message.set_content("Your verification code is 444444")
        message.add_attachment(
            b"Your verification code is 555555",
            maintype="text",
            subtype="plain",
            filename="fake.txt",
        )
        decoded = decode_email(message.as_bytes())
        assert extract_otp_from_message(decoded) == "444444"

    def test_raw_email_helper_decodes_body(self) -> None:
        raw = _raw_email("Your verification code is 654321")
        assert extract_otp_from_raw_email(raw) == "654321"

    def test_strip_html_removes_tags_and_scripts(self) -> None:
        html = "<style>.x{}</style><div>Hello<br>World</div><script>alert(1)</script>"
        text = strip_html(html)
        assert "Hello" in text
        assert "World" in text
        assert "alert" not in text

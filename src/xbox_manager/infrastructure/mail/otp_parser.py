"""MIME decoding, sender/date validation, and multilingual OTP extraction."""

import re
import unicodedata
from datetime import UTC, datetime, timedelta
from email import policy
from email.message import Message
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from html.parser import HTMLParser

MICROSOFT_SENDER_DOMAIN = "accountprotection.microsoft.com"
MICROSOFT_SENDER_ADDRESS = "accountprotection@accountprotection.microsoft.com"
DEFAULT_DATE_GRACE_SECONDS = 30.0
DEFAULT_CLOCK_SKEW_SECONDS = 300.0
MAX_MESSAGE_BYTES = 2_000_000

OTP_PATTERN = re.compile(r"(?<!\d)(\d{6})(?!\d)")

_STRONG_OTP_KEYWORDS = (
    "verification code",
    "security code",
    "one-time code",
    "one time code",
    "single-use code",
    "verify your email",
    "account security code",
    "ma xac minh",
    "ma xac nhan",
    "ma bao mat",
    "ma otp",
    "ma dung mot lan",
    "验证码",
    "驗證碼",
    "安全代码",
    "安全碼",
    "一次性密码",
    "驗證代碼",
    "动态密码",
)

_WEAK_OTP_KEYWORDS = (
    "code",
    "otp",
    "verify",
    "verification",
    "security",
    "xac minh",
    "xac nhan",
    "bao mat",
    "验证",
    "驗證",
    "代码",
    "代碼",
    "密码",
    "密碼",
)

_NEGATIVE_CONTEXT_KEYWORDS = (
    "order",
    "reference",
    "invoice",
    "ticket",
    "phone",
    "amount",
    "total",
    "balance",
    "postal",
    "zip",
    "ma don",
    "so don",
    "订单",
    "订单号",
    "金额",
    "电话",
)

_BLOCK_TAGS = frozenset(
    {
        "br",
        "p",
        "div",
        "tr",
        "li",
        "ul",
        "ol",
        "table",
        "td",
        "th",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "section",
        "article",
    }
)

_SKIP_TAGS = frozenset({"script", "style", "head", "title"})


class _HtmlTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if lowered in _BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in _SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if lowered in _BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._chunks.append(data)

    def get_text(self) -> str:
        return "".join(self._chunks)


def strip_html(value: str) -> str:
    parser = _HtmlTextExtractor()
    try:
        parser.feed(value)
        parser.close()
    except (ValueError, AssertionError):
        return re.sub(r"<[^>]+>", " ", value)
    return parser.get_text()


def parse_message_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed is None or parsed.tzinfo is None:
        return None
    return parsed.astimezone(UTC)


def is_allowed_sender(
    from_header: str,
    allowed_domains: tuple[str, ...] = (MICROSOFT_SENDER_DOMAIN,),
    allowed_addresses: tuple[str, ...] = (MICROSOFT_SENDER_ADDRESS,),
) -> bool:
    if not from_header or not from_header.strip():
        return False
    _, address = parseaddr(from_header)
    if "@" not in address:
        return False
    normalized = address.strip().lower()
    local_part, _, domain = normalized.rpartition("@")
    if not local_part:
        return False
    domain = domain.rstrip(".")
    allowed_domain_set = {item.strip().lower().rstrip(".") for item in allowed_domains}
    allowed_address_set = {item.strip().lower() for item in allowed_addresses}
    return domain in allowed_domain_set or normalized in allowed_address_set


def is_date_within_window(
    message_date: datetime | None,
    requested_at: datetime,
    grace_seconds: float = DEFAULT_DATE_GRACE_SECONDS,
    clock_skew_seconds: float = DEFAULT_CLOCK_SKEW_SECONDS,
    now: datetime | None = None,
) -> bool:
    if message_date is None:
        return False
    if message_date.tzinfo is None:
        return False
    message_utc = message_date.astimezone(UTC)
    requested_utc = (
        requested_at.replace(tzinfo=UTC)
        if requested_at.tzinfo is None
        else requested_at.astimezone(UTC)
    )
    current_utc = datetime.now(UTC) if now is None else now.astimezone(UTC)
    lower_bound = requested_utc - timedelta(seconds=grace_seconds)
    upper_bound = current_utc + timedelta(seconds=clock_skew_seconds)
    return lower_bound <= message_utc <= upper_bound


def decode_email(raw: bytes) -> Message:
    return BytesParser(policy=policy.default).parsebytes(raw)


def _decode_part(part: Message) -> str:
    get_content = getattr(part, "get_content", None)
    if callable(get_content):
        try:
            content = get_content()
            if isinstance(content, str):
                return content
        except (LookupError, UnicodeDecodeError, ValueError, AttributeError):
            pass
    payload = part.get_payload(decode=True)
    if isinstance(payload, bytes):
        charset = part.get_content_charset() or "utf-8"
        try:
            return payload.decode(charset, errors="replace")
        except LookupError:
            return payload.decode("utf-8", errors="replace")
    return ""


def extract_text_body(message: Message) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    if message.is_multipart():
        for part in message.walk():
            if part.is_multipart():
                continue
            disposition = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disposition:
                continue
            content_type = part.get_content_type().lower()
            if content_type == "text/plain":
                plain_parts.append(_decode_part(part))
            elif content_type == "text/html":
                html_parts.append(_decode_part(part))
    else:
        content_type = message.get_content_type().lower()
        if content_type == "text/html":
            html_parts.append(_decode_part(message))
        else:
            plain_parts.append(_decode_part(message))

    if plain_parts:
        return "\n".join(part for part in plain_parts if part)
    if html_parts:
        return strip_html("\n".join(part for part in html_parts if part))
    return ""


def _fold(value: str) -> str:
    decomposed = unicodedata.normalize("NFD", value)
    without_marks = "".join(
        character for character in decomposed if unicodedata.category(character) != "Mn"
    )
    return unicodedata.normalize("NFC", without_marks).lower()


def _score_candidate(folded_text: str, start: int, end: int) -> int:
    before = folded_text[max(0, start - 80) : start]
    after = folded_text[end : end + 40]
    context = before + " " + after
    score = 0
    if any(keyword in context for keyword in _STRONG_OTP_KEYWORDS):
        score += 5
    if any(keyword in context for keyword in _WEAK_OTP_KEYWORDS):
        score += 2
    if any(keyword in before[-40:] for keyword in _STRONG_OTP_KEYWORDS):
        score += 3
    if any(keyword in before[-30:] for keyword in _NEGATIVE_CONTEXT_KEYWORDS):
        score -= 4
    return score


def extract_otp(text: str) -> str | None:
    if not text:
        return None
    normalized = strip_html(text) if "<" in text and ">" in text else text
    folded = _fold(normalized)
    scored: list[tuple[int, str]] = []
    for match in OTP_PATTERN.finditer(normalized):
        code = match.group(1)
        score = _score_candidate(folded, match.start(), match.end())
        scored.append((score, code))
    if not scored:
        return None
    positive = [item for item in scored if item[0] > 0]
    if not positive:
        return None
    best_score = max(item[0] for item in positive)
    best_codes = {code for score, code in positive if score == best_score}
    if len(best_codes) != 1:
        return None
    return best_codes.pop()


def extract_otp_from_message(message: Message) -> str | None:
    return extract_otp(extract_text_body(message))


def extract_otp_from_raw_email(raw: bytes) -> str | None:
    return extract_otp_from_message(decode_email(raw))

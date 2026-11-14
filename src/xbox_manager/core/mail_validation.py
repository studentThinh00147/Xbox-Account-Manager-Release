"""Validation and normalization helpers for mail server configuration."""

import ipaddress
import re

from xbox_manager.core.exceptions import ValidationError

MAX_DOMAIN_LENGTH = 253
MAX_LABEL_LENGTH = 63
MIN_LABEL_LENGTH = 1
MIN_PORT = 1
MAX_PORT = 65535
DEFAULT_IMAP_PORT = 993
DEFAULT_IMAP_HOST_TEMPLATE = "mail.{domain}"

_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
_HOST_LABEL_RE = _DOMAIN_LABEL_RE


def _to_ascii(value: str) -> str:
    if value.isascii():
        return value
    try:
        return value.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValidationError("Tên miền chứa ký tự không hợp lệ.") from exc


def normalize_domain(raw: str) -> str:
    """Normalize a domain to lowercase ASCII without a trailing dot."""
    return _to_ascii(raw.strip().lower()).rstrip(".")


def validate_domain(domain: str) -> None:
    """Validate a normalized domain name against RFC-style label rules."""
    if not domain:
        raise ValidationError("Tên miền không được để trống.")
    if len(domain) > MAX_DOMAIN_LENGTH:
        raise ValidationError("Tên miền không được vượt quá 253 ký tự.")
    if "@" in domain or "/" in domain or ":" in domain:
        raise ValidationError("Tên miền không được chứa ký tự đặc biệt.")
    if any(character.isspace() for character in domain):
        raise ValidationError("Tên miền không được chứa khoảng trắng.")
    labels = domain.split(".")
    if len(labels) < 2:
        raise ValidationError("Tên miền phải có ít nhất một dấu chấm.")
    for label in labels:
        if not MIN_LABEL_LENGTH <= len(label) <= MAX_LABEL_LENGTH:
            raise ValidationError("Mỗi phần của tên miền phải từ 1 đến 63 ký tự.")
        if _DOMAIN_LABEL_RE.match(label) is None:
            raise ValidationError("Tên miền không hợp lệ.")
    if labels[-1].isdigit():
        raise ValidationError("Phần mở rộng của tên miền không được chỉ gồm chữ số.")


def normalize_host(raw: str) -> str:
    """Normalize a host name or IP literal to lowercase without brackets."""
    normalized = _to_ascii(raw.strip().lower()).rstrip(".")
    if normalized.startswith("[") and normalized.endswith("]"):
        return normalized[1:-1]
    return normalized


def validate_host(host: str) -> None:
    """Validate a host name or IPv4/IPv6 literal."""
    if not host:
        raise ValidationError("Máy chủ IMAP không được để trống.")
    try:
        ipaddress.ip_address(host)
        return
    except ValueError:
        pass
    if "@" in host or "/" in host or ":" in host:
        raise ValidationError("Máy chủ IMAP không được chứa giao thức, đường dẫn hoặc cổng.")
    if any(character.isspace() for character in host):
        raise ValidationError("Máy chủ IMAP không được chứa khoảng trắng.")
    if len(host) > MAX_DOMAIN_LENGTH:
        raise ValidationError("Máy chủ IMAP không được vượt quá 253 ký tự.")
    labels = host.split(".")
    for label in labels:
        if not MIN_LABEL_LENGTH <= len(label) <= MAX_LABEL_LENGTH:
            raise ValidationError("Mỗi phần của máy chủ IMAP phải từ 1 đến 63 ký tự.")
        if _HOST_LABEL_RE.match(label) is None:
            raise ValidationError("Máy chủ IMAP không hợp lệ.")


def validate_port(port: int) -> None:
    """Validate an IMAP port number."""
    if not isinstance(port, int) or isinstance(port, bool):
        raise ValidationError("Cổng IMAP phải là số nguyên.")
    if not MIN_PORT <= port <= MAX_PORT:
        raise ValidationError("Cổng IMAP phải nằm trong khoảng 1-65535.")


def default_host_for_domain(domain: str) -> str:
    """Return the conventional IMAP host for a domain."""
    return DEFAULT_IMAP_HOST_TEMPLATE.format(domain=normalize_domain(domain))

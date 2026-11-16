"""Static registry of common IMAP provider profiles."""

from collections.abc import Sequence
from dataclasses import dataclass

from xbox_manager.core.dto import DiscoveryConfidence, MailHostProposalDTO
from xbox_manager.core.mail_validation import (
    DEFAULT_IMAP_PORT,
    default_host_for_domain,
    normalize_domain,
)


@dataclass(slots=True, frozen=True)
class MailProviderProfile:
    name: str
    domains: frozenset[str]
    mail_host: str
    port: int = DEFAULT_IMAP_PORT
    use_ssl: bool = True
    confidence: DiscoveryConfidence = DiscoveryConfidence.HIGH
    note: str | None = None


DEFAULT_PROVIDER_PROFILES: tuple[MailProviderProfile, ...] = (
    MailProviderProfile(
        name="Gmail",
        domains=frozenset({"gmail.com", "googlemail.com"}),
        mail_host="imap.gmail.com",
    ),
    MailProviderProfile(
        name="Microsoft",
        domains=frozenset({"outlook.com", "hotmail.com", "live.com", "msn.com"}),
        mail_host="outlook.office365.com",
    ),
    MailProviderProfile(
        name="Yahoo",
        domains=frozenset({"yahoo.com", "yahoo.co.uk", "ymail.com", "rocketmail.com"}),
        mail_host="imap.mail.yahoo.com",
    ),
    MailProviderProfile(
        name="iCloud",
        domains=frozenset({"icloud.com", "me.com", "mac.com"}),
        mail_host="imap.mail.me.com",
    ),
    MailProviderProfile(
        name="AOL",
        domains=frozenset({"aol.com"}),
        mail_host="imap.aol.com",
    ),
    MailProviderProfile(
        name="Zoho",
        domains=frozenset({"zoho.com"}),
        mail_host="imap.zoho.com",
    ),
    MailProviderProfile(
        name="GMX",
        domains=frozenset({"gmx.com", "gmx.net"}),
        mail_host="imap.gmx.com",
    ),
    MailProviderProfile(
        name="Yandex",
        domains=frozenset({"yandex.com", "yandex.ru"}),
        mail_host="imap.yandex.com",
    ),
    MailProviderProfile(
        name="QQ Mail",
        domains=frozenset({"qq.com"}),
        mail_host="imap.qq.com",
    ),
    MailProviderProfile(
        name="NetEase",
        domains=frozenset({"163.com", "126.com"}),
        mail_host="imap.163.com",
    ),
    MailProviderProfile(
        name="Proton",
        domains=frozenset({"protonmail.com", "proton.me"}),
        mail_host="",
        confidence=DiscoveryConfidence.LOW,
        note="Cần Proton Mail Bridge để đọc IMAP.",
    ),
)


class MailProviderRegistry:
    """Map domains to known provider profiles and generic proposals."""

    def __init__(self, profiles: Sequence[MailProviderProfile] | None = None) -> None:
        source = DEFAULT_PROVIDER_PROFILES if profiles is None else profiles
        self._by_domain: dict[str, MailProviderProfile] = {
            domain: profile for profile in source for domain in profile.domains
        }

    def find_by_domain(self, domain: str) -> MailProviderProfile | None:
        return self._by_domain.get(normalize_domain(domain))

    def propose(self, domain: str) -> MailHostProposalDTO:
        normalized = normalize_domain(domain)
        profile = self.find_by_domain(normalized)
        if profile is not None:
            return MailHostProposalDTO(
                domain=normalized,
                mail_host=profile.mail_host,
                port=profile.port,
                use_ssl=profile.use_ssl,
                confidence=profile.confidence,
                provider_name=profile.name,
                requires_confirmation=profile.confidence != DiscoveryConfidence.HIGH,
                reason=profile.note,
            )
        return MailHostProposalDTO(
            domain=normalized,
            mail_host=default_host_for_domain(normalized),
            confidence=DiscoveryConfidence.MEDIUM,
            provider_name="Custom",
            requires_confirmation=True,
            reason="Chưa nhận diện được nhà cung cấp; cần xác nhận host trước khi lưu.",
        )

"""Discovery of mailbox domains that have no IMAP server configuration."""

import logging
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime

from xbox_manager.core.dto import (
    DiscoveryConfidence,
    MailDomainDiscoveryReport,
    MailHostProposalDTO,
    MailServerConfig,
    UnconfiguredMailDomainDTO,
)
from xbox_manager.core.exceptions import AppError
from xbox_manager.core.protocols import MailServerConfigRepositoryProtocol
from xbox_manager.core.sanitizer import mask_email
from xbox_manager.infrastructure.mail.provider_registry import MailProviderRegistry

logger = logging.getLogger("xbox_manager.mail_config")


class MailDomainDiscoveryService:
    """Build configuration proposals for mailbox domains imported by the user."""

    def __init__(
        self,
        repository: MailServerConfigRepositoryProtocol,
        provider_registry: MailProviderRegistry | None = None,
        auto_create_high_confidence: bool = True,
    ) -> None:
        self._repository = repository
        self._registry = provider_registry or MailProviderRegistry()
        self._auto_create_high_confidence = auto_create_high_confidence

    def proposals_for_domains(self, domains: Sequence[str]) -> list[MailHostProposalDTO]:
        return [self._registry.propose(domain) for domain in domains]

    def build_report(self, auto_create: bool | None = None) -> MailDomainDiscoveryReport:
        raw_domains = self._repository.list_unconfigured_domains()
        unconfigured = [
            UnconfiguredMailDomainDTO(
                domain=item.domain,
                credential_count=item.credential_count,
                sample_mailbox=(
                    mask_email(item.sample_mailbox) if item.sample_mailbox is not None else None
                ),
            )
            for item in raw_domains
        ]
        counts = {item.domain: item.credential_count for item in unconfigured}
        proposals = [
            replace(proposal, credential_count=counts.get(proposal.domain, 0))
            for proposal in self.proposals_for_domains([item.domain for item in unconfigured])
        ]
        should_auto_create = (
            self._auto_create_high_confidence if auto_create is None else auto_create
        )
        auto_created: list[MailServerConfig] = []
        if should_auto_create:
            auto_created = self._auto_create_proposals(proposals)
        auto_created_domains = {config.domain for config in auto_created}
        pending = [
            replace(proposal, auto_created=False, requires_confirmation=True)
            for proposal in proposals
            if proposal.domain not in auto_created_domains
        ]
        return MailDomainDiscoveryReport(
            scanned_at=datetime.now(UTC),
            unconfigured_domains=unconfigured,
            proposals=proposals,
            auto_created=auto_created,
            pending_confirmation=pending,
        )

    def _auto_create_proposals(
        self, proposals: Sequence[MailHostProposalDTO]
    ) -> list[MailServerConfig]:
        configs = [
            MailServerConfig(
                domain=proposal.domain,
                mail_host=proposal.mail_host,
                port=proposal.port,
                use_ssl=proposal.use_ssl,
                enabled=True,
            )
            for proposal in proposals
            if proposal.confidence == DiscoveryConfidence.HIGH and proposal.mail_host
        ]
        if not configs:
            return []
        try:
            return self._repository.insert_server_configs_ignore_existing(configs)
        except AppError:
            logger.warning(
                "Unable to auto-create mail server configurations during discovery.",
                exc_info=True,
            )
            return []

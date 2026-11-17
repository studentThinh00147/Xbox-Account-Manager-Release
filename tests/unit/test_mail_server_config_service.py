"""Unit tests for MailServerConfigService and domain discovery."""

import pytest

from tests.unit.mail_config_fakes import FakeMailProbe, FakeMailRepository
from xbox_manager.core.dto import (
    DiscoveryConfidence,
    MailProbeErrorCode,
    MailServerConfig,
    MailServerConfigInputDTO,
    UnconfiguredMailDomainDTO,
)
from xbox_manager.core.exceptions import (
    MailConfigConflictError,
    MailConfigNotFoundError,
    PersistenceError,
    ValidationError,
)
from xbox_manager.services.mail_domain_discovery_service import (
    MailDomainDiscoveryService,
)
from xbox_manager.services.mail_server_config_service import MailServerConfigService


def _service(
    repository: FakeMailRepository | None = None,
    probe: FakeMailProbe | None = None,
    discovery: MailDomainDiscoveryService | None = None,
) -> tuple[MailServerConfigService, FakeMailRepository, FakeMailProbe]:
    repo = repository or FakeMailRepository()
    mail_probe = probe or FakeMailProbe()
    return MailServerConfigService(repo, mail_probe, discovery=discovery), repo, mail_probe


def _input(
    domain: str = "example.test",
    host: str = "mail.example.test",
    port: int = 993,
    enabled: bool = True,
) -> MailServerConfigInputDTO:
    return MailServerConfigInputDTO(
        domain=domain,
        mail_host=host,
        port=port,
        enabled=enabled,
    )


@pytest.mark.unit
class TestMailServerConfigServiceRead:
    def test_list_configs_empty(self) -> None:
        service, _, _ = _service()

        assert service.list_configs() == []

    def test_list_configs_returns_items_sorted_and_filtered(self) -> None:
        repo = FakeMailRepository()
        repo.seed(MailServerConfig(domain="zeta.test", mail_host="mail.zeta.test"))
        repo.seed(MailServerConfig(domain="alpha.test", mail_host="mail.alpha.test"))
        repo.credential_counts["alpha.test"] = 4
        service, _, _ = _service(repo)

        items = service.list_configs()

        assert [item.domain for item in items] == ["alpha.test", "zeta.test"]
        assert items[0].credential_count == 4

        filtered = service.list_configs("  alpha  ")

        assert [item.domain for item in filtered] == ["alpha.test"]

    def test_get_config_returns_entity(self) -> None:
        repo = FakeMailRepository()
        stored = repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        service, _, _ = _service(repo)

        assert service.get_config(stored.id or 0) == stored

    def test_get_config_missing_raises(self) -> None:
        service, _, _ = _service()

        with pytest.raises(MailConfigNotFoundError):
            service.get_config(999)


@pytest.mark.unit
class TestMailServerConfigServiceWrite:
    def test_create_config_normalizes_and_persists(self) -> None:
        service, repo, _ = _service()

        created = service.create_config(_input(domain=" Example.TEST ", host=" MAIL.EXAMPLE.TEST "))

        assert created.id is not None
        assert created.domain == "example.test"
        assert created.mail_host == "mail.example.test"
        assert repo.create_calls == 1
        assert repo.list_server_configs() == [created]

    def test_create_config_duplicate_domain_raises(self) -> None:
        repo = FakeMailRepository()
        repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        service, _, _ = _service(repo)

        with pytest.raises(MailConfigConflictError):
            service.create_config(_input())

        assert repo.create_calls == 0
        assert len(repo.list_server_configs()) == 1

    def test_create_config_accepts_non_default_port(self) -> None:
        service, repo, _ = _service()

        created = service.create_config(_input(port=143))

        assert created.port == 143
        assert repo.list_server_configs()[0].port == 143

    @pytest.mark.parametrize("port", [0, 65536, -1])
    def test_create_config_rejects_invalid_port_before_repository(self, port: int) -> None:
        service, repo, _ = _service()

        with pytest.raises(ValidationError):
            service.create_config(_input(port=port))

        assert repo.create_calls == 0

    def test_create_config_rejects_host_with_scheme(self) -> None:
        service, repo, _ = _service()

        with pytest.raises(ValidationError):
            service.create_config(_input(host="imaps://mail.example.test"))

        assert repo.create_calls == 0

    def test_update_config_persists_changes(self) -> None:
        repo = FakeMailRepository()
        stored = repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        service, _, _ = _service(repo)

        updated = service.update_config(
            stored.id or 0,
            _input(host="imap.example.test", port=1993, enabled=False),
        )

        assert updated.id == stored.id
        assert updated.mail_host == "imap.example.test"
        assert updated.port == 1993
        assert not updated.enabled
        assert repo.update_calls == 1

    def test_update_config_missing_raises(self) -> None:
        service, _, _ = _service()

        with pytest.raises(MailConfigNotFoundError):
            service.update_config(999, _input())

    def test_update_config_conflicting_domain_raises(self) -> None:
        repo = FakeMailRepository()
        first = repo.seed(MailServerConfig(domain="first.test", mail_host="mail.first.test"))
        repo.seed(MailServerConfig(domain="second.test", mail_host="mail.second.test"))
        service, _, _ = _service(repo)

        with pytest.raises(MailConfigConflictError):
            service.update_config(first.id or 0, _input(domain="second.test"))

    def test_update_config_allows_same_domain(self) -> None:
        repo = FakeMailRepository()
        stored = repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        service, _, _ = _service(repo)

        updated = service.update_config(
            stored.id or 0, _input(domain="example.test", host="imap.example.test")
        )

        assert updated.mail_host == "imap.example.test"

    def test_set_enabled_and_idempotence(self) -> None:
        repo = FakeMailRepository()
        stored = repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        service, _, _ = _service(repo)

        disabled = service.set_enabled(stored.id or 0, False)
        disabled_again = service.set_enabled(stored.id or 0, False)

        assert not disabled.enabled
        assert not disabled_again.enabled

    def test_set_enabled_missing_raises(self) -> None:
        service, _, _ = _service()

        with pytest.raises(MailConfigNotFoundError):
            service.set_enabled(999, False)

    def test_delete_config_removes_entity(self) -> None:
        repo = FakeMailRepository()
        stored = repo.seed(MailServerConfig(domain="example.test", mail_host="mail.example.test"))
        service, _, _ = _service(repo)

        service.delete_config(stored.id or 0)

        assert repo.list_server_configs() == []
        assert repo.delete_calls == 1

    def test_delete_config_missing_raises(self) -> None:
        service, _, _ = _service()

        with pytest.raises(MailConfigNotFoundError):
            service.delete_config(999)


@pytest.mark.unit
class TestMailServerConfigServiceConnection:
    def test_test_connection_calls_probe_with_normalized_values(self) -> None:
        service, _, probe = _service()

        result = service.test_connection(
            _input(domain="EXAMPLE.TEST", host="MAIL.EXAMPLE.TEST", port=1993)
        )

        assert result.ok
        assert probe.calls == [("mail.example.test", 1993)]

    def test_test_connection_invalid_input_does_not_probe(self) -> None:
        service, _, probe = _service()

        with pytest.raises(ValidationError):
            service.test_connection(_input(port=0))

        assert probe.calls == []

    def test_test_connection_probe_exception_returns_unknown(self) -> None:
        probe = FakeMailProbe()
        probe.error = RuntimeError("boom")
        service, _, _ = _service(probe=probe)

        result = service.test_connection(_input())

        assert not result.ok
        assert result.error_code == MailProbeErrorCode.UNKNOWN
        assert result.error_message is not None
        assert "boom" not in result.error_message


@pytest.mark.unit
class TestMailDomainDiscoveryService:
    def _discovery(self, repo: FakeMailRepository) -> MailDomainDiscoveryService:
        return MailDomainDiscoveryService(repo)

    def test_report_without_unconfigured_domains_is_empty(self) -> None:
        repo = FakeMailRepository()
        report = self._discovery(repo).build_report()

        assert report.unconfigured_domains == []
        assert report.proposals == []
        assert report.auto_created == []
        assert repo.insert_ignore_calls == 0

    def test_known_provider_is_auto_created(self) -> None:
        repo = FakeMailRepository()
        repo.unconfigured = [
            UnconfiguredMailDomainDTO(
                domain="gmail.com",
                credential_count=3,
                sample_mailbox="someone@gmail.com",
            )
        ]

        report = self._discovery(repo).build_report()

        assert len(report.auto_created) == 1
        assert report.auto_created[0].mail_host == "imap.gmail.com"
        assert report.pending_confirmation == []
        sample = report.unconfigured_domains[0].sample_mailbox
        assert sample is not None
        assert "someone@gmail.com" not in sample

    def test_unknown_domain_requires_confirmation(self) -> None:
        repo = FakeMailRepository()
        repo.unconfigured = [UnconfiguredMailDomainDTO(domain="hc0210.top", credential_count=50)]

        report = self._discovery(repo).build_report()

        assert report.auto_created == []
        assert len(report.pending_confirmation) == 1
        proposal = report.pending_confirmation[0]
        assert proposal.mail_host == "mail.hc0210.top"
        assert proposal.port == 993
        assert proposal.confidence == DiscoveryConfidence.MEDIUM
        assert proposal.credential_count == 50
        assert proposal.requires_confirmation

    def test_proton_domain_is_low_confidence_without_auto_create(self) -> None:
        repo = FakeMailRepository()
        repo.unconfigured = [UnconfiguredMailDomainDTO(domain="proton.me", credential_count=1)]

        report = self._discovery(repo).build_report()

        assert report.auto_created == []
        proposal = report.pending_confirmation[0]
        assert proposal.confidence == DiscoveryConfidence.LOW
        assert proposal.mail_host == ""

    def test_auto_create_can_be_disabled(self) -> None:
        repo = FakeMailRepository()
        repo.unconfigured = [UnconfiguredMailDomainDTO(domain="gmail.com", credential_count=1)]

        report = self._discovery(repo).build_report(auto_create=False)

        assert report.auto_created == []
        assert repo.insert_ignore_calls == 0
        assert report.pending_confirmation[0].confidence == DiscoveryConfidence.HIGH

    def test_auto_create_failure_does_not_break_report(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = FakeMailRepository()
        repo.unconfigured = [UnconfiguredMailDomainDTO(domain="gmail.com", credential_count=1)]

        def _raise(_configs: object) -> list[MailServerConfig]:
            raise PersistenceError("database unavailable")

        monkeypatch.setattr(repo, "insert_server_configs_ignore_existing", _raise)

        report = self._discovery(repo).build_report()

        assert report.auto_created == []
        assert len(report.pending_confirmation) == 1

    def test_service_discovery_report_returns_failure_result_when_probe_unused(self) -> None:
        repo = FakeMailRepository()
        repo.unconfigured = [UnconfiguredMailDomainDTO(domain="gmail.com", credential_count=1)]
        discovery = self._discovery(repo)
        service, _, _ = _service(repo, discovery=discovery)

        report = service.discovery_report()

        assert len(report.auto_created) == 1

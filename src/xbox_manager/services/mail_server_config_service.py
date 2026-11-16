"""Application use cases for managing IMAP server configuration."""

import logging
from datetime import UTC, datetime

from xbox_manager.core.dto import (
    MailConnectionTestResult,
    MailDomainDiscoveryReport,
    MailProbeErrorCode,
    MailProbeStage,
    MailServerConfig,
    MailServerConfigInputDTO,
    MailServerConfigListItemDTO,
)
from xbox_manager.core.exceptions import (
    MailConfigConflictError,
    MailConfigNotFoundError,
)
from xbox_manager.core.protocols import (
    MailConnectionProbeProtocol,
    MailDomainDiscoveryProtocol,
    MailServerConfigRepositoryProtocol,
)

logger = logging.getLogger("xbox_manager.mail_config")


class MailServerConfigService:
    """Coordinate CRUD, validation, connection checks, and discovery."""

    def __init__(
        self,
        repository: MailServerConfigRepositoryProtocol,
        probe: MailConnectionProbeProtocol,
        discovery: MailDomainDiscoveryProtocol | None = None,
        auto_create_known_providers: bool = True,
    ) -> None:
        self._repository = repository
        self._probe = probe
        self._discovery = discovery
        self._auto_create_known_providers = auto_create_known_providers

    def list_configs(self, query: str | None = None) -> list[MailServerConfigListItemDTO]:
        cleaned = query.strip() if query is not None and query.strip() else None
        return self._repository.list_server_config_items(cleaned)

    def get_config(self, config_id: int) -> MailServerConfig:
        config = self._repository.get_server_config(config_id)
        if config is None:
            raise MailConfigNotFoundError(
                f"Không tìm thấy cấu hình máy chủ mail có ID {config_id}."
            )
        return config

    def create_config(self, input_dto: MailServerConfigInputDTO) -> MailServerConfig:
        config = self._build_entity(input_dto)
        existing = self._repository.get_server_config_by_domain(config.domain)
        if existing is not None:
            raise MailConfigConflictError(f"Miền {config.domain} đã có cấu hình máy chủ mail.")
        return self._repository.create_server_config(config)

    def update_config(
        self, config_id: int, input_dto: MailServerConfigInputDTO
    ) -> MailServerConfig:
        current = self.get_config(config_id)
        config = self._build_entity(
            input_dto,
            config_id=config_id,
            created_at=current.created_at,
        )
        existing = self._repository.get_server_config_by_domain(config.domain)
        if existing is not None and existing.id != config_id:
            raise MailConfigConflictError(f"Miền {config.domain} đã có cấu hình máy chủ mail.")
        return self._repository.update_server_config(config)

    def set_enabled(self, config_id: int, enabled: bool) -> MailServerConfig:
        self.get_config(config_id)
        updated = self._repository.set_server_config_enabled(config_id, enabled)
        if updated is None:
            raise MailConfigNotFoundError(
                f"Không tìm thấy cấu hình máy chủ mail có ID {config_id}."
            )
        return updated

    def delete_config(self, config_id: int) -> None:
        self.get_config(config_id)
        if not self._repository.delete_server_config(config_id):
            raise MailConfigNotFoundError(
                f"Không tìm thấy cấu hình máy chủ mail có ID {config_id}."
            )

    def test_connection(self, input_dto: MailServerConfigInputDTO) -> MailConnectionTestResult:
        config = self._build_entity(input_dto)
        try:
            return self._probe.test(config.mail_host, config.port)
        except Exception:
            logger.debug("Unexpected connection probe failure", exc_info=True)
            return MailConnectionTestResult(
                ok=False,
                stage=MailProbeStage.DNS,
                latency_ms=None,
                error_code=MailProbeErrorCode.UNKNOWN,
                error_message="Không thể kiểm tra kết nối do lỗi không xác định.",
            )

    def discovery_report(self, auto_create: bool = True) -> MailDomainDiscoveryReport:
        if self._discovery is None:
            return MailDomainDiscoveryReport(
                scanned_at=datetime.now(UTC),
                unconfigured_domains=[],
                proposals=[],
                auto_created=[],
                pending_confirmation=[],
            )
        should_auto_create = auto_create and self._auto_create_known_providers
        return self._discovery.build_report(auto_create=should_auto_create)

    def _build_entity(
        self,
        input_dto: MailServerConfigInputDTO,
        config_id: int | None = None,
        created_at: datetime | None = None,
    ) -> MailServerConfig:
        now = datetime.now(UTC)
        return MailServerConfig(
            id=config_id,
            domain=input_dto.domain,
            mail_host=input_dto.mail_host,
            port=input_dto.port,
            use_ssl=input_dto.use_ssl,
            enabled=input_dto.enabled,
            created_at=created_at or now,
            updated_at=now,
        )

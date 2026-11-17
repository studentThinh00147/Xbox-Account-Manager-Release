"""Shared fakes for mail server configuration unit tests."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime

from xbox_manager.core.dto import (
    MailConnectionTestResult,
    MailProbeStage,
    MailServerConfig,
    MailServerConfigListItemDTO,
    UnconfiguredMailDomainDTO,
)
from xbox_manager.core.exceptions import MailConfigConflictError, MailConfigNotFoundError


class FakeMailRepository:
    def __init__(self) -> None:
        self._configs: dict[int, MailServerConfig] = {}
        self._next_id = 1
        self.credential_counts: dict[str, int] = {}
        self.unconfigured: list[UnconfiguredMailDomainDTO] = []
        self.create_calls = 0
        self.update_calls = 0
        self.delete_calls = 0
        self.insert_ignore_calls = 0

    def seed(self, config: MailServerConfig) -> MailServerConfig:
        config_id = config.id or self._next_id
        self._next_id = max(self._next_id, config_id + 1)
        stored = replace(config, id=config_id)
        self._configs[config_id] = stored
        return stored

    def get_server_config(self, config_id: int) -> MailServerConfig | None:
        return self._configs.get(config_id)

    def get_server_config_by_domain(self, domain: str) -> MailServerConfig | None:
        normalized = domain.strip().lower()
        return next(
            (config for config in self._configs.values() if config.domain == normalized),
            None,
        )

    def list_server_configs(self, enabled_only: bool = False) -> list[MailServerConfig]:
        configs = sorted(self._configs.values(), key=lambda item: item.domain)
        if enabled_only:
            return [config for config in configs if config.enabled]
        return configs

    def list_server_config_items(
        self, query: str | None = None
    ) -> list[MailServerConfigListItemDTO]:
        configs = self.list_server_configs()
        if query is not None and query.strip():
            needle = query.strip().lower()
            configs = [
                config
                for config in configs
                if needle in config.domain or needle in config.mail_host
            ]
        return [
            MailServerConfigListItemDTO(
                id=config.id or 0,
                domain=config.domain,
                mail_host=config.mail_host,
                port=config.port,
                use_ssl=config.use_ssl,
                enabled=config.enabled,
                credential_count=self.credential_counts.get(config.domain, 0),
                updated_at=config.updated_at,
            )
            for config in configs
        ]

    def list_unconfigured_domains(self) -> list[UnconfiguredMailDomainDTO]:
        return list(self.unconfigured)

    def count_credentials_by_domain(self, domain: str) -> int:
        return self.credential_counts.get(domain.strip().lower(), 0)

    def create_server_config(self, config: MailServerConfig) -> MailServerConfig:
        self.create_calls += 1
        if self.get_server_config_by_domain(config.domain) is not None:
            raise MailConfigConflictError(f"Miền {config.domain} đã có cấu hình máy chủ mail.")
        now = datetime.now(UTC)
        stored = replace(
            config,
            id=self._next_id,
            created_at=now,
            updated_at=now,
        )
        self._next_id += 1
        self._configs[stored.id or 0] = stored
        return stored

    def update_server_config(self, config: MailServerConfig) -> MailServerConfig:
        self.update_calls += 1
        if config.id is None or config.id not in self._configs:
            raise MailConfigNotFoundError("Không tìm thấy cấu hình.")
        existing = self.get_server_config_by_domain(config.domain)
        if existing is not None and existing.id != config.id:
            raise MailConfigConflictError(f"Miền {config.domain} đã có cấu hình máy chủ mail.")
        stored = replace(config, updated_at=datetime.now(UTC))
        self._configs[config.id] = stored
        return stored

    def set_server_config_enabled(self, config_id: int, enabled: bool) -> MailServerConfig | None:
        config = self._configs.get(config_id)
        if config is None:
            return None
        stored = replace(config, enabled=enabled, updated_at=datetime.now(UTC))
        self._configs[config_id] = stored
        return stored

    def delete_server_config(self, config_id: int) -> bool:
        self.delete_calls += 1
        return self._configs.pop(config_id, None) is not None

    def upsert_server_configs(self, configs: Sequence[MailServerConfig]) -> list[MailServerConfig]:
        stored: list[MailServerConfig] = []
        for config in configs:
            existing = self.get_server_config_by_domain(config.domain)
            if existing is None:
                stored.append(self.seed(config))
            else:
                stored.append(
                    replace(
                        config,
                        id=existing.id,
                        created_at=existing.created_at,
                        updated_at=datetime.now(UTC),
                    )
                )
                self._configs[existing.id or 0] = stored[-1]
        return stored

    def insert_server_configs_ignore_existing(
        self, configs: Sequence[MailServerConfig]
    ) -> list[MailServerConfig]:
        self.insert_ignore_calls += 1
        created: list[MailServerConfig] = []
        for config in configs:
            if self.get_server_config_by_domain(config.domain) is not None:
                continue
            created.append(self.seed(config))
        return created


class FakeMailProbe:
    def __init__(self, result: MailConnectionTestResult | None = None) -> None:
        self.result = result or MailConnectionTestResult(
            ok=True,
            stage=MailProbeStage.DONE,
            latency_ms=42,
        )
        self.calls: list[tuple[str, int]] = []
        self.error: Exception | None = None

    def test(self, host: str, port: int) -> MailConnectionTestResult:
        self.calls.append((host, port))
        if self.error is not None:
            raise self.error
        return self.result

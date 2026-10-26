"""Per-host cooldown tracking and Retry-After parsing for Microsoft endpoints."""

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

from xbox_manager.core.exceptions import AccessDeniedError, RateLimitedError

DEFAULT_COOLDOWN_SECONDS = 60.0
MAX_COOLDOWN_SECONDS = 3600.0


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """Parse delta-seconds or an HTTP-date Retry-After value into seconds."""
    if value is None:
        return None
    candidate = value.strip()
    if not candidate:
        return None
    try:
        seconds = float(candidate)
    except ValueError:
        seconds = None
    if seconds is not None:
        return seconds if seconds >= 0 else None
    try:
        parsed = parsedate_to_datetime(candidate)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    current = now or datetime.now(UTC)
    return max(0.0, (parsed - current).total_seconds())


@dataclass(slots=True)
class CooldownState:
    blocked_until: datetime
    status_code: int


class HostCooldownTracker:
    """Share server-directed cooldowns across every request to the same host."""

    def __init__(
        self,
        default_cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
        max_cooldown_seconds: float = MAX_COOLDOWN_SECONDS,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.default_cooldown_seconds = max(0.0, default_cooldown_seconds)
        self.max_cooldown_seconds = max(self.default_cooldown_seconds, max_cooldown_seconds)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._states: dict[str, CooldownState] = {}

    @staticmethod
    def host_from_target(target: str) -> str:
        parsed = urlparse(target)
        if parsed.scheme and parsed.netloc:
            return (parsed.hostname or "").lower()
        return target.strip().lower()

    def activate(
        self,
        target: str,
        retry_after: str | None = None,
        status_code: int = 429,
        now: datetime | None = None,
    ) -> float:
        host = self.host_from_target(target)
        current = now or self._clock()
        parsed_seconds = parse_retry_after(retry_after, now=current)
        seconds = parsed_seconds if parsed_seconds is not None else self.default_cooldown_seconds
        bounded_seconds = min(max(seconds, 0.0), self.max_cooldown_seconds)
        candidate = current + timedelta(seconds=bounded_seconds)
        existing = self._states.get(host)
        if existing is not None and existing.blocked_until > candidate:
            candidate = existing.blocked_until
            status_code = existing.status_code
        self._states[host] = CooldownState(blocked_until=candidate, status_code=status_code)
        return max(0.0, (candidate - current).total_seconds())

    def remaining_seconds(self, target: str, now: datetime | None = None) -> float:
        state = self._active_state(target, now)
        if state is None:
            return 0.0
        current = now or self._clock()
        return max(0.0, (state.blocked_until - current).total_seconds())

    def is_blocked(self, target: str, now: datetime | None = None) -> bool:
        return self._active_state(target, now) is not None

    def blocked_until(self, target: str, now: datetime | None = None) -> datetime | None:
        state = self._active_state(target, now)
        return state.blocked_until if state is not None else None

    def status_code(self, target: str, now: datetime | None = None) -> int | None:
        state = self._active_state(target, now)
        return state.status_code if state is not None else None

    def ensure_available(self, target: str, now: datetime | None = None) -> None:
        state = self._active_state(target, now)
        if state is None:
            return
        current = now or self._clock()
        retry_after = max(1, math.ceil((state.blocked_until - current).total_seconds()))
        if state.status_code == 403:
            raise AccessDeniedError(
                "Microsoft đang tạm chặn truy cập từ máy chủ này.",
                retry_after_seconds=retry_after,
            )
        raise RateLimitedError(
            "Microsoft đang tạm giới hạn tần suất yêu cầu.",
            retry_after_seconds=retry_after,
        )

    def clear(self, target: str | None = None) -> None:
        if target is None:
            self._states.clear()
            return
        self._states.pop(self.host_from_target(target), None)

    def _active_state(self, target: str, now: datetime | None) -> CooldownState | None:
        host = self.host_from_target(target)
        state = self._states.get(host)
        if state is None:
            return None
        current = now or self._clock()
        if state.blocked_until <= current:
            del self._states[host]
            return None
        return state

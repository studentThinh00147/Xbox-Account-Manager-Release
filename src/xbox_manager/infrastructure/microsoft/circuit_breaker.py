"""Account-level circuit breaker for repeated authentication failures."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

DEFAULT_FAILURE_THRESHOLD = 3
DEFAULT_COOLDOWN_SECONDS = 300.0


class AccountCircuitBreaker:
    """Stop repeated authentication attempts for an account after consecutive failures."""

    def __init__(
        self,
        failure_threshold: int = DEFAULT_FAILURE_THRESHOLD,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.failure_threshold = max(1, failure_threshold)
        self.cooldown_seconds = max(0.0, cooldown_seconds)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._failures: dict[str, int] = {}
        self._opened_until: dict[str, datetime] = {}

    def is_open(self, account_key: str) -> bool:
        return self._active_until(account_key) is not None

    def remaining_seconds(self, account_key: str) -> float:
        until = self._active_until(account_key)
        if until is None:
            return 0.0
        return max(0.0, (until - self._clock()).total_seconds())

    def record_failure(self, account_key: str) -> bool:
        failures = self._failures.get(account_key, 0) + 1
        self._failures[account_key] = failures
        if failures < self.failure_threshold:
            return False
        self._opened_until[account_key] = self._clock() + timedelta(seconds=self.cooldown_seconds)
        return True

    def record_success(self, account_key: str) -> None:
        self._failures.pop(account_key, None)
        self._opened_until.pop(account_key, None)

    def reset(self, account_key: str | None = None) -> None:
        if account_key is None:
            self._failures.clear()
            self._opened_until.clear()
            return
        self._failures.pop(account_key, None)
        self._opened_until.pop(account_key, None)

    def failure_count(self, account_key: str) -> int:
        return self._failures.get(account_key, 0)

    def _active_until(self, account_key: str) -> datetime | None:
        until = self._opened_until.get(account_key)
        if until is None:
            return None
        if until <= self._clock():
            self._opened_until.pop(account_key, None)
            self._failures.pop(account_key, None)
            return None
        return until

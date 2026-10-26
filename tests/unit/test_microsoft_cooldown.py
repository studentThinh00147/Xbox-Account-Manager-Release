"""Unit tests for host cooldown tracking, Retry-After parsing, and circuit breaking."""

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest

from xbox_manager.core.exceptions import AccessDeniedError, RateLimitedError
from xbox_manager.infrastructure.microsoft.circuit_breaker import AccountCircuitBreaker
from xbox_manager.infrastructure.microsoft.cooldown import HostCooldownTracker, parse_retry_after


class FixedClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def __call__(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


@pytest.mark.unit
class TestParseRetryAfter:
    def test_parses_delta_seconds(self) -> None:
        assert parse_retry_after("45") == 45.0

    def test_parses_fractional_delta_seconds(self) -> None:
        assert parse_retry_after("1.5") == 1.5

    def test_parses_http_date(self) -> None:
        now = datetime(2026, 10, 26, 12, 0, 0, tzinfo=UTC)
        retry_at = now + timedelta(seconds=90)
        value = format_datetime(retry_at, usegmt=True)

        assert parse_retry_after(value, now=now) == pytest.approx(90.0)

    def test_returns_zero_for_past_http_date(self) -> None:
        now = datetime(2026, 10, 26, 12, 0, 0, tzinfo=UTC)
        retry_at = now - timedelta(seconds=90)
        value = format_datetime(retry_at, usegmt=True)

        assert parse_retry_after(value, now=now) == 0.0

    @pytest.mark.parametrize("value", [None, "", "later", "-5", "Mon, 99 Xxx 2026"])
    def test_rejects_missing_or_malformed_values(self, value: str | None) -> None:
        assert parse_retry_after(value) is None


@pytest.mark.unit
class TestHostCooldownTracker:
    def test_activates_and_reports_remaining_time(self) -> None:
        clock = FixedClock(datetime(2026, 10, 26, 12, 0, 0, tzinfo=UTC))
        tracker = HostCooldownTracker(clock=clock)

        remaining = tracker.activate("https://login.live.com/path", retry_after="30")

        assert remaining == 30.0
        assert tracker.is_blocked("login.live.com") is True
        assert tracker.remaining_seconds("https://login.live.com/other") == 30.0

        clock.advance(31)
        assert tracker.is_blocked("login.live.com") is False
        assert tracker.blocked_until("login.live.com") is None

    def test_uses_default_when_retry_after_is_missing(self) -> None:
        tracker = HostCooldownTracker(default_cooldown_seconds=75)

        remaining = tracker.activate("https://login.live.com/")

        assert remaining == 75.0

    def test_clamps_excessive_retry_after(self) -> None:
        tracker = HostCooldownTracker(max_cooldown_seconds=600)

        remaining = tracker.activate("https://login.live.com/", retry_after="999999")

        assert remaining == 600.0

    def test_does_not_shorten_an_existing_cooldown(self) -> None:
        clock = FixedClock(datetime(2026, 10, 26, 12, 0, 0, tzinfo=UTC))
        tracker = HostCooldownTracker(clock=clock)

        tracker.activate("https://login.live.com/", retry_after="120")
        remaining = tracker.activate("https://login.live.com/", retry_after="10")

        assert remaining == 120.0

    def test_ensure_available_raises_rate_limited(self) -> None:
        tracker = HostCooldownTracker(default_cooldown_seconds=30)
        tracker.activate("https://login.live.com/", status_code=429)

        with pytest.raises(RateLimitedError) as error:
            tracker.ensure_available("https://login.live.com/")

        assert error.value.retry_after_seconds == 30

    def test_ensure_available_raises_access_denied(self) -> None:
        tracker = HostCooldownTracker(default_cooldown_seconds=30)
        tracker.activate("https://login.live.com/", status_code=403)

        with pytest.raises(AccessDeniedError) as error:
            tracker.ensure_available("https://login.live.com/")

        assert error.value.retry_after_seconds == 30

    def test_clear_removes_one_or_all_hosts(self) -> None:
        tracker = HostCooldownTracker()
        tracker.activate("https://login.live.com/", status_code=429)
        tracker.activate("https://account.microsoft.com/", status_code=403)

        tracker.clear("https://login.live.com/")

        assert tracker.is_blocked("https://login.live.com/") is False
        assert tracker.is_blocked("https://account.microsoft.com/") is True

        tracker.clear()

        assert tracker.is_blocked("https://account.microsoft.com/") is False


@pytest.mark.unit
class TestAccountCircuitBreaker:
    def test_opens_after_threshold_and_expires(self) -> None:
        clock = FixedClock(datetime(2026, 10, 26, 12, 0, 0, tzinfo=UTC))
        breaker = AccountCircuitBreaker(failure_threshold=2, cooldown_seconds=60, clock=clock)

        assert breaker.record_failure("gamer@outlook.com") is False
        assert breaker.record_failure("gamer@outlook.com") is True
        assert breaker.is_open("gamer@outlook.com") is True

        clock.advance(61)

        assert breaker.is_open("gamer@outlook.com") is False
        assert breaker.failure_count("gamer@outlook.com") == 0

    def test_success_resets_failures(self) -> None:
        breaker = AccountCircuitBreaker(failure_threshold=2, cooldown_seconds=60)

        breaker.record_failure("gamer@outlook.com")
        breaker.record_success("gamer@outlook.com")

        assert breaker.failure_count("gamer@outlook.com") == 0
        assert breaker.record_failure("gamer@outlook.com") is False

    def test_reset_clears_all_accounts(self) -> None:
        breaker = AccountCircuitBreaker(failure_threshold=1, cooldown_seconds=60)
        breaker.record_failure("one@outlook.com")
        breaker.record_failure("two@outlook.com")

        breaker.reset()

        assert breaker.is_open("one@outlook.com") is False
        assert breaker.is_open("two@outlook.com") is False

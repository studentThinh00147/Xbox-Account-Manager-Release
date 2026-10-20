"""Unit tests for Time Utilities (UTC ISO-8601 formatting and freshness checks)."""

from datetime import UTC, datetime, timedelta

import pytest

from xbox_manager.utils.time_utils import (
    is_fresh,
    now_utc,
    parse_iso8601_utc,
    to_iso8601_utc,
)


@pytest.mark.unit
class TestTimeUtils:
    """Verify UTC ISO-8601 conversions and freshness logic."""

    def test_now_utc_is_timezone_aware(self) -> None:
        dt = now_utc()
        assert dt.tzinfo == UTC

    def test_to_iso8601_utc_formatting(self) -> None:
        dt = datetime(2026, 10, 20, 15, 30, 45, tzinfo=UTC)
        formatted = to_iso8601_utc(dt)
        assert formatted == "2026-10-20T15:30:45Z"

    def test_to_iso8601_utc_none_handling(self) -> None:
        assert to_iso8601_utc(None) is None

    def test_round_trip_parse_and_format(self) -> None:
        original_str = "2026-10-20T12:00:00Z"
        dt = parse_iso8601_utc(original_str)
        assert dt is not None
        assert dt.tzinfo == UTC
        assert to_iso8601_utc(dt) == original_str

    def test_parse_invalid_iso_returns_none(self) -> None:
        assert parse_iso8601_utc("not-a-datetime") is None
        assert parse_iso8601_utc(None) is None

    def test_is_fresh_calculation(self) -> None:
        now = datetime(2026, 10, 20, 12, 0, 0, tzinfo=UTC)

        # Updated 2 hours ago -> Fresh
        fresh_dt = now - timedelta(hours=2)
        assert is_fresh(fresh_dt, freshness_hours=24, current_time=now) is True

        # Updated 25 hours ago -> Stale
        stale_dt = now - timedelta(hours=25)
        assert is_fresh(stale_dt, freshness_hours=24, current_time=now) is False

        # None -> Stale
        assert is_fresh(None, freshness_hours=24, current_time=now) is False

        # Future timestamp -> Not fresh (invalid / clock drift)
        future_dt = now + timedelta(hours=1)
        assert is_fresh(future_dt, freshness_hours=24, current_time=now) is False

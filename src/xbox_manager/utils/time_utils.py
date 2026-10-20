"""Time handling utilities for consistent UTC ISO-8601 formatting and freshness checks."""

from datetime import UTC, datetime


def now_utc() -> datetime:
    """Return current timezone-aware UTC datetime."""
    return datetime.now(UTC)


def to_iso8601_utc(dt: datetime | None) -> str | None:
    """Format timezone-aware or naive datetime to UTC ISO-8601 string (YYYY-MM-DDTHH:MM:SSZ)."""
    if dt is None:
        return None
    utc_dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso8601_utc(dt_str: str | None) -> datetime | None:
    """Parse ISO-8601 string to timezone-aware UTC datetime."""
    if not dt_str:
        return None
    try:
        clean_str = dt_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean_str)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except (ValueError, TypeError):
        return None


def is_fresh(
    updated_at: datetime | None,
    freshness_hours: int = 24,
    current_time: datetime | None = None,
) -> bool:
    """Check if snapshot timestamp is within freshness threshold (TechSpec §6)."""
    if updated_at is None:
        return False
    now = current_time or now_utc()
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=UTC)
    age_seconds = (now - updated_at).total_seconds()
    return 0 <= age_seconds < (freshness_hours * 3600)

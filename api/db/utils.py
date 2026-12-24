"""Database utility functions and constants."""

from datetime import UTC, datetime


def utc_now() -> datetime:
    """Get current UTC time (timezone-aware)."""
    return datetime.now(UTC)


def ensure_utc(dt: datetime) -> datetime:
    """Attach UTC to a datetime that carries no time zone.

    For a UTC timestamp written as text without an offset. An aware value is returned as it
    is, not converted.

    :param dt: datetime object (may be naive or aware)
    :return: timezone-aware datetime
    """
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt

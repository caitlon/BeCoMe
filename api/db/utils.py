"""Database utility functions and constants."""

from datetime import UTC, datetime


def utc_now() -> datetime:
    """Get current UTC time (timezone-aware)."""
    return datetime.now(UTC)

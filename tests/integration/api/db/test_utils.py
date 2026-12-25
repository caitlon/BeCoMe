"""Tests for database utility functions."""

from datetime import UTC, datetime

from api.db.utils import utc_now


class TestUtcNow:
    """Tests for utc_now utility function."""

    def test_returns_timezone_aware_datetime(self):
        """
        GIVEN utc_now function
        WHEN called
        THEN returns datetime with UTC timezone
        """
        # WHEN
        result = utc_now()

        # THEN
        assert result.tzinfo is not None
        assert result.tzinfo == UTC

    def test_returns_current_time_approximately(self):
        """
        GIVEN utc_now function
        WHEN called
        THEN returns time within reasonable range of actual current time
        """
        # GIVEN
        before = datetime.now(UTC)

        # WHEN
        result = utc_now()

        # THEN
        after = datetime.now(UTC)
        assert before <= result <= after

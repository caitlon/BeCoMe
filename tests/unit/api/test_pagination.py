"""Tests for the shared bounded pagination dependency."""

import re
from base64 import urlsafe_b64decode
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import pytest

from api.pagination import MAX_PAGE_SIZE, ListCursor, PaginationParams

_ROW = UUID("0f8fad5b-d9cb-469f-a165-70867728950e")

_PROJECT_LIST_CHECK = (
    Path(__file__).resolve().parents[3]
    / "frontend/src/components/assistant/projects-left-meanwhile.ts"
)


class TestPaginationParams:
    """PaginationParams defaults to the first full page and caps the page size."""

    def test_defaults_to_first_full_page(self):
        params = PaginationParams()
        assert params.limit == MAX_PAGE_SIZE
        assert params.offset == 0

    def test_clamps_oversized_limit_to_max(self):
        params = PaginationParams(limit=MAX_PAGE_SIZE * 10)
        assert params.limit == MAX_PAGE_SIZE

    def test_keeps_a_limit_below_the_cap(self):
        params = PaginationParams(limit=5, offset=20)
        assert params.limit == 5
        assert params.offset == 20


class TestListCursor:
    """The value that names a row's place in a list."""

    def test_the_value_holds_the_utc_time_to_the_microsecond_and_the_id(self):
        """
        GIVEN a position whose time is written five hours east of UTC
        WHEN it is encoded
        THEN the value is unpadded base64url of the UTC time, a bar and the id
        """
        # GIVEN
        moment = datetime(2026, 1, 2, 8, 4, 5, 6, tzinfo=timezone(timedelta(hours=5)))

        # WHEN
        value = ListCursor(moment, _ROW).encode()

        # THEN
        assert "=" not in value
        text = urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode()
        assert text == f"2026-01-02T03:04:05.000006+00:00|{_ROW}"

    @pytest.mark.parametrize(
        "moment",
        [
            pytest.param(datetime.min.replace(tzinfo=UTC), id="first-instant"),
            pytest.param(datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC), id="whole-second"),
            pytest.param(datetime.max.replace(tzinfo=UTC), id="last-instant"),
        ],
    )
    def test_decode_returns_the_encoded_position(self, moment):
        """
        GIVEN a position
        WHEN its value is decoded
        THEN the same position comes back
        """
        # GIVEN
        position = ListCursor(moment, _ROW)

        # WHEN
        decoded = ListCursor.decode(position.encode())

        # THEN
        assert decoded == position


def test_the_web_app_asks_for_no_more_projects_than_one_page_holds():
    """
    GIVEN the web app takes a project list shorter than the limit it asked for as complete
    WHEN that limit is read from its TypeScript source
    THEN one page can hold it, so the API never shortens a full list to look complete
    """
    source = _PROJECT_LIST_CHECK.read_text(encoding="utf-8")

    declared = re.findall(r"^const PROJECT_LIST_LIMIT = (\d+);$", source, re.MULTILINE)

    assert len(declared) == 1
    assert int(declared[0]) <= MAX_PAGE_SIZE

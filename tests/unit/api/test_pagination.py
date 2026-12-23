"""Tests for the shared bounded pagination dependency."""

import re
from pathlib import Path

from api.pagination import MAX_PAGE_SIZE, PaginationParams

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

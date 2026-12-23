"""Tests for the citation shapes that the citation check and the chat panel read alike.

The shapes are in ``tests/shared/assistant_citation_shapes.json``, which the frontend test
``AssistantMarkdown.citationShapes.test.tsx`` reads too. It renders each shape with the chat panel
and asserts the markers the panel draws. This file asserts that the check reads the same source
numbers in the answer as it is written.
"""

import json
from pathlib import Path

import pytest

from api.assistant.agent.checks import cited_numbers

_FIXTURE = Path(__file__).resolve().parents[4] / "shared" / "assistant_citation_shapes.json"
_SHAPES = json.loads(_FIXTURE.read_text(encoding="utf-8"))["shapes"]


class TestCitationShapes:
    """The check cites the numbers the panel draws."""

    def test_reads_the_shared_file(self):
        """
        GIVEN the shared file
        WHEN it is read
        THEN it holds shapes with ids of their own
        """
        assert len(_SHAPES) > 20
        assert len({shape["id"] for shape in _SHAPES}) == len(_SHAPES)

    @pytest.mark.parametrize("shape", _SHAPES, ids=[shape["id"] for shape in _SHAPES])
    def test_the_check_cites_the_drawn_markers(self, shape):
        """
        GIVEN an answer of the shared file
        WHEN its citations are read
        THEN they are the numbers the panel draws as markers
        """
        assert cited_numbers(shape["markdown"]) == set(shape["markers"])

"""Tests for the citation shapes that the citation check and the chat panel read alike.

The shapes are in ``tests/shared/assistant_citation_shapes.json``, which the frontend test
``AssistantMarkdown.citationShapes.test.tsx`` reads too. It renders each shape with the chat panel
and asserts the markers the panel draws. This file asserts that the check reads the same source
numbers in the answer as it is written, or the ``cited`` ones where it reads more than the panel
draws, and names the ``unknown`` brackets.
"""

import json
from pathlib import Path

import pytest

from api.assistant.agent.checks import check_citations, cited_numbers, unknown_citations

_FIXTURE = Path(__file__).resolve().parents[4] / "shared" / "assistant_citation_shapes.json"
_SHAPES = json.loads(_FIXTURE.read_text(encoding="utf-8"))["shapes"]


class TestCitationShapes:
    """The check cites the numbers the panel draws, and names the brackets with no source."""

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
        THEN they are the numbers the panel draws as markers, or those the shape says the
             check reads beyond them
        """
        assert cited_numbers(shape["markdown"]) == set(shape.get("cited", shape["markers"]))

    @pytest.mark.parametrize("shape", _SHAPES, ids=[shape["id"] for shape in _SHAPES])
    def test_the_check_names_the_brackets_with_no_source(self, shape):
        """
        GIVEN an answer of the shared file and its sources
        WHEN the brackets that name no source are read
        THEN they are those the shape says, as written, and the citation check passes exactly
             when there is none
        """
        sources = set(shape["sources"])

        unknown = unknown_citations(shape["markdown"], sources)

        assert unknown == shape.get("unknown", [])
        assert check_citations(shape["markdown"], sources) is (unknown == [])

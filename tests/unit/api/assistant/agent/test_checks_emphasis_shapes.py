"""Tests for the numbers beside underscores that the number check and the chat panel read alike.

The shapes are in ``tests/shared/assistant_emphasis_shapes.json``, which the frontend test
``AssistantMarkdown.emphasisShapes.test.tsx`` reads too. It renders each shape with the chat panel
(react-markdown, so micromark) and asserts whether the panel shows the number bare, or with an
underscore beside it, and which numbers its text shows on their own. This file asserts what the
number check reports for each shape with no grounding, and that it reports every number the panel
shows on its own, bar the ones the file exempts with a reason. A number the panel shows and the
check skips is one someone reads and the check does not, so a new shape goes in the file first.
"""

import json
from pathlib import Path

import pytest

from api.assistant.agent.checks import find_ungrounded_numbers

_FIXTURE = Path(__file__).resolve().parents[4] / "shared" / "assistant_emphasis_shapes.json"
_SHAPES = json.loads(_FIXTURE.read_text(encoding="utf-8"))["shapes"]


def test_the_file_holds_the_shapes():
    """
    GIVEN the shared file of shapes
    WHEN it is loaded
    THEN it holds at least 40 shapes, each with its own id and a known ``shown`` value, as the
         frontend test asserts (an empty list would leave the parametrized tests below with
         nothing to run)
    """
    ids = [shape["id"] for shape in _SHAPES]
    assert len(ids) >= 40
    assert len(set(ids)) == len(ids)
    assert {shape["shown"] for shape in _SHAPES} == {"bare", "underscore"}


@pytest.mark.parametrize("shape", _SHAPES, ids=[shape["id"] for shape in _SHAPES])
class TestSharedShapes:
    """Each shape of the shared file, read by the number check."""

    def test_the_check_reports_the_numbers_the_file_lists(self, shape):
        """
        GIVEN a shape with a number beside underscores
        WHEN the numbers are checked against no grounding
        THEN exactly the numbers the file lists are reported
        """
        assert find_ungrounded_numbers(shape["markdown"], []) == shape["reported"]

    def test_every_number_the_panel_shows_on_its_own_is_reported(self, shape):
        """
        GIVEN a shape and the numbers its rendered text shows standing on their own, with no
              underscore beside them
        WHEN the numbers are checked against no grounding
        THEN each of them is reported as written, except the numbers the file exempts with a
             reason (a title's number, a citation marker), and a bare shape shows at least one
             or says why none is in the panel's text
        """
        exempt = {each["number"] for each in shape.get("exempt", [])}
        shown = shape["shown_numbers"]
        reported = find_ungrounded_numbers(shape["markdown"], [])

        assert exempt <= set(shown)
        assert shape["shown"] == "underscore" or shown or shape.get("shows_no_number")
        assert [number for number in shown if number not in exempt and number not in reported] == []

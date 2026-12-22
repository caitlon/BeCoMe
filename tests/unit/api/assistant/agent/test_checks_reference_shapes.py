"""Tests for the character references that the number check and the chat panel decode alike.

The shapes are in ``tests/shared/assistant_reference_shapes.json``, which the frontend test
``AssistantMarkdown.referenceShapes.test.tsx`` reads too. It renders each shape with the chat panel
and asserts the text the panel shows. This file asserts what the number check reports for each
shape, and what the file cannot say: which grounding supports it, what a name copy written with a
reference masks, and how the time grows.
"""

import json
from itertools import count
from pathlib import Path

import pytest

from api.assistant.agent import service as service_module
from api.assistant.agent.checks import cited_numbers, find_ungrounded_numbers, repeated_names
from tests.shared.timing import assert_linear_time
from tests.unit.api.assistant.agent.test_service import _ctx

_FIXTURE = Path(__file__).resolve().parents[4] / "shared" / "assistant_reference_shapes.json"
_SHAPES = json.loads(_FIXTURE.read_text(encoding="utf-8"))["shapes"]
_MINUS = "\u2212"


def test_the_file_holds_the_shapes():
    """
    GIVEN the shared file of shapes
    WHEN it is loaded
    THEN it holds at least 60 shapes, each with its own id
    """
    ids = [shape["id"] for shape in _SHAPES]
    assert len(ids) >= 60
    assert len(set(ids)) == len(ids)


@pytest.mark.parametrize("shape", _SHAPES, ids=[shape["id"] for shape in _SHAPES])
class TestSharedShapes:
    """Each shape of the shared file, read by the number check."""

    def test_the_check_reports_the_numbers_the_file_lists(self, shape):
        """
        GIVEN a shape with a character reference
        WHEN the numbers are checked against no grounding
        THEN exactly the numbers the file lists are reported
        """
        assert find_ungrounded_numbers(shape["markdown"], []) == shape["reported"]

    def test_the_text_grounds_itself(self, shape):
        """
        GIVEN a shape that is both the answer and the only grounding
        WHEN the numbers are checked
        THEN nothing is reported, so both are read the same way
        """
        assert find_ungrounded_numbers(shape["markdown"], [shape["markdown"]]) == []


class TestGroundingOfReferences:
    """A grounding supports the number a reference shows, not the digits it is written with."""

    @pytest.mark.parametrize(
        ("answer", "grounding", "reported"),
        [
            ("Total &#55;000 CZK", "Total 7000 CZK", []),
            ("&minus;5", f"{_MINUS}5", []),
            ("&#55;000", "55 and 000", ["7000"]),
            ("&minus;5", "5", [f"{_MINUS}5"]),
            ("`&#55;000`", "7000, 55 and 0", []),
            ("`&#55;000`", "7000", ["55", "000"]),
            ("`&#55;000`", "55 and 0", ["7000"]),
        ],
    )
    def test_only_the_shown_number_is_supported(self, answer, grounding, reported):
        """
        GIVEN an answer with a reference and a grounding in plain text
        WHEN the numbers are checked
        THEN the number the panel shows is what the grounding has to state, and in code both the
             digits as written and the number they stand for
        """
        assert find_ungrounded_numbers(answer, [grounding]) == reported

    def test_a_reference_makes_no_citation(self):
        """
        GIVEN brackets whose number is written as a reference
        WHEN the citations and the numbers are read
        THEN nothing is cited and the number is checked
        """
        assert cited_numbers("[&#49;]") == set()
        assert find_ungrounded_numbers("[&#49;]", []) == ["1"]


class TestNameCopiesWithReferences:
    """A name is compared as it is shown, on both sides."""

    @pytest.mark.parametrize(
        ("name", "answer"),
        [
            ("Plan 7", "Plan&nbsp;7"),
            ("Plan 7", "Pl&#97;n 7"),
            ("R&amp;D 2027", "See R&D 2027"),
            ("R&amp;D 2027", "See `R&amp;D 2027`"),
        ],
    )
    def test_the_copy_is_masked_and_found(self, name, answer):
        """
        GIVEN an answer that repeats a name, with a reference in one of the two or in both
        WHEN its numbers are checked with the name as a copy
        THEN the name's number is masked and the name counts as repeated
        """
        assert find_ungrounded_numbers(answer, []) != []
        assert find_ungrounded_numbers(answer, [], copies=[name]) == []
        assert repeated_names(answer, [name]) == [name]

    @pytest.mark.parametrize("kind", ["project", "expert"])
    def test_the_service_lists_the_name_number_by_kind(self, kind):
        """
        GIVEN a project's or an expert's name repeated with a reference, and another number
        WHEN the turn's numbers are checked
        THEN the name's number is on the line of its kind and the other one is ungrounded
        """
        ctx = _ctx()
        setattr(ctx, f"{kind}_name_copies", ["Plan 7"])

        checked = service_module._check_numbers("Pl&#97;n&nbsp;7 needs 9", [], ctx)

        lists = {"project": checked.project_name, "expert": checked.expert_name}
        assert checked.ungrounded == ["9"]
        assert lists[kind] == ["7"]
        assert all(not numbers for other, numbers in lists.items() if other != kind)

    def test_a_minus_reference_before_a_mark_is_the_sign_of_the_number(self):
        """
        GIVEN a name that ends in U+2212, repeated with the minus written as a reference before an
              underscore run around a number
        WHEN the numbers are checked with and without the name as a copy
        THEN both report the signed number
        """
        answer = "Alpha &minus;_5_"

        assert find_ungrounded_numbers(answer, []) == [f"{_MINUS}5"]
        assert find_ungrounded_numbers(answer, [], copies=[f"Alpha {_MINUS}"]) == [f"{_MINUS}5"]


@pytest.mark.parametrize(
    ("build", "size"),
    [
        (lambda n: "&#55;" * n, 20_000),
        (lambda n: "&" * n, 100_000),
        (lambda n: "&#55;\n" + " " * n + "x", 50_000),
        (lambda n: "&#95;_" * n + "7", 10_000),
        (lambda n: "`&#55;`" * n, 10_000),
        (lambda n: "&#x200B;[1] " * n, 10_000),
        (lambda n: '<b x="&#55;">' * n, 5_000),
        (lambda n: "- ```\n&#55;\n" * n, 2_000),
    ],
    ids=[
        "references",
        "ampersands",
        "blanks",
        "underscores",
        "code-spans",
        "nothing-before-brackets",
        "tags",
        "fences",
    ],
)
def test_the_time_grows_with_the_length(build, size):
    """
    GIVEN a long answer of references and of what hides them
    WHEN its numbers are checked at a quarter of the length and at the full one
    THEN the time per character stays about the same
    """
    calls = count()

    # The readers keep their last texts, so each run gets a text they have not seen.
    assert_linear_time(
        build, size, lambda text: find_ungrounded_numbers(f"{text} {next(calls)}", [])
    )

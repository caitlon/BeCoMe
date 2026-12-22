"""Tests for the minus signs that the number check and the chat panel read alike.

The shapes are in ``tests/shared/assistant_sign_shapes.json``, which the frontend test
``AssistantMarkdown.signShapes.test.tsx`` reads too. It renders each shape with the chat panel
(react-markdown, so micromark) and asserts the text the panel shows. This file asserts what the
number check reports for each shape with no grounding, and what the file cannot say: which
grounding supports a signed number or a range, what the check leaves unread and how its time
grows.
"""

import json
from itertools import count
from pathlib import Path

import pytest

from api.assistant.agent.checks import find_ungrounded_numbers
from tests.shared.timing import assert_linear_time

_FIXTURE = Path(__file__).resolve().parents[4] / "shared" / "assistant_sign_shapes.json"
_SHAPES = json.loads(_FIXTURE.read_text(encoding="utf-8"))["shapes"]
_MINUS_SIGNS = ("-", "\u2212")
# fmt: off
# What ends a number, a word or a sentence.
_WORD_ENDS = [
    *".!?%+-a7)]", "\u2026", "\u2030", "\u2031", "\u00b0", "\u2032", "\u2033", "\u2212",
    "\u2010", "\u2011", "\uff05", "\u2103", "\u33a1", "\u2122",
]
# What may stand between an amount and its currency sign.
_AMOUNT_ENDS = [
    "", ",-", ",\u2013", ",\u2014", "*", "_", "`", '"', "'", "\u201c", "\u201d", "\u00bb", ")",
    "]", " tis.", " tis\u00edc", " mil.", " milion\u016f", " mili\u00f3ny", "M", " mln", " mld.",
    " mrd", " mio", " miliard", " bn", " k", " thousand", " millions", " Billion", " mil.**",
]
# fmt: on


def _signed(shape: dict) -> list[str]:
    """Return the numbers of a shape that the file lists with a sign."""
    return [number for number in shape["reported"] if number.startswith(_MINUS_SIGNS)]


_SIGNED = [shape for shape in _SHAPES if _signed(shape)]
_UNSIGNED = [shape for shape in _SHAPES if not _signed(shape)]


def _ids(shapes: list[dict]) -> list[str]:
    """Return the ids of the shapes, for the names of the parametrized tests."""
    return [shape["id"] for shape in shapes]


def test_the_file_holds_the_shapes():
    """
    GIVEN the shared file of shapes
    WHEN it is loaded
    THEN it holds at least 50 shapes, each with its own id, signed numbers and ranges among them
         (an empty list would leave a parametrized test below with nothing to run)
    """
    ids = _ids(_SHAPES)
    assert len(ids) >= 50
    assert len(set(ids)) == len(ids)
    assert _SIGNED
    assert _UNSIGNED


@pytest.mark.parametrize("shape", _SHAPES, ids=_ids(_SHAPES))
class TestSharedShapes:
    """Each shape of the shared file, read by the number check."""

    def test_the_check_reports_the_numbers_the_file_lists(self, shape):
        """
        GIVEN a shape with a number beside a minus sign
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


class TestGroundingOfSignedShapes:
    """A sign is part of the number that a grounding has to state."""

    @pytest.mark.parametrize("shape", _SIGNED, ids=_ids(_SIGNED))
    def test_only_a_grounding_with_the_sign_supports_a_signed_number(self, shape):
        """
        GIVEN a shape with a signed number
        WHEN it is checked against that number without its sign, and then with it
        THEN the signed number is reported the first time and not the second
        """
        for number in _signed(shape):
            unsigned = number[1:]

            assert number in find_ungrounded_numbers(shape["markdown"], [unsigned])
            assert number not in find_ungrounded_numbers(shape["markdown"], [f"-{unsigned}"])

    @pytest.mark.parametrize("shape", _UNSIGNED, ids=_ids(_UNSIGNED))
    def test_the_unsigned_numbers_support_a_range(self, shape):
        """
        GIVEN a range or a subtraction
        WHEN it is checked against its numbers written without a sign
        THEN nothing is reported
        """
        assert find_ungrounded_numbers(shape["markdown"], ["3", "5", "7"]) == []


class TestWhatTheSignRuleLeaves:
    """The readings the sign rule must not change, and the limits of its pairing."""

    @pytest.mark.parametrize("end", _WORD_ENDS)
    def test_a_minus_after_the_end_of_a_number_or_a_word_is_no_sign(self, end):
        """
        GIVEN a minus right after a character that ends a number, a word or a sentence
        WHEN the numbers are checked
        THEN the number after it has no sign
        """
        assert find_ungrounded_numbers(f"x{end}-5", [])[-1:] == ["5"]

    @pytest.mark.parametrize(
        "mark", list("\"'|~`\\_\u201c\u201d\u00ab\u00bb\u20ac\u2605\u00b4\u0301")
    )
    def test_what_stands_before_a_quote_or_the_like_decides(self, mark):
        """
        GIVEN a minus right after a character that stands on both sides of a number
        WHEN a blank or a number comes before that character
        THEN the minus is a sign after the blank and none after the number
        """
        assert find_ungrounded_numbers(f"x {mark}-5", []) == ["-5"]
        assert find_ungrounded_numbers(f"3{mark}-5", []) == ["3", "5"]

    @pytest.mark.parametrize("answer", ['see https://a.b/"-5"', "[x](http://a.b/*-5*)"])
    def test_a_sign_inside_an_address_stays_unread(self, answer):
        """
        GIVEN a signed number inside a bare URL or a link target
        WHEN the numbers are checked
        THEN nothing is reported
        """
        assert find_ungrounded_numbers(answer, []) == []

    @pytest.mark.parametrize(("answer", "reported"), [("[4,-5]", []), ("[4,-*5*]", ["4", "-5"])])
    def test_a_citation_stays_one_and_marks_between_break_it(self, answer, reported):
        """
        GIVEN brackets that hold a citation, or a sign parted from its digit by stars
        WHEN the numbers are checked
        THEN the citation is not read, and the other brackets hold the numbers
        """
        assert find_ungrounded_numbers(answer, []) == reported

    @pytest.mark.parametrize(
        ("name", "answer"),
        [("Alpha =", 'Alpha ="-_5_"'), ('Alpha "', 'Alpha "-_5_"'), ("Alpha", '"Alpha"-5')],
    )
    def test_a_copy_of_a_name_before_the_sign_changes_nothing(self, name, answer):
        """
        GIVEN an answer that repeats a name right before a signed number or a range
        WHEN it is checked with the name as a copy and without it
        THEN both report the same numbers
        """
        assert find_ungrounded_numbers(answer, [], copies=[name]) == find_ungrounded_numbers(
            answer, []
        )

    @pytest.mark.parametrize("end", _AMOUNT_ENDS)
    def test_a_range_of_amounts_in_one_currency_has_no_sign(self, end):
        """
        GIVEN two amounts that each end in the same currency sign, with what may close an amount
              between the first number and its sign
        WHEN the numbers are checked, and checked again without the last currency sign
        THEN the minus is a range, and a sign when only the first currency sign is there
        """
        amount = f"3{end} \u20ac-5"

        assert find_ungrounded_numbers(f"{amount} \u20ac", [])[-1:] == ["5"]
        assert find_ungrounded_numbers(amount, [])[-1:] == ["-5"]

    @pytest.mark.parametrize("between", ["\n", "\n\n", " and ", " gave ", " $", ". "])
    def test_amounts_apart_make_no_range(self, between):
        """
        GIVEN a number and a signed amount with a line break, a word or another currency between
        WHEN the numbers are checked
        THEN the minus is the sign of the second
        """
        assert find_ungrounded_numbers(f"3{between}\u20ac-5 \u20ac", []) == ["3", "-5"]

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [("**a 3**-5", ["3", "5"]), ("**a\n\n3**-5", ["3", "-5"])],
    )
    def test_runs_pair_inside_one_paragraph_only(self, answer, reported):
        """
        GIVEN stars that are open in the same paragraph, or in an earlier one
        WHEN the numbers are checked
        THEN only the first pair, so the second shows its stars and the minus is a sign
        """
        assert find_ungrounded_numbers(answer, []) == reported

    @pytest.mark.parametrize("unpaired", [1, 50])
    def test_a_partner_far_back_is_found(self, unpaired):
        """
        GIVEN an open star with underscores after it that pair with nothing
        WHEN a closing star before a minus looks back past them
        THEN it finds the star, so the minus is a range
        """
        assert find_ungrounded_numbers("*x " + "_a " * unpaired + "3*-5", []) == ["3", "5"]

    def test_a_text_the_parser_cannot_read_has_a_sign_after_a_star(self):
        """
        GIVEN an answer with a lone surrogate, which the parser cannot read
        WHEN the numbers are checked
        THEN the stars pair with nothing, so the minus after them is read as a sign
        """
        assert find_ungrounded_numbers("**3**-5 \ud800", []) == ["3", "-5"]

    @pytest.mark.parametrize(
        ("build", "size"),
        [
            (lambda n: "1*-" * n + "1", 20_000),
            (lambda n: "*a_ " * n + "3**-5", 20_000),
            (lambda n: '"' * n + "-5", 100_000),
            (lambda n: "\u20ac" * n + "-5", 100_000),
            (lambda n: "1 \u20ac-" * n + "1", 20_000),
            (lambda n: "-****" * n + "5", 20_000),
            (lambda n: "-" + "*`" * n + "5", 40_000),
            (lambda n: "[*a](b) `*` " * n + "3*-5", 10_000),
            (lambda n: "- *a\n> \n" * n + "3*-5", 2_000),
            (lambda n: "*a " * n + "b* " * n + "3*-5", 10_000),
            (lambda n: "_a " * n + "b* " * n + "3*-5", 10_000),
            (lambda n: '[a](b "' * n + "3*-5", 10_000),
            (lambda n: "[a](" + " " * n + "x y 3*-5", 20_000),
            (lambda n: '<a b="' * n + "3*-5", 10_000),
        ],
        ids=[
            "stars-digits-minuses",
            "unpaired-runs",
            "quotes",
            "currency-signs",
            "amounts",
            "minus-and-stars",
            "runs-before-the-digit",
            "links-and-code",
            "short-blocks",
            "nested-runs",
            "runs-without-a-partner",
            "open-link-targets",
            "blanks-in-a-link-target",
            "open-tags",
        ],
    )
    def test_the_time_grows_with_the_length(self, build, size):
        """
        GIVEN a long answer of the characters the sign rule walks over
        WHEN its numbers are checked at a quarter of the length and at the full one
        THEN the time per character stays about the same
        """
        calls = count()

        # The readers keep their last texts, so each run gets a text they have not seen.
        assert_linear_time(
            build, size, lambda text: find_ungrounded_numbers(f"{text} {next(calls)}", [])
        )

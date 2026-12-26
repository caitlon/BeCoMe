"""Tests for the character references that the number check and the chat panel decode alike.

The shapes are in ``tests/shared/assistant_reference_shapes.json``, which the frontend test
``AssistantMarkdown.shapes.test.tsx`` reads too. It renders each shape with the chat panel
and asserts the text the panel shows. This file asserts what the number check reports for each
shape, and what the file cannot say: which grounding supports it, what a name copy written with a
reference masks, and how the time grows.
"""

import json
from pathlib import Path

import pytest

from api.assistant.agent import service as service_module
from api.assistant.agent.checks import cited_numbers, find_ungrounded_numbers, repeated_names
from tests.shared.timing import assert_linear_time
from tests.unit.api.assistant.agent.test_service import _ctx
from tests.unit.api.assistant.agent.text_caches import clear_text_caches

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
    WHEN its numbers are checked at a sixteenth of the length and at the full one
    THEN the time per character stays about the same
    """

    def read(text):
        clear_text_caches()
        find_ungrounded_numbers(text, [])

    assert_linear_time(build, size, read)


class TestReferencesAfterAnOpenBlockOfHtml:
    """Where the panel may show a reference as written, its digits are checked in both forms."""

    @pytest.mark.parametrize(
        "start",
        [
            "- <!a\n\n  ",
            "- <!A\n\n  ",
            "- <!--\n\n  ",
            "- <![CDATA[\n\n  ",
            "- <pre>\n\n  ",
            "- <pre></b>\n\n  ",
            "- <script>\n\n  ",
            "- <style>\n\n  ",
            "- <textarea>\n\n  ",
            "1. <?a\n\n   ",
            "> - <!a\n>\n>   ",
            "> <!a>\n\t> ",
            "> > a\n\t- <!a x\n>",
            "> > a\n    1. <!a> <!b x\n>",
        ],
    )
    def test_a_reference_in_it_is_read_as_written_too(self, start):
        """
        GIVEN a block of HTML that the panel ends later than the parser here, and a reference to a
              digit under it
        WHEN the numbers are checked
        THEN the number is reported as it is written and decoded
        """
        assert set(find_ungrounded_numbers(f"{start}&#55;000", [])) >= {"55", "000", "7000"}

    @pytest.mark.parametrize(
        "start",
        [
            "- <!-- a -->\n\n  ",
            "- <!a>\n\n  ",
            "- <div>\n\n  ",
            "- <div><!a\n\n  ",
            "> <!a\n\n",
            "- <pre></STYLE>\n\n  ",
            "    <!a>\n\n",
        ],
    )
    def test_a_reference_after_its_end_is_not(self, start):
        """
        GIVEN a block of HTML that has ended for both parsers, and a reference under it
        WHEN the numbers are checked
        THEN only the decoded number is reported
        """
        assert find_ungrounded_numbers(f"{start}&#55;000", []) == ["7000"]

    @pytest.mark.parametrize("opening", ["- <!--", "- <?", "- <pre>", "> - <!a\n>"])
    def test_a_number_beside_an_address_after_it_is_reported(self, opening):
        """
        GIVEN such a block, and a paragraph after its item with a link whose text is empty and a
              number of references right behind it
        WHEN the numbers are checked
        THEN the number that the panel shows is reported
        """
        answer = f"{opening}\n\nTotal [](http://x)&#x35;&#x37; CZK"

        assert "57" in find_ungrounded_numbers(answer, [])

    @pytest.mark.parametrize("start", ["- <!a\n\n  ", "- <!--\n\n  ", "<!a\n\n \tx\n\n"])
    @pytest.mark.parametrize(
        ("line", "number"),
        [
            ("Total 57. &#x6c;istopadu", "57"),
            ("Total &#x2212;$57 CZK", "57"),
            ("Total 12. 3. &#x32;027", "12"),
        ],
    )
    def test_a_number_that_a_decoded_reference_would_explain_is_reported(self, start, line, number):
        """
        GIVEN such a block, and a number that only a decoded reference makes a date, an ordinal or
              a negative number that the source holds
        WHEN the numbers are checked
        THEN the number is reported, because the panel shows the reference as it is written
        """
        assert number in find_ungrounded_numbers(start + line, ["-57"])

    @pytest.mark.parametrize(
        "answer",
        [
            "> > a\n\t- <!a x\n&#55;>",
            "> > x <!a &#55;\n\t<!a >",
            "> - > x <!a &#55;\n    <!a >",
            "> > > x <!a &#55;\n>\t\t<!a >",
        ],
    )
    def test_a_reference_shown_as_written_under_a_nested_quote_is_read(self, answer):
        """
        GIVEN a paragraph in a quote inside a quote that only the panel goes on with, and a
              reference in the declaration that it holds
        WHEN the numbers are checked
        THEN the digits of the reference are reported as they are written
        """
        assert "55" in find_ungrounded_numbers(answer, [])

    def test_a_far_quote_under_a_definition_alone_is_read_as_written_too(self):
        """
        GIVEN an answer that is one definition for the parser, whose title goes on in a line with quote
              marks four columns in
        WHEN the numbers are checked
        THEN the reference is read decoded and as written, though the answer has no block
        """
        answer = "[a]: /u '\n    > > <!x &#55;000'"

        assert find_ungrounded_numbers(answer, []) == ["7000", "55", "000"]

    def test_a_grounded_one_is_quiet(self):
        """
        GIVEN such a block with a reference, and a source with its number in both forms
        WHEN the numbers are checked
        THEN none is reported
        """
        assert find_ungrounded_numbers("- <!--\n\n  &#55;000", ["55, 000 and 7000"]) == []

    @pytest.mark.parametrize("unit", ["- <!--\n\n", "&#55;", "1.1", "1.1&#55;"])
    def test_the_time_grows_with_the_length(self, unit):
        """
        GIVEN such a block, and many more of them, or a long run of digits and references
        WHEN the numbers are checked at a sixteenth of the length and at the full one
        THEN the time per character stays about the same
        """

        def read(text):
            clear_text_caches()
            find_ungrounded_numbers(text, [])

        assert_linear_time(lambda n: "- <!--\n\n  " + unit * (n // len(unit)), 40_000, read)

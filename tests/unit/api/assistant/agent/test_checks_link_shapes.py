"""Tests for the links and images that the number check and the chat panel read alike.

The shapes are in ``tests/shared/assistant_link_shapes.json``, which the frontend test
``AssistantMarkdown.linkShapes.test.tsx`` reads too. It renders each shape with the chat panel
(react-markdown, so micromark) and asserts the text the panel shows. This file asserts what the
number check reports for each shape with no grounding, and what the file cannot say: which grounding
supports a number, what a name copy beside a link masks and how the time grows.
"""

import json
from pathlib import Path

import pytest

from api.assistant.agent.checks import (
    cited_numbers,
    find_ungrounded_numbers,
    unlink_citations,
)
from tests.shared.timing import assert_linear_time
from tests.unit.api.assistant.agent.text_caches import clear_text_caches

_FIXTURE = Path(__file__).resolve().parents[4] / "shared" / "assistant_link_shapes.json"
_SHAPES = json.loads(_FIXTURE.read_text(encoding="utf-8"))["shapes"]
_DEFINITION = "\n\n[r]: u"


def test_the_file_holds_the_shapes():
    """
    GIVEN the shared file of shapes
    WHEN it is loaded
    THEN it holds at least 70 shapes, each with its own id
    """
    ids = [shape["id"] for shape in _SHAPES]
    assert len(ids) >= 70
    assert len(set(ids)) == len(ids)


@pytest.mark.parametrize("shape", _SHAPES, ids=[shape["id"] for shape in _SHAPES])
class TestSharedShapes:
    """Each shape of the shared file, read by the number check."""

    def test_the_check_reports_the_numbers_the_file_lists(self, shape):
        """
        GIVEN a shape with a link, an image or brackets that look like one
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


class TestGroundingWithLinks:
    """What a link in a grounding text supports."""

    @pytest.mark.parametrize("grounding", ["[x](7000)", "![7000](u)", "[x](u '7000')"])
    def test_what_the_panel_would_hide_still_grounds(self, grounding):
        """
        GIVEN a grounding text with a number in the target of a link or in an image
        WHEN an answer states the number
        THEN it is supported, because a grounding is read with its addresses
        """
        assert find_ungrounded_numbers("7000", [grounding]) == []

    def test_an_image_before_the_digit_of_a_grounding_is_kept(self):
        """
        GIVEN a grounding with a sign, an image that holds an emphasised number and a digit
        WHEN an answer states the signed number and the number of the image
        THEN both are supported
        """
        assert find_ungrounded_numbers("7000 and -5", ["x -![_7000_ -3](u)5"]) == []
        assert find_ungrounded_numbers("-5 and 12", ["x -![a*-7*](u)5 12"]) == []

    def test_the_bracket_of_a_link_makes_no_sign_in_a_grounding(self):
        """
        GIVEN a grounding in which a link holds the second half of a range
        WHEN an answer states the number with and without a sign
        THEN only the unsigned one is supported, as the range reads
        """
        assert find_ungrounded_numbers("5", ["3[-5](u)"]) == []
        assert find_ungrounded_numbers("-5", ["3[-5](u)"]) == ["-5"]


class TestLinksBesideOtherReadings:
    """Links beside citations, addresses, references, copies of names and odd blocks."""

    def test_a_numbered_link_names_a_source_and_states_a_number(self):
        """
        GIVEN a number as the whole text of a link
        WHEN the citations and the numbers are read
        THEN it names a source, and it is a number as well, because the panel shows it bare
        """
        assert cited_numbers("[7](https://a.b)") == {7}
        assert find_ungrounded_numbers("[7](https://a.b)", []) == ["7"]

    @pytest.mark.parametrize(
        ("answer", "unlinked"),
        [
            ("x [1](u)-5", "x [1]-5"),
            ("x [1](u)(7)", "x [1] (7)"),
            ("x [1][2](u '7')", "x [1] [2] (u '7')"),
            ("x [3](u) [1, 3](u)", "x [3](u) [1, 3](u)"),
        ],
    )
    def test_a_citation_that_goes_is_made_no_link(self, answer, unlinked):
        """
        GIVEN citations of the sources 1 and 2, and of others, with targets
        WHEN they are unlinked for the sources 1 and 2
        THEN theirs lose the target, and make no link with what comes next
        """
        assert unlink_citations(answer, {1, 2}) == unlinked

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("https://a.b/[5](u)7", []),
            ("https://a.b/_5_[x](u y)", []),
            ("[x](https://a.b/x)=-5", ["-5"]),
            ("[x](_5_ '_7_')", []),
            ("](https://a.b/7000)", []),
        ],
    )
    def test_a_bare_address_is_read_after_the_links(self, answer, reported):
        """
        GIVEN a link beside or inside a bare URL
        WHEN the numbers are checked
        THEN the URL runs on over the link, and none starts inside a target
        """
        assert find_ungrounded_numbers(answer, []) == reported

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("[&#53;](u)", ["5"]),
            ("&#91;x](7000)", ["7000"]),
            ("-[&shy;5](u)", ["-5"]),
            ("&minus;[5](u)", ["\u22125"]),
            ("[x](&#55;000)", []),
        ],
    )
    def test_a_link_is_read_from_the_written_text(self, answer, reported):
        """
        GIVEN a link with a character reference in it, or for its bracket
        WHEN the numbers are checked
        THEN a decoded bracket opens no link, and the numbers are read as they are shown
        """
        assert find_ungrounded_numbers(answer, []) == reported

    @pytest.mark.parametrize(
        ("name", "answer"),
        [
            ("Alpha -!", "Alpha -![x](u)5"),
            ("Alpha -", "Alpha -[5](u)"),
            ("Alpha [x", "Alpha [x](u)-5"),
            ("Budget 7", "[Budget 7](u)-5"),
            ("x](7", "[x](7)5"),
            ("Alpha", "[Alpha](7000)5"),
        ],
    )
    def test_a_copy_of_a_name_over_a_part_of_a_link_changes_nothing(self, name, answer):
        """
        GIVEN an answer whose link shares characters with a copy of a name
        WHEN it is checked with the name as a copy and without it
        THEN the number after the name is reported the same way
        """
        assert (
            find_ungrounded_numbers(answer, [], copies=[name])
            == find_ungrounded_numbers(answer, [])[-1:]
        )

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("<!a>\n\n[5](u)", ["5"]),
            ("<!a>\n\n-[5](7000)", ["-5", "7000"]),
            ("<!a x[-5](u)", ["5", "-5"]),
            ("[x]: u\n\n```\n[999]: u\n```\n[999]", []),
            ("- a\n\n    [999]: u\n\n[999]", ["999"]),
            ("<div>\n[5][r]" + _DEFINITION, ["5"]),
            ("\u00a0\n![7000](u)", ["7000"]),
            ("- a\n\n\t![7000](u)", ["7000"]),
            ("a\n> - b\n>\n>       [x](7000)", ["7000"]),
            ("> a\n<b>\n    [x]( 7000 )", ["7000"]),
            (">\n    >[x]( 7000 )", ["7000"]),
            ("[5][a\u00a0b]\n\n[a\u00a0b]: u", ["5"]),
            ("[x](a\f7000)", ["7000"]),
        ],
    )
    def test_a_link_in_a_doubtful_block_is_read_both_ways(self, answer, reported):
        """
        GIVEN a link where the two parsers may take the block for HTML or for a paragraph
        WHEN the numbers are checked
        THEN the number is reported whichever of them is right, and so is what a link hides there
        """
        assert find_ungrounded_numbers(answer, []) == reported

    @pytest.mark.parametrize(
        ("answer", "shown"),
        [
            ("Change [[a\u00a0b] is ](u)-5\n\n[a b]: u", "-5"),
            ("**a [b** c][r\u00a0s] 3**-5\n\n[r s]: u", "-5"),
            ("Change [[r] is ](u)-5\n\n[r]:\n===", "-5"),
            ("Change [[a b] is ](u)-5\n\n[a" + " " * 1100 + "b]: u", "-5"),
            ("[Delta: ][r]-5\n\n[r]: u", "-5"),
            ("[x][`r] ` `&rpar;`&minus;5 `\n\n[`r]:\n=", "\u22125"),
        ],
    )
    def test_a_definition_is_read_both_ways(self, answer, shown):
        """
        GIVEN a definition that only one parser may take for one, and a sign that depends on it
        WHEN the numbers are checked against the unsigned number
        THEN the signed one is reported
        """
        assert shown in find_ungrounded_numbers(answer, ["5"])
        assert find_ungrounded_numbers(answer, [answer]) == []

    def test_a_name_with_a_colon_is_a_copy_in_every_reading(self):
        """
        GIVEN a name that holds a closing bracket and a colon, in an answer with a definition
        WHEN it is checked with the name as a copy
        THEN no number of the name is reported
        """
        answer = "Plan [x]: 42 grew.\n\n[r]: u"

        assert find_ungrounded_numbers(answer, [], copies=["Plan [x]: 42"]) == []

    def test_a_text_the_parser_cannot_read_has_no_link(self):
        """
        GIVEN an answer with a lone surrogate, which the parser cannot read
        WHEN the numbers are checked
        THEN no link hides its target
        """
        assert find_ungrounded_numbers("[x](7000) \ud800", []) == ["7000"]
        assert find_ungrounded_numbers("[x][r] 7000 [r]: u \ud800", []) == ["7000"]

    @pytest.mark.parametrize("prefix", ["", "# ", "a\n\n", "   ", "a\n---\n"])
    def test_a_link_in_a_plain_block_is_read_once(self, prefix):
        """
        GIVEN a link and an image in a paragraph or a heading
        WHEN the numbers are checked
        THEN what the panel hides is not reported
        """
        assert find_ungrounded_numbers(f"{prefix}[x](7000) ![5](u)", []) == []

    @pytest.mark.parametrize(
        ("build", "size"),
        [
            (lambda n: "[a](" * n, 10_000),
            (lambda n: "[" * n + "](" * n, 20_000),
            (lambda n: "[" * n + "]" * n + "(u)", 20_000),
            (lambda n: "[" * n + "]" * n + _DEFINITION, 10_000),
            (lambda n: "[" * n + "](u)" * n, 20_000),
            (lambda n: "![" * n + "](u)" * n, 20_000),
            (lambda n: "-[5](u)" * n, 5_000),
            (lambda n: "-![5](u)5" * n, 5_000),
            (lambda n: "-" + "[](u)" * n + "5", 10_000),
            (lambda n: "x" + "[](u)" * n + "-5", 10_000),
            (lambda n: "[5][r]" * n + _DEFINITION, 4_000),
            (lambda n: "[r][" * n + _DEFINITION, 10_000),
        ],
        ids=[
            "open-targets",
            "brackets-then-targets",
            "nested-brackets",
            "nested-brackets-with-a-definition",
            "nested-links",
            "nested-images",
            "signed-links",
            "signed-images",
            "links-before-the-digit",
            "links-before-the-minus",
            "reference-links",
            "open-labels",
        ],
    )
    def test_the_time_grows_with_the_length(self, build, size):
        """
        GIVEN a long answer of links, or of brackets that almost make one
        WHEN its numbers are checked at a sixteenth of the length and at the full one
        THEN the time per character stays about the same
        """

        def read(text):
            clear_text_caches()
            find_ungrounded_numbers(text, [text])

        assert_linear_time(build, size, read)

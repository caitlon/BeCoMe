"""Tests for the minus signs that the number check and the chat panel read alike.

The shapes are in ``tests/shared/assistant_sign_shapes.json``, which the frontend test
``AssistantMarkdown.shapes.test.tsx`` reads too. It renders each shape with the chat panel
(react-markdown, so micromark) and asserts the text the panel shows. This file asserts what the
number check reports for each shape with no grounding, and what the file cannot say: which
grounding supports a signed number or a range, what the check leaves unread and how its time
grows.
"""

import json
from pathlib import Path

import pytest

from api.assistant.agent.checks import find_ungrounded_numbers
from tests.shared.timing import assert_linear_time
from tests.unit.api.assistant.agent.text_caches import clear_text_caches

_FIXTURE = Path(__file__).resolve().parents[4] / "shared" / "assistant_sign_shapes.json"
_SHAPES = json.loads(_FIXTURE.read_text(encoding="utf-8"))["shapes"]
# fmt: off
# The hyphen-minus, the minus sign, and the dashes and hyphens a reader takes for one.
_MINUS_SIGNS = (
    "-", "\u2212", "\u2010", "\u2011", "\u2012", "\u2013", "\u2014", "\u2015", "\u02d7",
    "\u207b", "\u2796", "\ufe58", "\ufe63", "\uff0d",
)
# Dollar, euro, pound, yen, rouble and hryvnia.
_CURRENCIES = ["$", "\u20ac", "\u00a3", "\u00a5", "\u20bd", "\u20b4"]
# What ends a number, a word or a sentence.
_WORD_ENDS = [
    *".!?%+-a7)]", "\u2026", "\u2030", "\u2031", "\u00b0", "\u2032", "\u2033", "\u2212",
    "\u2010", "\u2011", "\uff05", "\u2103", "\u33a1", "\u2122",
]
# What may stand between an amount and its currency sign.
_AMOUNT_ENDS = [
    "", ",-", ",\u2011", ",\u2013", ",\u2014", "*", "_", "`", '"', "'", "\u201c", "\u201d", "\u00bb", ")",
    "]", " tis.", " tis\u00edc", " mil.", " milion\u016f", " mili\u00f3ny", "M", " mln", " mld.",
    " mrd", " mio", " mn", " miliard", " bn", " k", " thousand", " millions", " Billion", " mil.**",
    ",- ", ",\u2013 ", " million",
]
# fmt: on


# Spaces that group thousands as the plain one does, and how LaTeX writes such a space.
_THIN_SPACES = [
    "\u2009",
    "\u2007",
    "\u2008",
    "\u200a",
    "\u205f",
    "&thinsp;",
    "\\,",
    "\\:",
    "\\;",
    "\\ ",
    "{\\,}",
]


def _signed(shape: dict) -> list[str]:
    """Return the numbers of a shape that the file lists with a sign."""
    return [number for number in shape["reported"] if number.startswith(_MINUS_SIGNS)]


_SIGNED = [shape for shape in _SHAPES if _signed(shape)]
_UNSIGNED = [shape for shape in _SHAPES if not _signed(shape)]


def _letters(number: int) -> str:
    """Return a number as four letters, so that no such word is a part of another."""
    return "".join(chr(ord("a") + (number >> shift) % 16) for shift in (12, 8, 4, 0))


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
        assert find_ungrounded_numbers(shape["markdown"], ["3", "5", "5.5", "7"]) == []


@pytest.mark.parametrize("dash", _MINUS_SIGNS, ids=ascii)
class TestEachDash:
    """Every character a reader takes for a minus is read by the same rule."""

    def test_it_is_a_sign_after_a_blank(self, dash):
        """
        GIVEN the character right before a number, after a blank
        WHEN the numbers are checked
        THEN the number is reported with the character as its sign
        """
        assert find_ungrounded_numbers(f"x {dash}5", []) == [f"{dash}5"]

    def test_it_is_no_sign_after_a_digit_or_a_letter(self, dash):
        """
        GIVEN the character between two numbers, or right after a letter
        WHEN the numbers are checked
        THEN no number has a sign
        """
        assert find_ungrounded_numbers(f"3{dash}5", []) == ["3", "5"]
        assert find_ungrounded_numbers(f"x{dash}5", []) == ["5"]

    def test_it_is_no_sign_when_doubled(self, dash):
        """
        GIVEN the character twice in a row before a number
        WHEN the numbers are checked
        THEN the number has no sign, as the two are a dash
        """
        assert find_ungrounded_numbers(f"x {dash}{dash}5", []) == ["5"]

    def test_a_name_that_ends_in_it_leaves_the_sign_of_the_number_after(self, dash):
        """
        GIVEN a repeated name that ends in the character, right before an underscored number
        WHEN the numbers are checked with the name as a copy
        THEN the number keeps its sign
        """
        name = f"Alpha {dash}"

        assert find_ungrounded_numbers(f"{name}_5_", [], copies=[name]) == [f"{dash}5"]


class TestACurrencySignBeforeTheNumber:
    """One currency sign may stand between a minus and its number."""

    @pytest.mark.parametrize(
        "blank", ["", " ", "\t", "\n", "\u00a0", "\u2007", "\u2009", "\u202f"], ids=ascii
    )
    @pytest.mark.parametrize("currency", _CURRENCIES, ids=ascii)
    def test_the_number_keeps_the_sign(self, currency, blank):
        """
        GIVEN a minus, a currency sign, blanks or none, and a number
        WHEN the numbers are checked
        THEN the number is reported with the sign
        """
        assert find_ungrounded_numbers(f"x -{currency}{blank}5", []) == ["-5"]

    @pytest.mark.parametrize(
        "answer",
        [
            "x - $5",
            "x \u2013 $5",
            "x -$\u20ac5",
            "x -$$5",
            "x -$\n\n5",
            "x -$ \n \n 5",
            "x -\\5",
            "x -\\\u20ac5",
        ],
        ids=ascii,
    )
    def test_a_blank_a_backslash_two_signs_or_an_empty_line_leave_no_sign(self, answer):
        """
        GIVEN a blank between the minus and the currency sign, two currency signs, an empty
              line before the number, or a backslash that the panel shows
        WHEN the numbers are checked
        THEN the number has no sign
        """
        assert find_ungrounded_numbers(answer, []) == ["5"]

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("5,-\u20ac 7", ["5", "7"]),
            ("5,\u2013$\u00a07", ["5", "7"]),
            ("5,-\u20ac\n7", ["5", "7"]),
            ("(3,-$5)", ["3", "-5"]),
            ("x,-\u20ac 7", ["-7"]),
        ],
        ids=ascii,
    )
    def test_the_dash_of_a_whole_price_is_no_sign_of_the_next_number(self, answer, reported):
        """
        GIVEN a number, a comma and a dash, with a currency sign and a second number after them
        WHEN the numbers are checked
        THEN the dash of a whole price signs nothing, and one with no blank or no price does
        """
        assert find_ungrounded_numbers(answer, []) == reported

    @pytest.mark.parametrize(
        ("answer", "grounding", "reported"),
        [
            ("-$5", "5", ["-5"]),
            ("-$5", "-5", []),
            ("-5", "\u20135", []),
            ("-5", "-$5", []),
        ],
        ids=ascii,
    )
    def test_a_grounding_states_the_sign_in_any_of_these_forms(self, answer, grounding, reported):
        """
        GIVEN a signed answer and a grounding that states the number with a sign or without
        WHEN the numbers are checked
        THEN only a grounding with the sign supports it, whatever character states it
        """
        assert find_ungrounded_numbers(answer, [grounding]) == reported

    def test_an_address_that_ends_in_a_minus_grounds_itself(self):
        """
        GIVEN a bare URL that ends in a minus and a currency sign, with a number after a blank
        WHEN the text is both the answer and the only grounding
        THEN nothing is reported, so the grounding reads the number without a sign too
        """
        text = "https://a.b/-\u20ac 7"

        assert find_ungrounded_numbers(text, [text]) == []

    def test_a_grounding_with_a_link_before_the_minus_states_the_sign(self):
        """
        GIVEN a grounding with a link, a colon and a signed amount
        WHEN an answer states the same signed amount
        THEN it is supported, so a link in a grounding does not hide the sign after it
        """
        grounding = "[Cost](https://a.b):-\u20ac 5"

        assert find_ungrounded_numbers("x -\u20ac 5", [grounding]) == []

    def test_a_grounding_states_a_sign_inside_the_text_of_an_image(self):
        """
        GIVEN a grounding with a signed amount in the text of an image, which the panel hides
        WHEN an answer states the number with a sign, and then without
        THEN only the signed number is supported
        """
        grounding = "![Balance -\u20ac 5](https://a.b/p.png)"

        assert find_ungrounded_numbers("x -5", [grounding]) == []
        assert find_ungrounded_numbers("x 5", [grounding]) == ["5"]

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("Change: -\u20ac\n*\t5 experts", ["5"]),
            ("- x -$\n  5", ["-5"]),
            ("[1] \u20ac\u20135", ["\u20135"]),
        ],
        ids=ascii,
    )
    def test_a_paragraph_and_a_citation_bound_what_the_sign_reaches(self, answer, reported):
        """
        GIVEN a line break after a currency sign, before a list item or inside one, or an en
              dash after a citation and a currency sign
        WHEN the numbers are checked
        THEN the number has a sign inside one paragraph only, and after a citation
        """
        assert find_ungrounded_numbers(answer, []) == reported

    def test_brackets_with_a_signed_amount_are_no_citation(self):
        """
        GIVEN brackets that hold a number and a signed amount
        WHEN the numbers are checked
        THEN both numbers are read, the second with its sign
        """
        assert find_ungrounded_numbers("[4,-$5]", []) == ["4", "-5"]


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
              between each number and its sign
        WHEN the numbers are checked, and checked again without the last currency sign
        THEN the minus is a range, and a sign when only the first currency sign is there
        """
        # A number glued to a letter is not read, so ``5M`` says nothing about its sign.
        for second in (each for each in _AMOUNT_ENDS if each != "M"):
            amount = f"3{end} \u20ac-5{second}"

            assert find_ungrounded_numbers(f"{amount} \u20ac", [])[-1:] == ["5"], second
            assert find_ungrounded_numbers(amount, [])[-1:] == ["-5"], second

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
            (lambda n: "-$" * n + "5", 50_000),
            (lambda n: "-$" + " " * n + "5", 100_000),
            (lambda n: "-$ " * n + "5", 40_000),
            (lambda n: "\u2013" * n + "5", 100_000),
            (lambda n: "1,-\u20ac " * n + "1", 20_000),
            (lambda n: "1 \u20ac-[5](u) " * n, 10_000),
            (lambda n: "1 \u20ac-\u20ac" * n + "1", 20_000),
            (lambda n: "-$\n" * n + "5", 40_000),
            (lambda n: "a," * n + "-\u20ac 5", 50_000),
            (lambda n: "x-\u20ac " * n + "5", 25_000),
            (lambda n: "https://a.b/" + "-" * n + "\u20ac 5", 100_000),
            (lambda n: "-$\n5\n\n" * n, 6_400),
            (lambda n: "K\u010d-" * n + "5", 40_000),
            (lambda n: "5 K\u010d-" * n + "5", 20_000),
            (lambda n: "5 Points-" * n + "5", 10_000),
            (lambda n: "CZK" * n + "5", 40_000),
            (lambda n: " ".join(f"5 W{_letters(i)}-5" for i in range(n)), 8_000),
            (lambda n: "5\u00bd" * n, 40_000),
            (lambda n: "\u00b2" * n + "5", 100_000),
            (lambda n: "1 000\u00bd " * n, 20_000),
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
            "minus-and-currency",
            "blanks-after-a-currency",
            "minus-currency-and-blanks",
            "dashes",
            "whole-prices",
            "amounts-before-a-link",
            "currency-on-both-sides",
            "currency-and-line-breaks",
            "commas-before-a-price",
            "letters-and-currencies",
            "minuses-in-an-address",
            "paragraphs-with-a-line-break",
            "currency-names",
            "amounts-with-currency-names",
            "numbers-with-a-capital-unit",
            "letters-before-a-digit",
            "a-word-per-number",
            "fractions",
            "raised-digits",
            "grouped-fractions",
        ],
    )
    def test_the_time_grows_with_the_length(self, build, size):
        """
        GIVEN a long answer of the characters the sign rule walks over
        WHEN its numbers are checked at a sixteenth of the length and at the full one
        THEN the time per character stays about the same
        """

        def read(text):
            clear_text_caches()
            find_ungrounded_numbers(text, [])

        assert_linear_time(build, size, read)

    def test_the_time_grows_with_the_length_of_a_grounding(self):
        """
        GIVEN a long grounding of links whose targets hold a signed amount, which it is read with
        WHEN an answer is checked against a sixteenth of it and against all of it
        THEN the time per character stays about the same
        """

        def read(text):
            clear_text_caches()
            find_ungrounded_numbers("x", [text])

        assert_linear_time(lambda n: "[](\u20ac-\u20ac5)" * n, 8_000, read)


class TestPartedDigits:
    """A number whose digits are parted by a rare space or by LaTeX is read whole."""

    @pytest.mark.parametrize("space", _THIN_SPACES)
    def test_thousands_are_grounded_whole_and_not_by_their_pieces(self, space: str):
        """
        GIVEN an answer with thousands parted by a space of a fixed width or by LaTeX
        WHEN it is checked against its pieces, and against the whole number
        THEN only the whole number supports it, in the answer and in a source written the same way
        """
        number = f"40{space}000"

        assert len(find_ungrounded_numbers(f"It is ${number}$.", ["0, 40"])) == 1
        assert find_ungrounded_numbers(f"It is ${number}$.", ["40000"]) == []
        assert find_ungrounded_numbers("It is 40 000.", [f"${number}$"]) == []

    @pytest.mark.parametrize("comma", ["{,}", "\\,"])
    def test_a_latex_comma_is_read_as_a_plain_one(self, comma: str):
        """
        GIVEN a number with a comma as LaTeX writes it, or as the panel shows a thin space
        WHEN it is checked against the decimal and against another number
        THEN the decimal supports it, and the other number does not
        """
        assert find_ungrounded_numbers(f"$6{comma}45$", ["6.45"]) == []
        assert find_ungrounded_numbers(f"$6{comma}45$", ["6.5"]) == ["6,45"]

    def test_a_thin_space_in_the_second_amount_keeps_a_range(self):
        """
        GIVEN a range of two amounts with their currency, the second with a thin space
        WHEN it is checked against both amounts
        THEN the hyphen is no sign and nothing is reported
        """
        assert find_ungrounded_numbers("5 \u20ac-7\u2009000 \u20ac", ["5, 7000"]) == []

    def test_a_name_ends_in_the_middle_of_no_number(self):
        """
        GIVEN a repeated name whose digits run on over a thin space
        WHEN the numbers are checked
        THEN the name is no copy there, and its number is reported with the rest
        """
        found = find_ungrounded_numbers("Budget 2027\u2009500 CZK", [], copies=["Budget 2027"])

        assert found == ["2027", "500"]

    def test_latex_in_a_bracket_makes_no_citation(self):
        """
        GIVEN a bracket whose number is parted by LaTeX, which the citation check does not read
        WHEN the numbers are checked
        THEN the number is reported and not dropped as a citation
        """
        assert find_ungrounded_numbers("It costs [40\\,000] CZK.", []) == ["40 000"]

    @pytest.mark.parametrize("space", ["\u2009", "\u00a0"])
    def test_a_date_with_such_a_space_is_a_date(self, space: str):
        """
        GIVEN a dotted date with a thin or a no-break space after its dots
        WHEN the numbers are checked
        THEN none is reported
        """
        assert find_ungrounded_numbers(f"On 12.{space}3.{space}2027 it ends.", []) == []

    @pytest.mark.parametrize("piece", ["1\\,", "1{,}", "\\;", "1\u2009"])
    def test_a_long_run_is_read_in_linear_time(self, piece: str):
        """
        GIVEN a long run of parted digits
        WHEN the numbers are checked
        THEN the time grows with the length of the answer
        """

        def check(text: str) -> list[str]:
            clear_text_caches()
            return find_ungrounded_numbers(text, [])

        assert_linear_time(lambda n: piece * (n // len(piece)), 16000, check)

"""Tests for which numbers at the start of a line the number check reads (no network, no database).

A number at the start of a line is list numbering when it is 1, or equals or follows the number
of the latest item of a list before it with the same decoration. Any other number there (a year,
a total) is read like a number anywhere. The masked scan of a turn (the answer with the copies of
the names it repeats) must keep the numbering the plain scan accepts, so that it reads no number
the plain scan does not.
"""

import pytest

from api.assistant.agent.checks import find_ungrounded_numbers, numbers_in, repeated_names
from tests.shared.timing import assert_linear_time
from tests.unit.api.assistant.agent.test_checks_copy_drops import _DECORATION, _sorted_out

_COUNTING = "Plan:\n1. First\n2. Second\n3. Third"
_TEN = "\n".join(f"{n}. Item" for n in range(1, 11))


def _case(name, answer, expected):
    """Build a row: the answer, checked against no grounding, gives the expected numbers."""
    return pytest.param(answer, expected, id=name)


# Items that are numbered as a list is: nothing is checked.
# fmt: off
_NUMBERING = [
    _case("counting-up", _COUNTING, []),
    _case("one-on-every-line", "1. A\n1. B\n1. C", []),
    _case("a-single-first-item", "1. Only", []),
    _case("a-number-repeated", "1. A\n2. B\n2. C", []),
    _case("ten-after-nine", _TEN, []),
    _case("nested-list-that-returns-to-the-outer-one", "1. A\n   1. X\n   2. Y\n   3. Z\n2. B", []),
    _case("sloppy-indentation-and-marks", "1. A\n2) B\n  3. C", []),
    _case("bullets-between-the-items", "1. A\n- Bullet\n2. B\n* Bullet\n3. C", []),
    _case("list-resumed-after-a-paragraph", "1. A\n2. B\n\nA paragraph of text.\n\n3. C", []),
    _case("bracketed-items", "(1) A\n(2) B\n(3) C", []),
    _case("closing-bracket-items", "1) A\n2) B\n3) C", []),
    _case("block-quote", "> 1. A\n> 2. B\n> 3. C", []),
    _case("bold-numbers", "**1.** A\n**2.** B\n**3.** C", []),
    _case("headings", "## 1. Intro\ntext\n## 2. Data\ntext\n## 3. Method", []),
    _case("full-width-digits", "\uff11. Alpha\n\uff12. Beta", []),
    _case("block-quote-with-plain-lines-between", "> 1. A\n> Note\n> 2. B", []),
    _case("leading-zeros", "01. A\n02. B", []),
    _case("every-list-has-its-own-count", "1. A\n2. B\n> 1. C\n> 2. D\n- 1. E\n- 2. F", []),
    _case("nine-digits-that-read-as-one", "000000001. A", []),
]
# Numbers at the start of a line that are data: they are read as written.
_DATA = [
    _case("a-total-before-a-lowercase-word", "Total:\n5000. units", ["5000"]),
    _case("a-total-before-a-bracket", "Total:\n5000) units", ["5000"]),
    _case("a-year-behind-a-heading", "# 2027. Budget", ["2027"]),
    _case("a-total-in-a-block-quote", "> 5000. x", ["5000"]),
    _case("a-bold-total", "**5000.** units", ["5000"]),
    _case("a-two-digit-number-before-a-capital", "It is\n12. Units", ["12"]),
    _case("a-number-with-no-list-before-it", "Intro\n2. Alpha", ["2"]),
    _case("a-list-that-opens-at-three", "3. Alpha\n4. Beta\n5. Gamma", ["3", "4", "5"]),
    _case("a-list-that-opens-at-five", "5. Alpha\n6. Beta", ["5", "6"]),
    _case("a-list-that-opens-at-zero", "0. A\n1. B", ["0"]),
    _case("a-number-the-list-does-not-reach", "1. A\n2. B\n3. C\n4. D\n5. E\n3. Units", ["3"]),
    _case("a-number-that-skips-ahead", "1. A\n2. B\n4. Units", ["4"]),
    _case("a-number-of-another-decoration", "1. A\n2. B\n> 3. Units", ["3"]),
    _case("a-bracketed-number-with-no-closing-bracket", "(1. Alpha", ["1"]),
    _case("a-number-with-leading-zeros-that-opens-no-list", "007. A", ["007"]),
    _case("a-nine-digit-number-that-continues-nothing", "1. A\n" + "9" * 9 + ". B", ["9" * 9]),
    _case("a-ten-digit-number-at-a-line-start", "1. A\n" + "1" * 10 + ". B", ["1" * 10]),
    _case("ten-digits-are-never-numbering", "0000000001. A", ["0000000001"]),
    _case("windows-line-endings", "x\r\n1. A\r\n2. B\r\n5000. C", ["5000"]),
    _case("full-width-total", "\uff15\uff10\uff10\uff10. Units", ["\uff15\uff10\uff10\uff10"]),
]
# fmt: on


class TestWhichNumbersAreListNumbering:
    """A number at the start of a line is numbering only as part of a list."""

    @pytest.mark.parametrize(("answer", "expected"), _NUMBERING)
    def test_the_numbers_of_a_list_are_not_checked(self, answer, expected):
        """
        GIVEN a list whose items count up, repeat a number, nest, resume after a paragraph, or
              carry markdown decoration, and a grounding with no digits
        WHEN the numbers are checked
        THEN no item number is reported
        """
        assert find_ungrounded_numbers(answer, ["no digits"]) == expected

    @pytest.mark.parametrize(("answer", "expected"), _DATA)
    def test_any_other_number_at_the_start_of_a_line_is_checked(self, answer, expected):
        """
        GIVEN a number at the start of a line that opens no list and follows no item (a year,
              a total, a list that does not open at 1), and a grounding with no digits
        WHEN the numbers are checked
        THEN the number is reported as written
        """
        assert find_ungrounded_numbers(answer, ["no digits"]) == expected

    def test_a_number_at_the_start_of_a_line_that_the_grounding_holds_is_grounded(self):
        """
        GIVEN a total at the start of a line that the grounding holds
        WHEN the numbers are checked
        THEN nothing is reported
        """
        assert find_ungrounded_numbers("Total:\n5000. units", ["the total is 5000"]) == []

    def test_a_number_that_is_not_numbering_does_not_move_the_count(self):
        """
        GIVEN a list, a total at the start of a line, and an item that follows the total's
              number but not the list's
        WHEN the numbers are checked
        THEN the total and that item are reported, and the item that follows the list is not
        """
        answer = "1. A\n2. B\n5000. Total\n5001. Next\n3. C"

        assert find_ungrounded_numbers(answer, []) == ["5000", "5001"]

    def test_a_long_digit_run_at_the_start_of_a_line_is_read_as_a_number(self):
        """
        GIVEN a run of 4400 digits at the start of a line
        WHEN the numbers are checked
        THEN it is reported once, whole
        """
        digits = "9" * 4400

        assert find_ungrounded_numbers(f"{digits}. Units", []) == [digits]


def _indented_lines(characters):
    """Build lines of one number each, indented one space more than the line before, to a length.

    The indent grows by a space per line, so the number of lines grows with the square root of
    the length. A reader quadratic in the characters is caught, one quadratic only in the lines
    is not: that follows from the shape.
    """
    lines = []
    length = 0
    while length + len(lines) + 5 <= characters:
        lines.append(" " * (len(lines) + 1) + "1. a")
        length += len(lines) + 4
    return "\n".join(lines)


class TestNumberingIsReadInLinearTime:
    """Long lists of one shape are read in time that grows with their length."""

    @pytest.mark.parametrize(
        ("build", "size"),
        [
            pytest.param(lambda n: "1. a\n" * n, 20_000, id="the-first-number-on-every-line"),
            pytest.param(
                lambda n: "\n".join(f"{i}. a" for i in range(1, n)), 15_000, id="counting-up"
            ),
            pytest.param(_indented_lines, 98_774, id="every-indent"),
            pytest.param(
                lambda n: "\n".join(f"{i}. a" for i in range(5000, 5000 + n)),
                15_000,
                id="data-numbers",
            ),
        ],
    )
    def test_a_long_list_takes_time_in_proportion_to_its_length(self, build, size):
        """
        GIVEN a list of about 100 000 characters, with one number or a new indentation per line,
              made once at a quarter of its size and once at its full size
        WHEN the numbers are checked, each list read three times and the shortest time kept
        THEN the time grows in proportion to the length
        """
        assert_linear_time(build, size, lambda text: find_ungrounded_numbers(text, [text]))


# A name that covers numbering the plain scan accepts: the masked scan keeps the marker, so the
# next items are numbered there as in the plain scan. (answer, name)
# fmt: off
_NAME_COVERS_A_MARKER = [
    pytest.param("1. Budget plan\n2. Next\n3. Last", "1. Budget plan", id="name-starts-with-the-number"),
    pytest.param("Plan\n1. Alpha\n2. Beta", "Plan\n1", id="name-ends-in-the-number-of-the-marker"),
    pytest.param("Plan\n1) Alpha\n2) Beta\n3) Gamma", "Plan\n1", id="name-before-a-closing-bracket-item"),
    pytest.param("### 1. Budget plan\n### 2. Next\n### 3. Last", "### 1. Budget plan", id="decorated-name"),
    pytest.param("Budget plan\n1. Alpha\n2. Beta", "Budget plan\n1. Alpha", id="name-covers-the-item"),
    pytest.param("Plan\n1. A\n2. B", "Plan\n1.", id="name-ends-at-the-closing-mark"),
    pytest.param("Alpha\n1. Budget plan\n2. Next\n3. Last", "Alpha\n1. Budget plan",
                 id="name-reaches-back-over-a-line"),
]
# fmt: on


class TestACopyThatCoversNumbering:
    """A copy of a name that holds the number of a list item leaves the list as it was."""

    @pytest.mark.parametrize(("answer", "name"), _NAME_COVERS_A_MARKER)
    def test_the_masked_scan_reads_the_list_as_the_plain_scan_does(self, answer, name):
        """
        GIVEN a numbered list in which one name that the answer repeats holds the number of an
              item, and the items that follow it
        WHEN the answer is checked with the name as a copy
        THEN the later items are numbering there as well: no number is read
        """
        assert find_ungrounded_numbers(answer, []) == []
        assert find_ungrounded_numbers(answer, [], copies=[name]) == []

    @pytest.mark.parametrize(("answer", "name"), _NAME_COVERS_A_MARKER)
    @pytest.mark.parametrize("kind", ["project", "expert"])
    def test_the_number_check_of_a_turn_lists_no_number(self, answer, name, kind):
        """
        GIVEN the same answer and name, shown to the model as a project's or an expert's name
        WHEN the answer goes through the number check of a turn
        THEN no list holds a number
        """
        assert _sorted_out(answer, **{kind: [name]}) == ([], [], [])

    def test_a_name_that_covers_a_total_at_the_start_of_a_line_holds_it(self):
        """
        GIVEN a total at the start of a line that a name the answer repeats holds
        WHEN the answer goes through the number check of a turn
        THEN the total is listed as the name's, in the list of the name's kind, and is not lost
        """
        answer = "Budget\n5000. units"

        assert find_ungrounded_numbers(answer, []) == ["5000"]
        assert _sorted_out(answer, project=["Budget 5000"]) == ([], ["5000"], [])
        assert _sorted_out(answer, expert=["Budget 5000"]) == ([], [], ["5000"])

    def test_a_name_that_opens_with_a_number_holds_it_unless_it_is_a_first_item(self):
        """
        GIVEN a name that opens with 6, and a name that opens with 1
        WHEN the numbers the names hold are read
        THEN the first holds 6 and the second none: read alone, a leading 1 is list numbering
        """
        assert numbers_in(["6. Plan"]) == {"6"}
        assert numbers_in(["1. Plan"]) == set()

    def test_a_number_that_a_repeated_name_holds_is_listed_as_the_names(self):
        """
        GIVEN an expert's name that opens with 6, repeated by the answer
        WHEN the answer goes through the number check of a turn
        THEN 6 is listed as the expert's: not ungrounded, and not lost
        """
        assert _sorted_out("See 6. Plan now.", expert=["6. Plan"]) == ([], [], ["6"])

    def test_a_list_number_alone_in_a_name_is_read_in_the_answer_as_it_is_there(self):
        """
        GIVEN a name that opens with a first item's number, and an answer that writes it in a
              sentence, where it is no list item
        WHEN the answer goes through the number check of a turn
        THEN the number is ungrounded: the name read alone holds none
        """
        answer = "See 1. Plan now."

        assert numbers_in(["1. Plan"]) == set()
        assert repeated_names(answer, ["1. Plan"]) == ["1. Plan"]
        assert _sorted_out(answer, expert=["1. Plan"]) == (["1"], [], [])


# A copy keeps the decoration of a list marker, and a number that is not numbering is read in the
# plain scan and in the masked one alike. (answer, name, plain scan, masked scan, name list)
# fmt: off
_DATA_BESIDE_A_NAME = [
    *[pytest.param(f"Plan A 2\ndoc x\n{mark}  4. \n", f"Plan A 2\ndoc x\n{mark}", ["2", "4"], ["4"], ["2"],
                   id=f"name-ends-in-the-decoration-{name}")
      for name, mark in _DECORATION.items()],
    pytest.param(" -4.*_\thttp://", "_\thttp://", ["-4"], ["-4"], [], id="name-starts-in-the-decoration"),
    pytest.param(" -4.*_\thttp://", " -4.*_\thttp://", ["-4"], [], ["-4"], id="name-holds-the-marker-and-a-link"),
]
# fmt: on


class TestDataBesideACopy:
    """A number at the start of a line that is data is read by both scans, a copy or not."""

    @pytest.mark.parametrize(("answer", "name", "plain", "masked", "named"), _DATA_BESIDE_A_NAME)
    def test_both_scans_read_the_number(self, answer, name, plain, masked, named):
        """
        GIVEN an answer with a number at the start of a line that is no numbering, behind
              decoration, and a name that ends in or holds that decoration
        WHEN it is checked plain and with the name as a copy
        THEN each scan reads the numbers the table says, and the masked scan none the plain
             scan lacks
        """
        assert find_ungrounded_numbers(answer, []) == plain
        assert find_ungrounded_numbers(answer, [], copies=[name]) == masked

    @pytest.mark.parametrize(("answer", "name", "plain", "masked", "named"), _DATA_BESIDE_A_NAME)
    @pytest.mark.parametrize("kind", ["project", "expert"])
    def test_the_number_check_of_a_turn_keeps_the_stated_number_ungrounded(
        self, answer, name, plain, masked, named, kind
    ):
        """
        GIVEN the same answer and name, shown to the model as a project's or an expert's name
        WHEN the answer goes through the number check of a turn
        THEN the numbers the name holds are listed as the name's, in the list of its kind, and
             the others stay ungrounded
        """
        ungrounded = [number for number in plain if number not in named]
        listed = (named, []) if kind == "project" else ([], named)

        assert _sorted_out(answer, **{kind: [name]}) == (ungrounded, *listed)

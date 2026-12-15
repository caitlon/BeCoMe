"""Tests for which numbers at the start of a line the number check reads (no network, no database).

A number is list numbering where the chat panel shows list numbering: the marker of a later item
of an ordered list when it is 1, equals the number the panel shows there (the first number plus
the item's index) or repeats the item before it, and the marker of a list's first item when it is
1, or equals or follows the last number of an earlier list at the same place in the nesting. A
list that opens at any other number (a year, a total) has that number checked, and so has a later
item off its place, and every number the panel shows as text: one that joins the paragraph before
it (``**3.**`` on such a line too), ``(3)``, one in code. A bold numbered title and a numbered
heading are text in the panel but follow a chain of their own: their number is checked unless it
is 1 or equals or follows the number of the last title that was not checked. The masked scan of
a turn (the answer with the copies of the names it repeats) must keep the numbering the plain
scan accepts, so that it reads no number the plain scan does not.
"""

import logging

import pytest

from api.assistant.agent import checks
from api.assistant.agent.checks import find_ungrounded_numbers, numbers_in, repeated_names
from tests.shared.emitted_records import _STANDARD_ATTRIBUTES
from tests.shared.helpers import captured_log_records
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
    _case("closing-bracket-items", "1) A\n2) B\n3) C", []),
    _case("block-quote", "> 1. A\n> 2. B\n> 3. C", []),
    _case("headings", "## 1. Intro\ntext\n## 2. Data\ntext\n## 3. Method", []),
    _case("block-quote-with-plain-lines-between", "> 1. A\n> Note\n> 2. B", []),
    _case("leading-zeros", "01. A\n02. B", []),
    _case("every-list-has-its-own-count", "1. A\n2. B\n> 1. C\n> 2. D\n- 1. E\n- 2. F", []),
    _case("nine-digits-that-read-as-one", "000000001. A", []),
    _case("a-list-resumed-after-a-blank-line", "1. a\n2. b\n\n3. Million", []),
    _case("an-unindented-explanation-after-an-item", "1. a\nexplanation of a\n2. b", []),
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
    _case("a-list-that-opens-at-three", "3. Alpha\n4. Beta\n5. Gamma", ["3"]),
    _case("total-joined-to-a-paragraph-after-a-list", "1. a\n2. b\n\nThe total is\n3. Million", ["3"]),
    _case("a-bold-line-that-joins-the-item", "1. a\n2. b\n**3.** Million", ["3"]),
    _case("a-list-that-opens-at-five", "5. Alpha\n6. Beta", ["5"]),
    _case("a-list-that-opens-at-zero", "0. A\n1. B", ["0"]),
    _case("a-number-of-another-decoration", "1. A\n2. B\n> 3. Units", ["3"]),
    _case("a-bracketed-number-with-no-closing-bracket", "(1. Alpha", ["1"]),
    _case("a-number-with-leading-zeros-that-opens-no-list", "007. A", ["007"]),
    _case("a-ten-digit-number-at-a-line-start", "1. A\n" + "1" * 10 + ". B", ["1" * 10]),
    _case("ten-digits-are-never-numbering", "0000000001. A", ["0000000001"]),
    _case("windows-line-endings", "x\r\n1. A\r\n2. B\r\n5000. C", ["5000"]),
    _case("bracketed-items", "(1) A\n(2) B\n(3) C", ["1", "2", "3"]),
    _case("bold-numbers-joined-to-the-first-line", "**1.** A\n**2.** B\n**3.** C", ["2", "3"]),
    _case("full-width-digits", "\uff11. Alpha\n\uff12. Beta", ["\uff11", "\uff12"]),
    # A marker that is numbering is broken off from the text after it, so markers that run on are
    # no ordinal with what follows them; a marker that starts a dotted date is kept whole, and the
    # date step drops the date.
    _case("a-date-after-a-marker-is-dropped", "1. 2. 2027", []),
    _case("a-date-after-a-numbering-marker-is-no-number", "1. 2. 3. 2027", []),
    _case("a-marker-whose-text-starts-a-date", "3. 1. 5. 2027", ["3"]),
    _case("a-marker-before-an-ordinal-does-not-join-it", "2. 1. kroku", ["2"]),
    _case("full-width-total", "\uff15\uff10\uff10\uff10. Units", ["\uff15\uff10\uff10\uff10"]),
    # A later item is numbering only where its number is its place, 1 or a repeat; any other is
    # checked. A number the check reads that starts a dotted date keeps it whole.
    _case("a-number-the-list-does-not-reach", "1. A\n2. B\n3. C\n4. D\n5. E\n3. Units", ["3"]),
    _case("a-number-that-skips-ahead", "1. A\n2. B\n4. Units", ["4"]),
    _case("a-nine-digit-later-item-is-checked", "1. A\n999999999. B", ["999999999"]),
    _case("a-later-item-written-with-a-number-off-its-place", "1. A\n2. B\n42. C", ["42"]),
    _case("an-off-place-number-after-a-later-item", "1. A\n2. B\n42. C\n43. D", ["42", "43"]),
    _case("a-repeat-of-an-off-place-number", "1. A\n2. B\n42. C\n42. D", ["42"]),
    _case("a-date-right-after-a-numbering-marker-is-dropped", "1. 3. 2027", []),
    _case("a-date-after-a-reported-opening-is-no-number", "3. 5. 2027", []),
    _case("a-date-after-a-reported-opening-with-a-month-name", "9. 11. 1989 padla ze\u010f", []),
    _case("a-date-after-a-reported-opening-with-a-capital", "12. 3. 2027 Kickoff", []),
    _case("a-date-after-a-heading-number", "## 12. 3. 2027 Kickoff", []),
    _case("a-date-in-a-bold-title", "**12. 3. 2027** zah\u00e1jen\u00ed", []),
    # A year behind a blank is eaten by an ISO date that starts there, and a year joined to its dot
    # is not.
    _case("an-iso-date-eats-the-year-of-a-dotted-one", "1. 3. 2027-05-17 Plan", ["3"]),
    _case("a-year-joined-to-its-dot-is-no-iso-date", "1. 1.2027-05-17", ["05", "17"]),
    _case("a-year-joined-to-its-dot-after-an-opening", "3. 5.2027-05-17", ["05", "17"]),
    # A digit after the day of an ISO date makes it none, as it does anywhere else in the text.
    _case("an-iso-date-with-a-digit-after-it-eats-nothing", "1. 3. 2027-05-170", ["05", "170"]),
    _case("an-iso-date-with-an-eight-after-it-eats-nothing", "1. 2. 2027-05-178", ["05", "178"]),
    _case("a-refused-list-and-a-year-after-a-star-line", "\t *\n2. a\n\n    1.\n    2027. Million",
          ["2", "1", "2027"]),
    _case("a-refused-list-and-a-year-after-a-definition",
          "[a]: b\n5. a\n2) b\n\n    1.\n    2027. Million", ["5", "2", "1", "2027"]),
    _case("a-refused-list-and-a-year-after-code", "    d\n0)\n2. b\n\n    1.\n    2027. Million",
          ["0", "2", "1", "2027"]),
    _case("a-refused-list-and-a-year-after-a-tab-line", "\t a\n0. a\n\n\t1.\n\t2027. Million",
          ["0", "1", "2027"]),
    _case("a-year-after-four-quote-marks-and-a-tab", ">>>>\t 1. a\n>>>>\t 2027. Million",
          ["1", "2027"]),
    _case("a-fence-in-a-refused-list-hides-the-rest", "    t\n5. o\n\n   ```\n\n>1.", ["5", "1"]),
    _case("a-definition-and-an-empty-item-after-a-blank-line", "- [a]:b\n[0]:u\n\n  2.\n0.",
          ["2", "0"]),
    _case("a-later-item-on-a-cut-line-counts-for-the-list", ":\n1. 1.\n2.\n1.\n>\n2.", ["1", "2"]),
    # The break that takes a marker out leaves a line break, so a minus after it is a sign, and a
    # bracket group it splits is no citation. A dotted date after a marker stays whole.
    _case("a-bracket-group-that-a-numbering-marker-splits-is-no-citation", "1. Range [5\n2. 7]",
          ["5", "7"]),
    _case("a-bracket-group-that-a-marker-after-a-comma-splits-is-no-citation", "Scores [5,\n1. 7]",
          ["5", "7"]),
    _case("a-minus-after-a-numbering-marker-is-a-sign", "1. -5 degrees", ["-5"]),
    _case("a-date-after-a-numbering-marker-and-a-year", "1. 2. 2027 Kickoff", []),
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
        GIVEN a list, a list that opens at a total, and a list that follows the first list's
              last number but not the total's
        WHEN the numbers are checked
        THEN the total is reported, and the list that follows the first list is not
        """
        answer = "1. A\n2. B\n\nTotal:\n\n5000. Total\n5001. Next\n\nMore:\n\n3. C"

        assert find_ungrounded_numbers(answer, []) == ["5000"]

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
            pytest.param(
                lambda n: " " * n + ">>>\tx", 100_000, id="a-long-indentation-before-quote-marks"
            ),
            pytest.param(
                lambda n: "- " * n + ">>>\t 1. a",
                50_000,
                id="a-long-run-of-bullets-before-quote-marks",
            ),
            pytest.param(
                lambda n: "1. " * n + ">>", 33_000, id="a-long-run-of-markers-before-quote-marks"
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

        def read(text):
            checks._list_breaks.cache_clear()  # a cached reading would time nothing
            find_ungrounded_numbers(text, [text])

        assert_linear_time(build, size, read)


# A surrogate pair split in two: in a Python string, two lone surrogates.
_SURROGATES = chr(0xD83D) + chr(0xDE00)


class TestAnAnswerTheReaderCannotRead:
    """An answer that makes the markdown parser raise is checked as plain text."""

    @pytest.mark.parametrize(
        "answer",
        [
            pytest.param(f"[a]: {_SURROGATES}\n\n1. A\n2027. Million", id="a-definition"),
            pytest.param(f"[x]({_SURROGATES})\n\n1. A\n2027. Million", id="an-inline-link"),
            pytest.param(f"1. A\n2027. Million {_SURROGATES}", id="plain-text"),
        ],
    )
    def test_every_number_at_a_line_start_is_checked(self, answer):
        """
        GIVEN an answer with a split surrogate pair (two lone surrogates in a Python string)
              anywhere in the answer, a link destination among them, which the parser refuses
        WHEN the numbers are checked
        THEN nothing is raised and the numbers at the start of its lines are reported
        """
        assert find_ungrounded_numbers(answer, []) == ["1", "2027"]

    @pytest.fixture(autouse=True)
    def _fresh_reading(self):
        """Forget the readings kept from earlier tests, so each one parses and logs afresh."""
        checks._list_breaks.cache_clear()

    def test_the_failure_is_logged_once_for_one_answer(self):
        """
        GIVEN an answer the parser refuses, whose numbers are checked three times, as a turn does
        WHEN the numbers are checked
        THEN one warning is written for the answer, not one for each reading
        """
        answer = f"[a]: {_SURROGATES}\n\n1. A\n2027. Million"

        with captured_log_records("api.assistant.agent.checks") as records:
            for _ in range(3):
                find_ungrounded_numbers(answer, [])

        assert len(records) == 1

    def test_the_kept_readings_do_not_grow_without_bound(self):
        """
        GIVEN many distinct answers
        WHEN each is read for its list numbering
        THEN the readings kept stay within the cache's size, which has one
        """
        for number in range(checks._list_breaks.cache_info().maxsize * 3):
            checks._list_breaks(f"1. A\n{number}. B")

        info = checks._list_breaks.cache_info()
        assert info.maxsize is not None
        assert info.currsize <= info.maxsize

    def test_the_failure_is_logged_without_the_answer(self):
        """
        GIVEN an answer the parser refuses
        WHEN the numbers are checked
        THEN one warning names the event and the error type, and holds none of the answer
        """
        answer = f"[a]: {_SURROGATES}\n\n1. A secret\n2027. Million"

        with captured_log_records("api.assistant.agent.checks") as records:
            find_ungrounded_numbers(answer, [])

        (record,) = records
        # A handler on the logger can add ``asctime``, and the context filter ``request_id`` and
        # ``user_id``: none of them is a field of the record's own.
        left_out = _STANDARD_ATTRIBUTES | {"request_id", "user_id"}
        added = {key: value for key, value in vars(record).items() if key not in left_out}
        message = record.getMessage()
        assert record.levelno == logging.WARNING
        assert added == {
            "event": "assistant_list_numbering_unread",
            "reason": "UnicodeEncodeError",
        }
        assert record.exc_info is None
        assert "secret" not in message
        assert "2027" not in message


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

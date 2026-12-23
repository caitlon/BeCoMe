"""Tests for where a verbatim copy of a name or a unit starts and ends."""

import pytest

from api.assistant.agent import service as service_module
from api.assistant.agent.checks import find_ungrounded_numbers, repeated_names
from tests.unit.api.assistant.agent.test_service import _ctx

_B = "Budget 2027"
_GAPS = {"newline": "\n", "tab": "\t", "three-spaces": "   ", "space-newline-space": " \n "}


def _case(name, answer, copies, expected, kept=()):
    """Build a row: the answer is checked with the copies and the kept copies given."""
    return pytest.param(answer, copies, kept, expected, id=name)


# fmt: off
_CASES = [
    # The plain scan ends a URL at the copy's first space, so what follows the copy is read.
    _case("url-ends-inside-the-copy", "See https://x.y/Budget 2027;99999 now.", (_B,), ["99999"]),
    _case("url-ends-at-the-copy-and-nothing-follows", "See https://x.y/Budget 2027 now.", (_B,), []),
    _case("link-target-with-a-space-is-a-url", "See [x](https://x.y/Budget 2027)99999 now.", (_B,), ["99999"]),
    _case("link-target-url-ends-inside-the-copy", "See [x](https://x.y/Budget 2027;99999) now.", (_B,), ["99999"]),
    _case("lowercase-copy-in-a-url", "See https://x.y/pilot 2027;5 now.", ("pilot 2027",), ["5"]),
    _case("lowercase-copy-in-a-url-at-the-end", "https://x.y/pilot 2027;5", ("pilot 2027",), ["5"]),
    # Every copy of a run ends the URL it is in, and what follows the last one is read.
    _case("two-urls-each-ending-in-a-copy",
          "See https://x.y/Budget 2027;https://x.y/Plan 2028;99999 now.", (_B, "Plan 2028"), ["99999"]),
    _case("two-copies-in-one-url-run",
          "See https://x.y/Budget 2027;Plan 2028;99999 now.", (_B, "Plan 2028"), ["99999"]),
    # A copy that starts with a URL is dropped whole, and the text after it is read.
    _case("copy-starting-with-a-url", "See https://x.y/a b 2027;77 now.", ("https://x.y/a b 2027",), ["77"]),
    # A copy without whitespace ends no URL: the URL goes on past it, and swallows what follows.
    _case("one-word-copy-inside-a-url", "See https://x.y/Jana/reports/2024 now.", ("Jana",), []),
    _case("one-word-copy-ends-the-url", "See https://x.y/Jana;2024 now.", ("Jana",), []),
    # A link target holds no space, so brackets around a copy with one make no link and are read as
    # text, and a copy without one leaves the target whole.
    _case("link-target-ends-inside-the-copy", "[x](Budget 7;7)", ("Budget 7",), ["7"]),
    _case("link-target-ends-at-the-copy", "[x](Budget 7)7", ("Budget 7",), ["7"]),
    _case("link-target-and-nothing-follows", "[x](Budget 7)", ("Budget 7",), []),
    _case("one-word-copy-inside-a-link-target", "[x](Jana;7)", ("Jana",), []),
    _case("bracketed-copy-inside-a-link-target", "[x](Plan(2027);2027)", ("Plan(2027)",), []),
    _case("bracketed-copy-with-a-space-in-a-link-target", "[x](Plan (2027);2027)", ("Plan (2027)",), ["2027"]),
    _case("bracketed-copy-alone-in-a-link-target", "[x](Plan(2027))", ("Plan(2027)",), []),
    _case("bracketed-copy-in-running-text", "See (Plan(2027)) now.", ("Plan(2027)",), []),
    _case("square-bracketed-copy-inside-a-link-target", "[x](Plan[2027];2027)", ("Plan[2027]",), []),
    _case("bracket-inside-a-copy-in-a-link-target", "[x](Plan [2027];2027)", ("Plan [2027]",), ["2027"]),
    _case("copy-as-link-text", "[Plan 2027](https://x.y/a)", ("Plan 2027",), []),
    # A copy that starts with a URL keeps its scheme, so what is glued to it stays in the URL.
    _case("url-copy-glued-to-a-bracket", "See https://x.y/z[ 7] now.", ("https://x.y/z",), ["7"]),
    _case("url-copy-glued-to-a-parenthesis", "See https://x.y/z(77) now.", ("https://x.y/z",), []),
    # A scheme inside a copy is kept as well, so a URL that starts there runs on past the copy.
    _case("url-starts-inside-the-copy-and-swallows-a-parenthesis", "see https://x.y/z(77) now", ("see https://x.y/z",), []),
    _case("url-ends-the-copy-and-swallows-a-bracket", "Jana http://[ 7] gave.", ("Jana http://",), ["7"]),
    # Any run of whitespace in the copy ends a URL, as the first whitespace of the plain scan.
    *[_case(f"url-ends-at-a-{name}-inside-the-copy", f"See https://x.y/Budget{gap}2027;99999 now.", (_B,), ["99999"])
      for name, gap in _GAPS.items()],
    *[_case(f"url-copy-with-a-{name}-inside", f"See https://x.y/a{gap}b 2027;8", ("https://x.y/a b 2027",), ["8"])
      for name, gap in _GAPS.items()],
    # A kept copy stays as written, so the scan reads it as it reads the plain text.
    _case("kept-copy-in-a-url", "See https://x.y/Budget 2027;99999 now.", (), ["2027", "99999"], kept=(_B,)),
    _case("copy-shadowed-by-a-longer-kept-one", "See https://x.y/Budget 2027 plan;99999 now.", (_B,),
          ["2027", "99999"], kept=("Budget 2027 plan",)),
]
# fmt: on


class TestUrlsAndCopies:
    """A copy a bare URL or a link target runs into does not change where that URL ends."""

    @pytest.mark.parametrize(("answer", "copies", "kept", "expected"), _CASES)
    def test_the_url_ends_where_the_plain_scan_ends_it(self, answer, copies, kept, expected):
        """
        GIVEN an answer with a bare URL or a link target that runs into a copy of a name (the
              table above: a copy that holds a space or a bracket, one that does not, lowercase,
              two in a run, one that starts with a URL, a kept one)
        WHEN it is checked with the copy
        THEN the numbers that the plain scan reads outside the copy are reported, and none that
             the copy holds
        """
        assert find_ungrounded_numbers(answer, [], copies=list(copies), kept=list(kept)) == expected


_PEOPLE = "per 1000 people"
_UNIT_500 = "500 CZK"

# fmt: off
_AFTER_A_NUMBER = [
    pytest.param("14.19 per 1000 people", _PEOPLE, ["14.19"], id="after-a-space"),
    pytest.param("14 per 1000 people", _PEOPLE, ["14"], id="after-a-whole-number"),
    pytest.param("14.19\u00a0per 1000 people", _PEOPLE, ["14.19"], id="after-a-no-break-space"),
    pytest.param("14.19\u202fper 1000 people", _PEOPLE, ["14.19"],
                 id="after-a-narrow-no-break-space"),
    pytest.param("14.19 1000 \u20ac", "1000 \u20ac", ["14.19"], id="a-currency-sign"),
    pytest.param("14.19 1000 \u20ac5", "1000 \u20ac", ["14.19", "1000", "5"],
                 id="a-digit-after-the-sign"),
    pytest.param("14.19-per 1000 people", _PEOPLE, ["14.19", "1000"], id="after-a-hyphen"),
    pytest.param("14.19/per 1000 people", _PEOPLE, ["14.19", "1000"], id="after-a-slash"),
    pytest.param("14.19,per 1000 people", _PEOPLE, ["14.19", "1000"], id="after-a-comma"),
    pytest.param("xper 1000 people", _PEOPLE, ["1000"], id="after-a-letter"),
    pytest.param("It costs 7 500 CZK.", _UNIT_500, ["7 500"], id="a-thousands-group"),
    pytest.param("It costs 1 000 500 CZK.", _UNIT_500, ["1 000 500"], id="two-groups-before"),
    pytest.param("It is 5\u2011500 CZK.", _UNIT_500, ["5", "500"], id="a-non-breaking-hyphen"),
    pytest.param("It is Q.5 500 CZK.", _UNIT_500, ["5 500"], id="a-dot-after-no-digit"),
    pytest.param("Version 3.5.1 500 CZK.", _UNIT_500, ["3.5", "1 500"], id="after-a-version"),
    pytest.param("1.2.3.4 500 CZK", _UNIT_500, ["1.2", "3.4"], id="after-a-longer-version"),
    pytest.param("1.000.000 500 CZK", _UNIT_500, ["1.000.000"], id="after-dotted-thousands"),
    pytest.param("No.3.2 500 CZK", _UNIT_500, ["3.2"], id="after-a-dot-and-a-decimal"),
    pytest.param("1 000,5,7 500 CZK", _UNIT_500, ["1 000,5", "7 500"], id="after-a-mixed-list"),
    pytest.param("7 500 CZK of 9.5 500 CZK", _UNIT_500, ["7 500", "9.5"],
                 id="a-copy-after-a-refused-one"),
    pytest.param("Since 2027-01-05 500 CZK.", _UNIT_500, [], id="after-a-date"),
    pytest.param("COVID-19 500 CZK", _UNIT_500, [], id="after-a-name-with-a-number"),
    pytest.param("In Q3 500 CZK per 1000", "500 CZK per 1000", [], id="after-a-glued-digit"),
    pytest.param("x_3 500 CZK per 1000", "500 CZK per 1000", [], id="after-a-digit-glued-to-a-mark"),
    pytest.param("Q3 500 CZK", _UNIT_500, [], id="after-a-word-with-a-digit"),
    pytest.param("Q3 250 500 CZK", _UNIT_500, ["250 500"], id="a-group-after-a-word-with-a-digit"),
    pytest.param("7 500CZK", "500CZK", ["7 500"], id="a-thousands-group-glued-to-a-word"),
    pytest.param("v2.1.1 500 CZK", _UNIT_500, [], id="after-an-identifier"),
    pytest.param("See https://x.y/7 500 CZK.", _UNIT_500, [], id="after-an-address"),
    pytest.param("1,5,7 500 CZK", _UNIT_500, ["1,5,7"], id="a-list-takes-no-group"),
    pytest.param("7.25 500 CZK", _UNIT_500, ["7.25"], id="a-decimal-takes-no-group"),
    pytest.param("1400 500 CZK", _UNIT_500, ["1400"], id="four-digits-take-no-group"),
]
# fmt: on


class TestAUnitThatFollowsANumber:
    """A unit may be written right after a value; a name may not."""

    @pytest.mark.parametrize(("answer", "unit", "expected"), _AFTER_A_NUMBER)
    def test_the_unit_is_a_copy_where_the_table_says(self, answer, unit, expected):
        """
        GIVEN a unit that holds a number, written after another number, a joiner or a letter (the
              table above), with no grounding
        WHEN it is checked with the unit as a unit copy
        THEN it reports exactly what the table says: the value alone where the unit is a copy,
             and the unit's number as well, or the group it forms, where it is not
        """
        assert find_ungrounded_numbers(answer, [], copies=[unit], units=[unit]) == expected

    def test_a_group_glued_to_its_currency_takes_no_unit_from_it(self):
        """
        GIVEN an amount glued to its currency, whose last group and the currency spell the unit
        WHEN it is checked with the unit as a unit copy, against the whole amount
        THEN nothing is reported, as the whole is one number
        """
        answer, unit = "Total CZK12 500 CZK", "500 CZK"

        assert find_ungrounded_numbers(answer, ["12500"], copies=[unit], units=[unit]) == []

    def test_a_unit_inside_a_refused_one_is_still_found(self):
        """
        GIVEN two units, where the answer writes the second from the last word of the first, and
              the first one starts inside a number
        WHEN it is checked with both
        THEN the first is no copy and the second is one
        """
        units = [_UNIT_500, "CZK per 5 m"]
        answer = "7 500 CZK per 5 m"

        assert find_ungrounded_numbers(answer, [], copies=units, units=units) == ["7 500"]
        assert repeated_names(answer, units, units) == ["CZK per 5 m"]

    @pytest.mark.parametrize("before", ["2027-01-05", "COVID-19", "https://x.y/7", "9.5"])
    def test_the_unit_counts_as_repeated_where_it_is_a_copy(self, before):
        """
        GIVEN a unit after something that is no number the check reads, or after a decimal
        WHEN the repeated units are listed
        THEN the unit is among them, as the scan reads it
        """
        assert repeated_names(f"{before} 500 CZK", [_UNIT_500], [_UNIT_500]) == [_UNIT_500]

    def test_the_same_text_as_a_plain_name_is_no_copy_after_a_number(self):
        """
        GIVEN the unit's text shown as a name, not as a unit, after a number
        WHEN it is checked
        THEN it is no copy, and its number is reported
        """
        reported = find_ungrounded_numbers("14.19 per 1000 people", [], copies=[_PEOPLE])

        assert reported == ["14.19", "1000"]


class TestACopyBesideARaisedDigit:
    """A raised digit beside a name is no letter, so the name beside it is still a copy."""

    @pytest.mark.parametrize("answer", ["Budget 2027\u00b9", "\u00b9Budget 2027"], ids=ascii)
    def test_the_name_is_dropped(self, answer):
        """
        GIVEN a repeated name with a footnote mark right after it or right before it
        WHEN the answer is checked with the name as a copy
        THEN nothing is reported
        """
        assert find_ungrounded_numbers(answer, [], copies=[_B]) == []

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [("Budget 2027\u00bd", ["2027\u00bd"]), ("3\u00bdBudget 2027", ["2027"])],
        ids=ascii,
    )
    def test_a_fraction_beside_it_belongs_to_a_number(self, answer, reported):
        """
        GIVEN a repeated name with a fraction glued to it
        WHEN the answer is checked with the name as a copy and without it
        THEN both report the same number, as the name is no copy there
        """
        assert find_ungrounded_numbers(answer, [], copies=[_B]) == reported
        assert find_ungrounded_numbers(answer, []) == reported


def _sorted_out(answer, *, project=(), expert=()):
    """Run the number check of a turn that was shown the given project and expert names."""
    ctx = _ctx()
    ctx.project_name_copies = list(project)
    ctx.expert_name_copies = list(expert)
    checked = service_module._check_numbers(answer, [], ctx)
    return checked.ungrounded, checked.project_name, checked.expert_name


_STATED = [
    pytest.param(
        "See https://x.y/Budget 2027;2027 now.", _B, "2027", id="url-ends-inside-the-name"
    ),
    pytest.param("http://x 42=42", "x 42", "42", id="url-glued-to-the-name-by-an-equals-sign"),
    pytest.param("[N](https://x.y/Budget 42)42", "Budget 42", "42", id="url-in-a-link-target"),
    pytest.param("[x](Budget 7;7)", "Budget 7", "7", id="link-target-ends-inside-the-name"),
    pytest.param("[x](Budget 7)7", "Budget 7", "7", id="link-target-ends-at-the-name"),
    pytest.param(
        "[x](Plan (2027);2027)", "Plan (2027)", "2027", id="link-target-with-a-bracketed-name"
    ),
    pytest.param(
        "See https://x.y/z[ 7] and Plan 7.",
        ("https://x.y/z", "Plan 7"),
        "7",
        id="url-name-glued-to-a-bracket",
    ),
    pytest.param("Jana http://[ 7] gave.", "Jana http://", "7", id="url-scheme-ends-the-name"),
    pytest.param(
        "Jana http://[ 7] gave. Plan 7 is open.",
        ("Jana http://", "Plan 7"),
        "7",
        id="url-scheme-ends-the-name-beside-a-name-with-the-number",
    ),
]


class TestNumbersStatedAfterAUrlName:
    """A number stated after a URL or link target that a name copy ends is the model's."""

    @pytest.mark.parametrize(("answer", "name", "number"), _STATED)
    @pytest.mark.parametrize("kind", ["project", "expert"])
    def test_the_number_stays_ungrounded(self, answer, name, number, kind):
        """
        GIVEN a name (or two) shown to the model that holds a number and sits inside a bare URL
              or a link target (one that the name ends, with the number stated right after it),
              as a project's or an expert's name
        WHEN the answer is checked
        THEN the stated number is ungrounded, and neither name list holds it
        """
        names = {kind: [name] if isinstance(name, str) else list(name)}

        assert _sorted_out(answer, **names) == ([number], [], [])

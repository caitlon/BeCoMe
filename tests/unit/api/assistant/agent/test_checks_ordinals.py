"""Tests for which numbers before a dot the number check reads as Czech ordinals.

A Czech ordinal is one or two digits and a dot before one of the Czech words that follow an
ordinal (or a run of such numbers joined by a conjunction, a comma or a dash, ending in one); it
is not checked. The same number before any other word is checked. A copy of a name keeps the
ordinals of the text as written, so that it never changes whether a number is one.
"""

import pytest

from api.assistant.agent.checks import find_ungrounded_numbers


def _case(name, answer, expected):
    """Build a row: the answer, checked against no grounding, gives the expected numbers."""
    return pytest.param(answer, expected, id=name)


# fmt: off
_ORDINALS = [
    _case("a-step", "Ve 2. kroku se pocita.", []),
    _case("a-month-leaves-the-year", "5. května 2027", ["2027"]),
    _case("a-school-year", "12. ročník", []),
    _case("a-superlative-adjective", "Je to 3. nejlepší výsledek.", []),
    _case("an-abbreviated-century", "v 19. st. se", []),
    _case("a-run-joined-by-and", "11. a 12. hodnota", []),
    _case("a-run-joined-by-and-before-a-place", "na 3. a 4. místě", []),
    _case("a-run-joined-by-do", "od 2. do 5. kroku", []),
    _case("a-run-joined-by-az", "2. až 5. krok", []),
    _case("a-run-joined-by-a-comma-and-and", "1., 2. a 3. krok", []),
    _case("a-run-joined-by-a-comma-without-a-blank", "1.,2. a 3. krok", []),
    _case("a-run-joined-by-an-en-dash", "na 3.\u20135. místě", []),
    _case("a-run-joined-by-a-spaced-hyphen", "3. - 5. místo", []),
    _case("a-decade-and-a-century", "v 70. letech 20. století", []),
    _case("a-quarter", "ve 3. čtvrtletí", []),
    _case("a-run-before-a-phrase", "11. a 12. v pořadí", []),
    _case("a-percentile", "80. percentil", []),
    _case("a-column", "ve 2. sloupci", []),
    _case("a-superlative-before-a-noun-in-the-genitive", "3. nejlepšího experta", []),
    _case("a-line-start-after-a-line-that-is-no-list", "Rok:\n12. ročník", []),
]
_CHECKED = [
    _case("a-number-before-an-english-word", "The total is 57. million in all", ["57"]),
    _case("a-line-start-number-before-an-english-word", "Budget:\n57. total", ["57"]),
    _case("a-number-before-a-unit", "The total is 12. units", ["12"]),
    _case("a-number-before-a-capitalised-word", "Total 57. Million", ["57"]),
    _case("a-number-before-a-czech-word-off-the-list", "Podle 2. pilot 2027", ["2", "2027"]),
    _case("a-number-before-an-english-phrase", "The total is 57. let me explain", ["57"]),
    _case("a-number-before-a-word-both-languages-have", "57. expert opinions", ["57"]),
    _case("a-number-before-an-adverb", "nejméně 57. nejméně", ["57"]),
    _case("a-number-before-a-verb", "57. nejsou", ["57"]),
    _case("a-number-before-a-quantity", "57. milionů", ["57"]),
    _case("a-number-before-a-count-word", "57. bodů", ["57"]),
    _case("a-number-before-a-conjunction-and-an-english-word", "57. a total", ["57"]),
    _case("a-run-that-ends-in-no-word", "11. a 12.", ["11", "12"]),
    _case("a-capitalised-word-of-the-list", "2. Kroku", ["2"]),
    _case("a-word-the-list-word-only-starts", "ve 2. krokuX", ["2"]),
    _case("a-three-digit-number", "It is 123. kroku", ["123"]),
    _case("a-line-break-before-the-word", "The median is 8.\nkroku", ["8"]),
]
# fmt: on


class TestCzechOrdinals:
    """A number before a Czech word that follows an ordinal is no data point."""

    @pytest.mark.parametrize(("answer", "expected"), _ORDINALS)
    def test_a_czech_ordinal_is_not_checked(self, answer, expected):
        """
        GIVEN an answer with a Czech ordinal, alone or in a run, and no grounding
        WHEN its numbers are checked
        THEN the numbers of the ordinal are not reported, and any other number is
        """
        assert find_ungrounded_numbers(answer, ["nothing"]) == expected

    @pytest.mark.parametrize(("answer", "expected"), _CHECKED)
    def test_a_number_before_any_other_word_is_checked(self, answer, expected):
        """
        GIVEN an answer with a number and a dot before a word that no ordinal takes (an English
              word, a unit, a quantity, an adverb, a capitalised word), and no grounding
        WHEN its numbers are checked
        THEN the number is reported
        """
        assert find_ungrounded_numbers(answer, ["nothing"]) == expected


# fmt: off
_COPIES = [
    pytest.param("Ve 2. kroku 2027 se pocita.", ("kroku 2027",), [],
                 id="an-ordinal-before-a-copy-that-starts-with-its-word"),
    pytest.param("11. a 12. hodnota x", ("a 12. hodnota",), [],
                 id="a-copy-that-holds-the-run"),
    pytest.param("See Plan 2. kroku now", ("Plan 2. kroku",), [],
                 id="a-copy-that-holds-the-ordinal"),
    pytest.param("Podle 2. pilot 2027", ("pilot 2027",), ["2"],
                 id="a-number-before-a-copy-that-is-no-ordinal-word"),
    pytest.param("Ve 12. st.COVID-19", ("st.COVID-19",), [],
                 id="an-abbreviation-glued-to-a-name-the-scan-takes-away"),
    pytest.param("v 12. kap.ČSN-73 je", ("kap.ČSN-73",), [],
                 id="an-abbreviation-glued-to-a-name-with-diacritics"),
]
# fmt: on


class TestOrdinalsWithCopies:
    """A copy of a name leaves the ordinals of the text as written."""

    @pytest.mark.parametrize(("answer", "copies", "expected"), _COPIES)
    def test_a_copy_keeps_what_is_an_ordinal(self, answer, copies, expected):
        """
        GIVEN an answer with an ordinal and a copy of a name that starts with its word, holds
              it, cuts its run, or follows a number that no ordinal word follows
        WHEN its numbers are checked with the copy
        THEN an ordinal stays one, and a number that is no ordinal is reported
        """
        assert find_ungrounded_numbers(answer, ["nothing"], copies=copies) == expected

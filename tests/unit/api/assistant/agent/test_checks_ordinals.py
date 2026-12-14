"""Tests for which numbers before a dot the number check reads as Czech ordinals.

A Czech ordinal is one or two digits and a dot before one of the Czech words that follow an
ordinal (or a run of such numbers joined by a conjunction, a comma or a dash, ending in one); it
is not checked. The same number before any other word is checked. A copy of a name keeps the
ordinals of the text as written, so that it never changes whether a number is one.
"""

import re

import pytest

from api.assistant.agent import checks
from api.assistant.agent.checks import (
    _ORDINAL_ABBREVIATIONS,
    _ORDINAL_WORDS,
    find_ungrounded_numbers,
    numbers_in,
)
from tests.shared.timing import assert_linear_time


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
    _case("an-abbreviation-glued-to-the-next-word", "v 19. st.Plan", []),
    _case("a-run-joined-by-and", "11. a 12. hodnota", []),
    _case("a-run-joined-by-and-before-a-place", "na 3. a 4. místě", []),
    _case("a-run-joined-by-do", "od 2. do 5. kroku", []),
    _case("a-run-joined-by-az", "2. až 5. krok", []),
    _case("a-run-joined-by-i", "v 2. i 3. kroku", []),
    _case("a-run-joined-by-nebo", "2. nebo 3. kroku", []),
    _case("a-run-joined-by-ci", "2. či 3. kroku", []),
    _case("a-run-with-a-tab-and-two-blanks", "11.\ta\t12.  hodnota", []),
    _case("a-half", "ve 2. polovině roku", []),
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
    _case("a-line-start-number-that-opens-a-list", "1. května", []),
    _case("a-line-start-month-leaves-the-year-too", "5. května 2027\n6. června 2028",
          ["2027", "2028"]),
    _case("a-line-start-ordinal-after-a-numbering-marker", "1. A\n2. 5. května 2027", ["2027"]),
    _case("a-line-start-ordinal-in-a-bullet-item", "- 5. května 2027", ["2027"]),
]
_CHECKED = [
    _case("a-number-before-an-english-word", "The total is 57. million in all", ["57"]),
    _case("a-line-start-number-before-an-english-word", "Budget:\n57. total", ["57"]),
    # A number and a dot that open a list the panel shows as a list number, but a Czech ordinal word
    # right after it makes it an ordinal as before; any other word leaves the number checked.
    _case("a-line-start-number-before-an-english-word-and-a-capital", "5. Million", ["5"]),
    _case("a-line-start-number-before-a-czech-word-that-is-no-ordinal-word", "5. milionů", ["5"]),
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
    _case("an-abbreviation-glued-to-a-name-leaves-the-name-read", "Ve 12. st.Plan 5 x", ["5"]),
    _case("a-run-of-twelve-numbers-checks-the-first-two",
          "1., 2., 3., 4., 5., 6., 7., 8., 9., 10., 11. a 12. krok", ["1", "2"]),
    _case("a-run-of-twelve-numbers-with-bare-commas-is-all-checked",
          "1.,2.,3.,4.,5.,6.,7.,8.,9.,10.,11.,12. krok", [str(n) for n in range(1, 13)]),
    _case("a-decimal-with-a-comma-before-a-word", "1,5. kroku", ["1,5"]),
    _case("a-decimal-with-a-dot-before-a-word", "3.14. kroku", ["3.14"]),
    _case("a-number-before-the-bare-den", "57. den", ["57"]),
    _case("a-number-before-the-bare-interval", "57. interval", ["57"]),
]
# fmt: on


# One form of each entry of ``_ORDINAL_WORDS``, in its order, then of each abbreviation.
# fmt: off
_SAMPLES = [
    "ledna", "února", "března", "dubna", "května", "června", "července", "srpna", "září",
    "října", "listopadu", "prosince",
    "stoletím", "tisíciletím", "léta", "letech", "rokem", "roce", "dnem", "týdne", "měsíci",
    "čtvrtletí", "pololetí", "polovině", "ročníku", "kolem",
    "kroku", "fází", "etapě", "iterací",
    "místě", "pořadí", "v pořadí", "pozici", "nejvyššího",
    "hodnotou", "prvku", "členem", "kvartilu", "percentilem", "decilu", "kvantilu", "položce",
    "expertovi", "odborníka", "názoru", "odpovědi", "otázce", "variantě", "verzí",
    "scénáři", "projektu", "alternativě", "kritéria",
    "kapitole", "části", "oddílu", "odstavci", "článku", "straně", "sloupci", "řádku",
    "st.", "stol.", "kap.", "odst.", "čl.",
]
# fmt: on
_UNITS = ["1. - ", "1. a ", "1., ", "1. do ", "1.\u2013", "11. a "]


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
    pytest.param("Ve 12. st.Plan 5 x", ("Plan 5",), [],
                 id="an-abbreviation-glued-to-a-copy-that-starts-after-its-dot"),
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

    @pytest.mark.parametrize(("answer", "copies", "expected"), _COPIES)
    def test_a_copy_takes_away_only_the_numbers_it_holds(self, answer, copies, expected):
        """
        GIVEN an answer and a copy of a name, as in the rows above
        WHEN its numbers are checked with the copy and without it
        THEN the copy takes away only the numbers it holds, and changes no other number
        """
        plain = find_ungrounded_numbers(answer, ["nothing"])
        held = numbers_in(copies)

        with_copies = find_ungrounded_numbers(answer, ["nothing"], copies=copies)

        assert with_copies == [number for number in plain if number not in held]


class TestOrdinalWords:
    """Each entry of the word list takes the form written for it."""

    def test_every_entry_matches_its_sample(self):
        """
        GIVEN the word and abbreviation patterns, and one written form for each, in order
        WHEN each pattern is matched against its form
        THEN the form matches whole, and there is one form per pattern
        """
        patterns = [*_ORDINAL_WORDS, *_ORDINAL_ABBREVIATIONS]

        for pattern, sample in zip(patterns, _SAMPLES, strict=True):
            assert re.fullmatch(pattern, sample), (pattern, sample)

    @pytest.mark.parametrize("sample", _SAMPLES)
    def test_a_number_before_the_word_is_not_checked(self, sample):
        """
        GIVEN a number and a dot before a form of one of the words
        WHEN the numbers are checked
        THEN the number is not reported
        """
        assert find_ungrounded_numbers(f"Ve 3. {sample} x", ["nothing"]) == []


class TestOrdinalRunsInLinearTime:
    """A long run that ends in no word is read in linear time, with and without copies."""

    @pytest.mark.parametrize("unit", _UNITS)
    def test_a_run_takes_time_in_proportion_to_its_length(self, unit):
        """
        GIVEN one repeated unit of a run of numbers, made once at 25 000 characters and once at
              100 000
        WHEN the numbers are checked, and checked again with a copy of a name, each text read
             three times and the shortest time kept
        THEN the time grows in proportion to the length
        """

        def read(text):
            checks._list_breaks.cache_clear()  # a cached reading would time nothing
            find_ungrounded_numbers(text, [text])
            find_ungrounded_numbers(text, [text], copies=("Plan 1 x",))

        assert_linear_time(lambda n: unit * (n // len(unit)), 100_000, read)

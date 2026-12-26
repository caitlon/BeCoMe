"""Tests for the citation and number grounding checks."""

import pytest

from api.assistant.agent import checks
from api.assistant.agent.checks import (
    check_citations,
    find_ungrounded_numbers,
    remove_citations,
    strip_citations,
    unknown_citations,
)
from tests.shared.timing import assert_linear_time
from tests.unit.api.assistant.agent.text_caches import clear_text_caches

# Every citation-like form, with the numbers it names.
_CITATION_FORMS = [
    ("[1]", {1}),
    ("[1, 2]", {1, 2}),
    ("[1,2]", {1, 2}),
    ("[1; 2]", {1, 2}),
    ("[1 2]", {1, 2}),
    ("[1-3]", {1, 2, 3}),
    ("[1\u20133]", {1, 2, 3}),
    ("[1 - 3]", {1, 2, 3}),
    ("[1, 3-5]", {1, 3, 4, 5}),
    ("[Source 1]", {1}),
    ("[Source: 2]", {2}),
    ("[Source #3]", {3}),
    ("[Source \u21163]", {3}),
    ("[Zdroj.4]", {4}),
    ("[doc1]", {1}),
    ("[\u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a 2]", {2}),
    ("\u30101\u3011", {1}),
    ("\u30101, 2\u3011", {1, 2}),
    ("[12]", {12}),
    ("[123]", {123}),
]

_EACH_FORM = pytest.mark.parametrize(("form", "named"), _CITATION_FORMS)


class TestCheckCitations:
    """Every citation in the answer must name a source that was actually given."""

    def test_true_when_the_answer_has_no_citations(self):
        """
        GIVEN an answer without a citation
        WHEN the citations are checked
        THEN the answer passes
        """
        assert check_citations("The method combines a mean and a median.", {1, 2}) is True

    def test_true_when_every_citation_is_valid(self):
        """
        GIVEN an answer citing sources 1 and 2, both given
        WHEN the citations are checked
        THEN the answer passes
        """
        assert check_citations("See [1] and [2].", {1, 2}) is True

    def test_false_when_a_citation_was_not_given(self):
        """
        GIVEN an answer citing source 3, which was never given
        WHEN the citations are checked
        THEN the answer fails
        """
        assert check_citations("See [3].", {1, 2}) is False

    @_EACH_FORM
    def test_reads_every_citation_like_form(self, form: str, named: set[int]):
        """
        GIVEN a citation written in one of the accepted forms
        WHEN the citations are checked against exactly the numbers it names
        THEN it passes, and it fails when the sources given are none
        """
        answer = f"The mean is used {form}."

        assert check_citations(answer, named) is True
        assert check_citations(answer, set()) is False

    def test_expands_a_range(self):
        """
        GIVEN the citation [1-3]
        WHEN source 2, inside the range, was never given
        THEN the answer fails
        """
        assert check_citations("See [1-3].", {1, 3}) is False
        assert check_citations("See [1-3].", {1, 2, 3}) is True

    def test_expands_an_en_dash_range(self):
        """
        GIVEN the citation [1-3] written with an en dash
        WHEN source 2, inside the range, was never given
        THEN the answer fails
        """
        assert check_citations("See [1\u20133].", {1, 3}) is False

    def test_source_zero_is_never_valid(self):
        """
        GIVEN the citation [0]
        WHEN the sources given are numbered from one
        THEN the answer fails
        """
        assert check_citations("See [0].", {1, 2}) is False

    def test_a_bracket_holding_decimals_is_not_a_citation(self):
        """
        GIVEN a bracket with decimal numbers
        WHEN the citations are checked with no sources at all
        THEN the answer passes, because the bracket is not a citation
        """
        assert check_citations("The range is [11.54, 14.19].", set()) is True

    def test_a_bracket_of_four_digits_is_not_a_citation(self):
        """
        GIVEN the bracket [2024]
        WHEN the citations are checked with no sources at all
        THEN the answer passes
        """
        assert check_citations("Published [2024].", set()) is True

    def test_a_bracket_of_words_is_not_a_citation(self):
        """
        GIVEN a bracket with no number in it
        WHEN the citations are checked with no sources at all
        THEN the answer passes
        """
        assert check_citations("Use the [Results] page.", set()) is True

    def test_a_markdown_link_counts_as_its_citation(self):
        """
        GIVEN the markdown link [3](https://becomify.app/docs)
        WHEN source 3 was never given
        THEN the answer fails, and it passes when source 3 was given
        """
        answer = "See [3](https://becomify.app/docs)."

        assert check_citations(answer, {1}) is False
        assert check_citations(answer, {3}) is True


class TestFindUngroundedNumbers:
    """A number must be backed by a grounding text, or it is flagged."""

    def test_no_numbers_in_the_answer_means_nothing_ungrounded(self):
        """
        GIVEN an answer without numbers
        WHEN the numbers are checked
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("The panel disagreed.", ["some text"]) == []

    def test_a_grounded_number_is_not_flagged(self):
        """
        GIVEN an answer number that the grounding text states
        WHEN the numbers are checked
        THEN nothing is flagged
        """
        answer = "The best compromise is 14.31 percent."
        grounding = ["The best compromise centroid is 14.31."]

        assert find_ungrounded_numbers(answer, grounding) == []

    def test_an_invented_number_is_flagged(self):
        """
        GIVEN an answer number that the grounding text does not state
        WHEN the numbers are checked
        THEN it is flagged as written
        """
        answer = "The best compromise is 99.99 percent."
        grounding = ["The best compromise centroid is 14.31."]

        assert find_ungrounded_numbers(answer, grounding) == ["99.99"]

    def test_trailing_zeros_do_not_cause_a_false_positive(self):
        """
        GIVEN 5.9700 in the answer and 5.97 in the grounding
        WHEN the numbers are checked
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("Delta max is 5.9700.", ["Maximum error: 5.97"]) == []

    def test_a_number_from_the_question_is_grounded_when_passed(self):
        """
        GIVEN a number the user wrote, passed as grounding
        WHEN the answer repeats it
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("With 7 experts...", ["We have 7 experts"]) == []

    @_EACH_FORM
    def test_citation_like_brackets_are_not_numbers(self, form: str, named: set[int]):
        """
        GIVEN a citation in one of the accepted forms
        WHEN the numbers are checked against a grounding with no digits
        THEN its digits are not flagged
        """
        assert named
        assert find_ungrounded_numbers(f"See {form} for the formula.", ["no digits"]) == []

    def test_a_decimal_in_square_brackets_is_still_checked(self):
        """
        GIVEN a bracket holding two decimals, one of them in the grounding
        WHEN the numbers are checked
        THEN the other is flagged
        """
        answer = "The range is [11.54, 14.19]."

        assert find_ungrounded_numbers(answer, ["lower 11.54"]) == ["14.19"]

    def test_a_bracket_of_four_digits_is_still_checked(self):
        """
        GIVEN the bracket [2024] and a grounding without it
        WHEN the numbers are checked
        THEN 2024 is flagged
        """
        assert find_ungrounded_numbers("Published [2024].", ["nothing"]) == ["2024"]

    def test_list_numbering_is_not_a_number(self):
        """
        GIVEN a numbered list and a grounding with no digits
        WHEN the numbers are checked
        THEN the item numbers are not flagged
        """
        answer = "Steps:\n1. Collect opinions\n2) Run the calculation\n  3. Read the result"

        assert find_ungrounded_numbers(answer, ["no digits"]) == []

    def test_a_number_at_the_start_of_a_line_is_still_checked(self):
        """
        GIVEN a line that opens with a decimal rather than a list marker
        WHEN the numbers are checked against a grounding without it
        THEN the decimal is flagged
        """
        assert find_ungrounded_numbers("5.97 was the error", ["nothing"]) == ["5.97"]

    def test_the_url_of_a_markdown_link_is_not_read(self):
        """
        GIVEN a markdown link whose target holds digits
        WHEN the numbers are checked
        THEN the target's digits are not flagged, while the link text still is
        """
        answer = "See [the 2024 docs](https://becomify.app/docs/v12/page5)."

        assert find_ungrounded_numbers(answer, ["nothing"]) == ["2024"]

    def test_the_relative_target_of_a_markdown_link_is_not_read(self):
        """
        GIVEN a markdown link whose target is a relative path with digits
        WHEN the numbers are checked
        THEN the target's digits are not flagged
        """
        answer = "See [the docs](/docs/v12/page5) and [this step](#step-3)."

        assert find_ungrounded_numbers(answer, ["nothing"]) == []

    @pytest.mark.parametrize(
        "answer",
        [
            "See [see the formula](method.md#step-3).",
            "See [the guide](guide2.md).",
            "See [a](doc1).",
        ],
    )
    def test_a_bare_relative_link_target_is_not_read(self, answer: str):
        """
        GIVEN a markdown link whose target is a bare relative file with digits
        WHEN the numbers are checked
        THEN the target's digits are not flagged
        """
        assert find_ungrounded_numbers(answer, ["nothing"]) == []

    def test_a_number_that_is_a_link_is_read_without_its_target(self):
        """
        GIVEN a number written as a markdown link
        WHEN the numbers are checked
        THEN it is flagged, as the panel shows it bare, and the target is not
        """
        answer = "See [1](https://becomify.app/docs/v12/page5)."

        assert find_ungrounded_numbers(answer, ["nothing"]) == ["1"]

    def test_a_bare_url_is_not_read(self):
        """
        GIVEN a bare URL with digits in it
        WHEN the numbers are checked
        THEN the URL's digits are not flagged
        """
        answer = "Visit https://becomify.app/docs/step-3/12345 now, or http://example.org/7."

        assert find_ungrounded_numbers(answer, ["nothing"]) == []

    def test_a_token_next_to_a_letter_or_underscore_is_not_a_number(self):
        """
        GIVEN model names, ids and ordinals with digits in them
        WHEN the numbers are checked
        THEN none is flagged
        """
        answer = "Qwen3 and doc1 and 1st and H2O and 20px and a_5 and 5_b and \u010d7"

        assert find_ungrounded_numbers(answer, ["nothing"]) == []

    def test_a_number_beside_punctuation_is_a_number(self):
        """
        GIVEN numbers next to a percent sign, a full stop and brackets
        WHEN the numbers are checked
        THEN each is flagged without the punctuation
        """
        answer = "It is 20%, or 14.19. Also (5.97)."

        assert find_ungrounded_numbers(answer, ["nothing"]) == ["20", "14.19", "5.97"]

    def test_a_minus_at_the_start_of_the_text_is_a_sign(self):
        """
        GIVEN -5 at the very start of the answer
        WHEN the grounding only has 5
        THEN -5 is flagged with its sign
        """
        assert find_ungrounded_numbers("-5 is low", ["5"]) == ["-5"]

    def test_a_minus_after_whitespace_is_a_sign(self):
        """
        GIVEN -5 after a space
        WHEN the grounding only has 5
        THEN -5 is flagged with its sign
        """
        assert find_ungrounded_numbers("it is -5", ["5"]) == ["-5"]

    def test_a_minus_after_an_opening_bracket_is_a_sign(self):
        """
        GIVEN -5 after an opening bracket
        WHEN the grounding only has 5, and then when it has -5
        THEN -5 is flagged, and then it is not
        """
        assert find_ungrounded_numbers("it is (-5)", ["5"]) == ["-5"]
        assert find_ungrounded_numbers("it is (-5)", ["-5"]) == []

    def test_a_hyphen_between_numbers_is_a_range(self):
        """
        GIVEN the range 20-40
        WHEN the grounding has 20 and 40
        THEN nothing is flagged, because it is two numbers and no minus sign
        """
        assert find_ungrounded_numbers("Between 20-40 percent", ["20 and 40"]) == []

    def test_an_en_dash_between_numbers_is_a_range(self):
        """
        GIVEN the range 20 to 40 written with an en dash
        WHEN the grounding has 20 and 40
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("Between 20\u201340 percent", ["20 and 40"]) == []

    def test_the_unicode_minus_is_a_sign(self):
        """
        GIVEN a number written with the Unicode minus
        WHEN the grounding has -5, and then when it only has 5
        THEN it is grounded, and then flagged as written
        """
        assert find_ungrounded_numbers("It is \u22125", ["-5"]) == []
        assert find_ungrounded_numbers("It is \u22125", ["5"]) == ["\u22125"]

    @pytest.mark.parametrize("space", [" ", "\u00a0", "\u202f"])
    def test_space_grouped_thousands_are_one_number(self, space: str):
        """
        GIVEN 1 000 written with one of the three space characters
        WHEN the grounding states 1000, and then only 1 and 0
        THEN it is grounded, and then flagged as one number
        """
        written = f"1{space}000"

        assert find_ungrounded_numbers(f"About {written} people", ["total: 1000"]) == []
        assert find_ungrounded_numbers(f"About {written} people", ["1 and 0"]) == [written]

    def test_space_grouped_thousands_with_a_decimal_comma(self):
        """
        GIVEN 1 000,5
        WHEN the grounding states 1000.5
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("It is 1 000,5 units", ["value 1000.5"]) == []

    def test_a_group_of_four_digits_is_not_a_thousands_group(self):
        """
        GIVEN 1 0000
        WHEN the grounding has 1 and 0000
        THEN nothing is flagged, because it is two numbers
        """
        assert find_ungrounded_numbers("It is 1 0000", ["1 and 0000"]) == []

    @pytest.mark.parametrize(
        ("answer", "expected"),
        [
            ("In Q3 250 000 CZK was spent.", ["250 000"]),
            ("For A1 120 units.", ["120"]),
            ("Option B2 100 %.", ["100"]),
            ("Q12\u00a0345 678", ["345 678"]),
            ("**Q3** 250 000", ["250 000"]),
            ("Q3 250,5", ["250,5"]),
            ("A1 120 A2 130", ["120", "130"]),
            ("m2 500", ["500"]),
            ("Q3 250 000km", []),
            ("x_1 200", ["200"]),
            ("\u00fasek3 250 000", ["250 000"]),
        ],
    )
    def test_the_digits_that_end_a_word_open_no_thousands_group(
        self, answer: str, expected: list[str]
    ):
        """
        GIVEN a word that ends in a digit, a space and a number
        WHEN the grounding has nothing
        THEN the number after the word is reported as it is written, unless a letter is glued
             to it
        """
        assert find_ungrounded_numbers(answer, []) == expected

    def test_a_grounding_number_after_a_word_with_a_digit_is_read_without_that_digit(self):
        """
        GIVEN a grounding that writes Q3 250 000
        WHEN the answer says 250 000, and then 3250000
        THEN the first is grounded and the second is flagged
        """
        assert find_ungrounded_numbers("It is 250 000", ["Q3 250 000"]) == []
        assert find_ungrounded_numbers("It is 3250000", ["Q3 250 000"]) == ["3250000"]

    @pytest.mark.parametrize(
        ("answer", "grounding", "reported"),
        [
            ("gpt-4 128 000 tokens", ["128000"], ["4"]),
            ("gpt-4 128 000 tokens", [], ["4 128 000"]),
            ("gpt-4 128 000 tokens", ["4 and 128000"], []),
            ("gpt-4 128 000 tokens", ["gpt-4 128 000 tokens"], []),
            ("It takes 128000", ["gpt-4 128 000 tokens"], []),
            ("Q3-4 250 000 CZK", ["250000"], ["4"]),
            ("peak-3 500", ["3500"], []),
            ("peak-3 500", ["500"], ["3 500"]),
            ("peak-3 500 000", ["3500000"], []),
            ("peak-3 000 000", ["3 and 0"], ["3 000 000"]),
            ("phase-4 000 500", ["4 and 500"], ["4 000 500"]),
            ("Change-5 000 000", ["5 and 0"], ["5 000 000"]),
            ("EUR-4 128 000", ["128000"], ["-4 128 000"]),
            ("EUR-CZK-4 128 000", ["128000"], ["4 128 000"]),
            ("5 mil-7 500 000", ["5, 7, 500000"], ["7 500 000"]),
            ("20-4 128 000", ["20 and 128000"], ["4 128 000"]),
        ],
    )
    def test_a_digit_after_a_word_and_a_hyphen_may_be_a_number_of_its_own(
        self, answer: str, grounding: list[str], reported: list[str]
    ):
        """
        GIVEN a word, a hyphen, a digit and groups of thousands, and a grounding
        WHEN the numbers are checked
        THEN the number is supported as a whole or as two, when two or more groups follow the
             digit, the first of them does not start with 0, the word is no currency and no number
             stands before it
        """
        assert find_ungrounded_numbers(answer, grounding) == reported

    def test_the_numbers_of_a_name_hold_the_whole_and_both_parts(self):
        """
        GIVEN a name that holds a word, a hyphen, a digit and a group of thousands
        WHEN the numbers the name holds are read
        THEN the whole and both numbers that it may be are listed
        """
        assert checks.numbers_in(["gpt-4 128 000"]) == {"4 128 000", "4", "128 000"}

    def test_a_glued_amount_grounds_its_whole_and_no_part_beside_a_zero_led_group(self):
        """
        GIVEN a grounding that writes an amount right after its currency, with a last group that
              starts with zero
        WHEN the answer states a part of that amount, and then the whole
        THEN the part is flagged, as no list of two numbers can be read there, and the whole is
             supported
        """
        assert find_ungrounded_numbers("It is 0", ["CZK5 000"]) == ["0"]
        assert find_ungrounded_numbers("It is 5", ["CZK5 000"]) == ["5"]
        assert find_ungrounded_numbers("It is 12", ["K\u010d12 000"]) == ["12"]
        assert find_ungrounded_numbers("It is 5 000", ["CZK5 000"]) == []

    def test_comma_thousands_with_a_dot_decimal_are_one_number(self):
        """
        GIVEN 1,234.56
        WHEN the grounding states 1234.56, and then only 1 and 234.56
        THEN it is grounded, and then flagged as one number
        """
        assert find_ungrounded_numbers("It is 1,234.56", ["1234.56"]) == []
        assert find_ungrounded_numbers("It is 1,234.56", ["1 and 234.56"]) == ["1,234.56"]

    def test_a_czech_decimal_comma_reads_as_a_decimal(self):
        """
        GIVEN 14,19
        WHEN the grounding states 14.19
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("It is 14,19", ["peak 14.19"]) == []

    def test_a_comma_list_is_grounded_by_its_members(self):
        """
        GIVEN (6,8,11)
        WHEN the grounding states 6, 8 and 11, and then only 6 and 8
        THEN it is grounded, and then flagged as written
        """
        assert find_ungrounded_numbers("Values (6,8,11)", ["6 8 11"]) == []
        assert find_ungrounded_numbers("Values (6,8,11)", ["6 8"]) == ["6,8,11"]

    def test_comma_thousands_are_grounded_by_the_whole_number(self):
        """
        GIVEN 1,234
        WHEN the grounding states 1234, and then only 1 and 234
        THEN it is grounded both times, and it is flagged when neither reading holds
        """
        assert find_ungrounded_numbers("It is 1,234", ["1234"]) == []
        assert find_ungrounded_numbers("It is 1,234", ["1 and 234"]) == []
        assert find_ungrounded_numbers("It is 1,234", ["1 and 235"]) == ["1,234"]

    def test_a_number_the_data_rounds_to_is_grounded(self):
        """
        GIVEN 14.1923076923 in the data
        WHEN the answer says 14.19, 14.2 or 14
        THEN nothing is flagged, but 15 is
        """
        grounding = ["Best compromise: peak=14.1923076923"]

        assert find_ungrounded_numbers("It is 14.19", grounding) == []
        assert find_ungrounded_numbers("It is 14.2", grounding) == []
        assert find_ungrounded_numbers("It is 14", grounding) == []
        assert find_ungrounded_numbers("It is 15", grounding) == ["15"]

    def test_a_number_the_data_truncates_to_is_grounded(self):
        """
        GIVEN 5.9789 in the data
        WHEN the answer says 5.97 (truncated) or 5.98 (rounded)
        THEN nothing is flagged, but 5.96 is
        """
        grounding = ["Maximum error: 5.9789"]

        assert find_ungrounded_numbers("It is 5.97", grounding) == []
        assert find_ungrounded_numbers("It is 5.98", grounding) == []
        assert find_ungrounded_numbers("It is 5.96", grounding) == ["5.96"]

    def test_a_tie_rounds_half_up(self):
        """
        GIVEN 2.5 in the data
        WHEN the answer says 3
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("It is 3", ["value 2.5"]) == []

    def test_precision_beyond_a_float_is_kept(self):
        """
        GIVEN a value with 27 significant digits in the data
        WHEN the answer quotes it to two decimals
        THEN nothing is flagged, and a different value with the same float is
        """
        grounding = ["123456789012345678.123456789"]

        assert find_ungrounded_numbers("It is 123456789012345678.12", grounding) == []
        assert find_ungrounded_numbers("It is 123456789012345678.99", grounding) == [
            "123456789012345678.99"
        ]

    def test_a_percentage_is_compared_as_written(self):
        """
        GIVEN 20 % in the answer
        WHEN the grounding only has 0.2
        THEN 20 is flagged
        """
        assert find_ungrounded_numbers("About 20 % agree", ["share 0.2"]) == ["20"]

    def test_a_grounding_token_next_to_a_letter_grounds_nothing(self):
        """
        GIVEN a grounding that only mentions Qwen3
        WHEN the answer says 3
        THEN 3 is flagged
        """
        assert find_ungrounded_numbers("It is 3", ["the Qwen3 model"]) == ["3"]

    def test_each_number_is_reported_once_in_order_of_first_appearance(self):
        """
        GIVEN repeated ungrounded numbers
        WHEN the numbers are checked
        THEN each comes back once, in the order it first appeared
        """
        answer = "9, 7, 9, 3, 7"

        assert find_ungrounded_numbers(answer, ["nothing"]) == ["9", "7", "3"]

    def test_an_english_triplet_is_read_number_by_number(self):
        """
        GIVEN (11.54, 14.19, 17.19) and a grounding that lacks the last
        WHEN the numbers are checked
        THEN only the last is flagged
        """
        answer = "The compromise is (11.54, 14.19, 17.19)."

        assert find_ungrounded_numbers(answer, ["11.54 and 14.19"]) == ["17.19"]

    def test_a_czech_triplet_is_read_number_by_number(self):
        """
        GIVEN (11,54; 14,19; 17,19) and a grounding written with dots
        WHEN the numbers are checked
        THEN nothing is flagged, and the last is flagged once it is missing
        """
        answer = "Kompromis je (11,54; 14,19; 17,19)."

        assert find_ungrounded_numbers(answer, ["11.54 14.19 17.19"]) == []
        assert find_ungrounded_numbers(answer, ["11.54 14.19"]) == ["17,19"]

    @pytest.mark.parametrize(
        "line",
        [
            "- 1) item",
            "> 1. quoted",
            "* _1._ emphasised",
            "### 1. Result",
        ],
    )
    def test_decorated_list_numbering_is_not_a_number(self, line: str):
        """
        GIVEN a list item numbered behind a bullet, a quote or a heading mark, and a number in
              emphasis (a title number) behind a bullet
        WHEN the numbers are checked against a grounding with no digits
        THEN the number is not flagged
        """
        assert find_ungrounded_numbers(f"Steps:\n{line}", ["no digits"]) == []

    @pytest.mark.parametrize(
        "line",
        [
            "(1) first",
            "**1.** Compute the mean",
            "  - (1) nested",
        ],
    )
    def test_a_number_the_panel_shows_as_text_is_a_number(self, line: str):
        """
        GIVEN a line whose number the chat panel shows as written, not as list numbering: a
              bracketed number, a bold one that joins the paragraph before it, a bullet's text
        WHEN the numbers are checked against a grounding with no digits
        THEN the number is flagged
        """
        assert find_ungrounded_numbers(f"Steps:\n{line}", ["no digits"]) == ["1"]

    def test_an_ordinal_inside_a_sentence_is_not_a_number(self):
        """
        GIVEN a Czech ordinal (a number, a dot, a Czech word that follows an ordinal)
        WHEN the numbers are checked against a grounding with no digits
        THEN the ordinal is not flagged
        """
        assert find_ungrounded_numbers("Ve 2. kroku se pocita mediana.", ["nothing"]) == []

    def test_an_ordinal_before_a_czech_word_with_a_diacritic(self):
        """
        GIVEN an ordinal followed by a Czech word written with a diacritic
        WHEN the numbers are checked
        THEN the ordinal is not flagged
        """
        answer = "Ve 3. \N{LATIN SMALL LETTER C WITH CARON}\N{LATIN SMALL LETTER A WITH ACUTE}sti"

        assert find_ungrounded_numbers(answer, ["nothing"]) == []

    def test_a_number_that_ends_a_sentence_is_still_checked(self):
        """
        GIVEN an ungrounded number followed by a full stop and a capital
        WHEN the numbers are checked
        THEN the number is reported
        """
        answer = "The count is 13. The panel agreed."

        assert find_ungrounded_numbers(answer, ["nothing"]) == ["13"]

    def test_a_number_that_ends_a_sentence_before_a_capital_with_a_diacritic(self):
        """
        GIVEN an ungrounded number, a full stop, and a capital letter with a diacritic
        WHEN the numbers are checked
        THEN the number is reported
        """
        answer = "The count is 13. \N{LATIN CAPITAL LETTER C WITH CARON}ast two."

        assert find_ungrounded_numbers(answer, ["nothing"]) == ["13"]

    def test_three_digits_and_a_dot_are_not_an_ordinal(self):
        """
        GIVEN a three-digit number, a full stop, and a lowercase word
        WHEN the numbers are checked
        THEN the number is reported
        """
        assert find_ungrounded_numbers("It is 123. and so on", ["nothing"]) == ["123"]

    @pytest.mark.parametrize(
        "token",
        ["v1.2.3", "Qwen3.5", "Qwen3.5-9B", "doc1", "1st", "H2O", "Python3.13.7"],
    )
    def test_a_token_mixing_letters_and_digits_is_dropped_whole(self, token: str):
        """
        GIVEN a version, a model name or an identifier with a dot-joined digit tail
        WHEN the numbers are checked against a grounding with no digits
        THEN no part of it is flagged
        """
        assert find_ungrounded_numbers(f"We used {token} here.", ["nothing"]) == []

    def test_a_decimal_next_to_a_unit_is_not_read_in_pieces(self):
        """
        GIVEN a decimal glued to a unit
        WHEN the numbers are checked
        THEN neither the integer nor the fraction part is flagged
        """
        assert find_ungrounded_numbers("It is 8.5mm wide.", ["nothing"]) == []

    @pytest.mark.parametrize(
        "date",
        [
            "2026-09-29",
            # The two other hyphens a model writes.
            "2027\u201105\u201117",
            "2027-05-17T10:30:00\u201105:00",
            "2027-05-17T10:30\u221205:00",
            "2027\u201005\u201017",
            "29.09.2026",
            "29. 9. 2026",
            "1.10.2025",
            # The first and the last day of the years, months and days a date can hold.
            "1. 1. 1000",
            "31. 12. 2199",
            "01.01.1000",
            "1000-01-01",
            "2199-12-31",
            # The digits of other scripts: full-width, then Arabic-Indic.
            "\uff11\uff17. \uff15. \uff12\uff10\uff12\uff17",
            "\uff12\uff10\uff12\uff17-\uff10\uff15-\uff11\uff17",
            "\u0663\u0661.\u0661\u0662.\u0662\u0660\u0662\u0666",
            # A no-break space, or a narrow one, after a dot.
            "17.\u00a05.\u00a02027",
            "17.\u202f5.\u202f2027",
            "17. 5.\u00a02027",
            "17.\u00a05. 2027",
            # An ISO date with its time.
            "2027-05-17T10:30",
            "2027-05-17T00:00:00",
            "2027-05-17T23:59:59Z",
            "2027-05-17T10:30Z",
            "2027-05-17T10:30+02:00",
            "2027-05-17T10:30:00-0530",
            "2027-05-17T10:30:00+02",
            "2027-05-17T10:30/2027-05-18T11:45",
            # An amount cannot begin with the letter of a zone, and an emphasis mark ends a time.
            "2027-05-17T10:30:00Z %",
            "_2027-05-17T10:30:00Z_",
            "__2027-05-17T10:30:00Z__",
        ],
    )
    def test_a_date_is_not_a_number(self, date: str):
        """
        GIVEN a date written in ISO or dotted form
        WHEN the numbers are checked against a grounding with no digits
        THEN no part of the date is flagged
        """
        assert find_ungrounded_numbers(f"Calculated on {date} by the panel.", ["nothing"]) == []

    @pytest.mark.parametrize(
        ("written", "reported"),
        [
            ("1. 1. 7001", ["1", "7001"]),
            ("1. 1. 0999", ["1", "0999"]),
            ("1. 1. 2200", ["1", "2200"]),
            ("0. 1. 2027", ["0", "1", "2027"]),
            ("32. 1. 2027", ["32", "1", "2027"]),
            ("1. 0. 2027", ["1", "0", "2027"]),
            ("1. 13. 2027", ["1", "13", "2027"]),
            ("7001-01-01", ["7001", "01"]),
            ("0999-01-02", ["0999", "01", "02"]),
            ("2200-01-02", ["2200", "01", "02"]),
            ("2027-00-02", ["2027", "00", "02"]),
            ("2027-13-02", ["2027", "13", "02"]),
            ("2027-01-00", ["2027", "01", "00"]),
            ("2027-01-32", ["2027", "01", "32"]),
            ("1.\u00a01.\u00a07001", ["1", "7001"]),
            ("7001-01-01T10:30", ["7001", "01", "30"]),
            ("\uff11. \uff11. \uff17\uff10\uff10\uff11", ["\uff11", "\uff17\uff10\uff10\uff11"]),
        ],
    )
    def test_digits_outside_the_calendar_are_no_date(self, written: str, reported: list[str]):
        """
        GIVEN digits laid out as a date whose year, month or day no date in an answer holds
        WHEN the numbers are checked against a grounding with no digits
        THEN each of them is reported
        """
        answer = f"Calculated on {written} by the panel."
        assert find_ungrounded_numbers(answer, ["nothing"]) == reported

    @pytest.mark.parametrize(
        ("after", "reported"),
        [
            ("T24:30", ["30"]),
            ("T10:60", ["60"]),
            ("T10:30:61", ["30", "61"]),
            ("T10:305", ["305"]),
            ("T10:30:7001", ["30", "7001"]),
            ("T10:30.7001", ["30.7001"]),
            ("T10:30-5", ["30", "5"]),
            ("T10:30\u20115", ["30", "5"]),
            ("T10:30\u22125", ["30", "5"]),
            ("T10:30+7001", ["30", "7001"]),
            ("T10:30+15:00", ["30", "15", "00"]),
            ("T10:30+02:60", ["30", "02", "60"]),
            ("T10:30Z7001", []),
            ("T12:50 000", ["50 000"]),
            ("T12:50\u00a0000", ["50\u00a0000"]),
            ("T10:50%", ["50"]),
            ("T10:50 %", ["50"]),
            ("T12:50\u202f000", ["50\u202f000"]),
            ("T10:50\u00a0%", ["50"]),
            ("T10:50\u202f%", ["50"]),
            ("T10:50\u2030", ["50"]),
            ("T10:30-12\u2030", ["30", "12"]),
            ("T10:30,5", ["30,5"]),
            ("T10:30 2027", ["2027"]),
            ("T10:30:00Z 100", ["100"]),
            (" 10:30", ["10", "30"]),
        ],
    )
    def test_what_is_no_time_after_a_date_is_checked(self, after: str, reported: list[str]):
        """
        GIVEN an ISO date with digits after it that are no ISO time
        WHEN the numbers are checked against a grounding with no digits
        THEN the digits are read as if the date alone were dropped
        """
        assert find_ungrounded_numbers(f"on 2027-05-17{after} x", ["nothing"]) == reported

    def test_a_minus_after_an_equals_sign_is_a_sign(self):
        """
        GIVEN the project block's ``lower=-2.50``
        WHEN the answer says -2.5, and then 2.5
        THEN -2.5 is grounded and 2.5 is not
        """
        grounding = ["Median: lower=-2.50, peak=1.00"]

        assert find_ungrounded_numbers("The lower bound is -2.5.", grounding) == []
        assert find_ungrounded_numbers("The lower bound is 2.5.", grounding) == ["2.5"]


class TestStripCitations:
    """Citation-like brackets can be removed from a text on their own."""

    @_EACH_FORM
    def test_removes_every_citation_like_form(self, form: str, named: set[int]):
        """
        GIVEN a citation in one of the accepted forms
        WHEN citations are stripped
        THEN the words around it remain and it does not
        """
        assert named
        assert strip_citations(f"The mean {form} is used.").split() == [
            "The",
            "mean",
            "is",
            "used.",
        ]

    def test_removes_the_link_target_that_follows_a_citation(self):
        """
        GIVEN a citation written as a markdown link
        WHEN citations are stripped
        THEN the target goes with it
        """
        assert strip_citations("See [1](https://becomify.app/docs) now").split() == ["See", "now"]

    def test_keeps_a_parenthesis_that_is_not_a_link_target(self):
        """
        GIVEN a citation followed by a space and a parenthesis
        WHEN citations are stripped
        THEN the parenthesis stays
        """
        assert strip_citations("Result [1] (5 experts)").split() == ["Result", "(5", "experts)"]

    def test_keeps_a_bracket_that_is_not_a_citation(self):
        """
        GIVEN a bracket holding decimals
        WHEN citations are stripped
        THEN the text is unchanged
        """
        text = "The range is [11.54, 14.19]."

        assert strip_citations(text) == text

    def test_a_text_without_brackets_is_unchanged(self):
        """
        GIVEN a text without brackets
        WHEN citations are stripped
        THEN the text is unchanged
        """
        assert strip_citations("No brackets, 5 experts.") == "No brackets, 5 experts."


class TestSignsAfterSeparators:
    """A minus after a comma, a semicolon or a colon is a sign."""

    @pytest.mark.parametrize(
        "answer",
        ["The bounds are (-5,-3).", "The peak:-3 is low.", "It is [-5.5,-3.5].", "Set 1;-3 now"],
    )
    def test_a_minus_after_a_separator_is_a_sign(self, answer: str):
        """
        GIVEN negative numbers written right after a comma, a colon or a semicolon
        WHEN the grounding states them with their signs
        THEN nothing is flagged
        """
        grounding = ["-5 -3 -5.5 -3.5 1"]

        assert find_ungrounded_numbers(answer, grounding) == []

    def test_the_same_numbers_without_signs_are_not_grounded_by_negatives(self):
        """
        GIVEN a grounding that only has negative values
        WHEN the answer says the positive ones after a separator
        THEN they are flagged
        """
        assert find_ungrounded_numbers("It is (5,3).", ["-5 -3"]) == ["5,3"]


class TestCompactLists:
    """Comma-joined elements may carry a dot decimal."""

    def test_a_compact_list_with_a_dot_decimal_is_read_element_by_element(self):
        """
        GIVEN (6,8.75,11)
        WHEN the grounding states 6, 8.75 and 11
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("Values (6,8.75,11)", ["6 8.75 11"]) == []

    def test_a_compact_pair_with_a_dot_decimal(self):
        """
        GIVEN 5,3.5
        WHEN the grounding states 5 and 3.5, and then 5.3 and 5
        THEN it is grounded, and then flagged as written
        """
        assert find_ungrounded_numbers("Pair 5,3.5", ["5 3.5"]) == []
        assert find_ungrounded_numbers("Pair 5,3.5", ["5.3 5"]) == ["5,3.5"]

    def test_a_compact_list_with_a_dot_decimal_is_not_a_decimal_comma(self):
        """
        GIVEN 5,3.5, which no single number can be
        WHEN the grounding states only 7 and 3.5
        THEN it is flagged, because the element 5 is missing
        """
        assert find_ungrounded_numbers("Pair 5,3.5", ["7 3.5"]) == ["5,3.5"]


class TestSpaceGroupedLists:
    """Space-separated groups of three digits can be a list as well as one number."""

    def test_three_hundreds_are_grounded_by_their_members(self):
        """
        GIVEN (100 200 300)
        WHEN the grounding states 100, 200 and 300 separately
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("Values (100 200 300)", ["100, 200, 300"]) == []

    def test_a_thousand_is_still_grounded_by_the_whole_number(self):
        """
        GIVEN 1 000
        WHEN the grounding states 1000
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("It is 1 000", ["1000"]) == []

    def test_a_group_list_with_a_missing_member_is_flagged(self):
        """
        GIVEN (100 200 300)
        WHEN the grounding lacks 300 and is not their concatenation
        THEN the token is flagged
        """
        assert find_ungrounded_numbers("Values (100 200 300)", ["100 200"]) == ["100 200 300"]


class TestOrdinalsStayOnOneLine:
    """An ordinal's whitespace does not cross a line break."""

    def test_a_number_ending_a_line_before_a_lowercase_line_is_still_checked(self):
        """
        GIVEN "8." at the end of a line and a lowercase word on the next
        WHEN the grounding has no 8
        THEN 8 is reported
        """
        assert find_ungrounded_numbers("The median is 8.\nthe next", ["nothing"]) == ["8"]

    @pytest.mark.parametrize("gap", [" ", "\t", "\xa0", "\N{NARROW NO-BREAK SPACE}"])
    def test_a_space_tab_or_no_break_space_still_makes_an_ordinal(self, gap: str):
        """
        GIVEN an ordinal followed by a space, a tab or a no-break space
        WHEN the numbers are checked
        THEN it is not flagged
        """
        assert find_ungrounded_numbers(f"Ve 2.{gap}kroku", ["nothing"]) == []


class TestCompoundNames:
    """A digit run after letters and a hyphen belongs to a name."""

    @pytest.mark.parametrize(
        "name",
        [
            *("COVID-19", "GPT-4", "ISO-8601", "SARS-2.1", "N-95", "Euro-6", "RON-95"),
            *("MW-7", "KC-135", "COVID\u201119", "GPT\u20114"),
        ],
    )
    def test_a_name_with_a_hyphenated_number_is_not_a_number(self, name: str):
        """
        GIVEN a name such as COVID-19
        WHEN the numbers are checked against a grounding with no digits
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers(f"Data on {name} cases", ["nothing"]) == []

    @pytest.mark.parametrize(
        "answer",
        [
            "5 COVID-19",
            "5 GPT-4 runs",
            "5 ISO-8601",
            "5 \u010cSN-73",
            "5 SARS-2.1",
            "5 N-95 masks",
            "5 A-4 a day",
            "5 A-4 a jedna A-3",
            "5 Euro-6",
            "5 RON-95",
            "5 Points-7",
            "5 Points-7 Pointsman",
        ],
        ids=ascii,
    )
    def test_a_name_after_a_number_is_not_its_unit(self, answer: str):
        """
        GIVEN a number, a space and a name with a hyphenated number
        WHEN the grounding has nothing
        THEN only the first number is flagged
        """
        assert find_ungrounded_numbers(answer, ["nothing"]) == ["5"]

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("5 Points-7 Points", ["5", "7"]),
            ("5 MW\u20117 MW", ["5", "7"]),
            ("3 COVID-19 waves", ["3"]),
        ],
    )
    def test_only_a_word_that_follows_both_numbers_is_the_unit_of_the_first(
        self, answer: str, reported: list[str]
    ):
        """
        GIVEN a number, a word before a hyphen and a second number, then the word or another one
        WHEN the grounding has nothing
        THEN the second number is flagged only when the same word follows it
        """
        assert find_ungrounded_numbers(answer, ["nothing"]) == reported

    @pytest.mark.parametrize(
        ("answer", "grounding", "reported"),
        [
            ("Change-5 000 CZK", ["5000"], []),
            ("Change-5 000 CZK", [], ["5 000"]),
            ("GPT-4 128 000 tokens", ["128000"], []),
            ("GPT-4 128 000", [], ["128 000"]),
            ("ISO-8601 000", ["0"], []),
            ("GPT-4.5 000 tokens", ["0"], []),
        ],
    )
    def test_no_name_stands_before_a_group_that_starts_with_zero(
        self, answer: str, grounding: list[str], reported: list[str]
    ):
        """
        GIVEN a capital word, a hyphen, a digit and a group of thousands
        WHEN the numbers are checked
        THEN a group that starts with zero keeps the word from being a name, so the digit is
             read with it, while GPT-4 before 128 000 stays a name
        """
        assert find_ungrounded_numbers(answer, grounding) == reported

    def test_no_pattern_is_built_for_a_word_that_does_not_come_again(self):
        """
        GIVEN words before a hyphen and a number, each written once, after a number
        WHEN the numbers are checked
        THEN no pattern is built for any of them, as the word is looked for first
        """
        clear_text_caches()

        find_ungrounded_numbers("5 Alpha-5 5 Beta-5", [])

        assert checks._amount_in.cache_info().misses == 0

    def test_a_range_of_numbers_is_still_a_range(self):
        """
        GIVEN 20-40
        WHEN the grounding has 20 and 40
        THEN nothing is flagged, and 40 is flagged when it is missing
        """
        assert find_ungrounded_numbers("Between 20-40", ["20 and 40"]) == []
        assert find_ungrounded_numbers("Between 20-40", ["20"]) == ["40"]

    def test_a_negative_after_a_space_is_still_negative(self):
        """
        GIVEN "x = -3" and "(-5)"
        WHEN the grounding only has 3 and 5
        THEN the signed numbers are flagged
        """
        assert find_ungrounded_numbers("x = -3", ["3"]) == ["-3"]
        assert find_ungrounded_numbers("(-5)", ["5"]) == ["-5"]


class TestCurrencyNamesBesideAMinus:
    """The name of a currency beside a minus: a rate, or an amount with its sign."""

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("The EUR-CZK 25.3 rate", ["25.3"]),
            ("USD-EUR 0.92", ["0.92"]),
            ("CZK\u2013EUR 25.3", ["25.3"]),
            ("+EUR-5", ["5"]),
        ],
        ids=ascii,
    )
    def test_two_names_or_a_plus_leave_no_sign(self, answer: str, reported: list[str]):
        """
        GIVEN two currency names with a hyphen or a dash between them, or a plus before a name
        WHEN the grounding has nothing
        THEN the number after them has no sign
        """
        assert find_ungrounded_numbers(answer, ["nothing"]) == reported

    def test_a_grounding_with_a_pair_of_names_states_an_unsigned_number(self):
        """
        GIVEN a grounding that names a rate by two currencies with a hyphen
        WHEN the answer writes the two names another way, with the same number
        THEN nothing is flagged
        """
        grounding = "Use the EUR-CZK 25.3 rate"

        assert find_ungrounded_numbers("EUR/CZK is 25.3", [grounding]) == []

    @pytest.mark.parametrize("letters", ["US", "CA", "AU", "NZ", "HK", "A", "C", "R", "S"])
    def test_a_dollar_with_its_letters_is_read_as_a_sign_is(self, letters: str):
        """
        GIVEN a dollar with the letters of its country, a hyphen and a number
        WHEN the grounding has nothing
        THEN the number is flagged with the hyphen as its sign
        """
        assert find_ungrounded_numbers(f"{letters}$-5", ["nothing"]) == ["-5"]

    def test_a_word_in_a_later_sentence_makes_no_amount_of_a_name(self):
        """
        GIVEN a number before a name with a hyphenated number, then the name's word after a dot
        WHEN the grounding has nothing
        THEN only the first number is flagged, as the number of the name ends at its last digit
        """
        answer = "We saw 3 COVID-19. COVID remains"

        assert find_ungrounded_numbers(answer, ["nothing"]) == ["3"]


class TestNegativePrecision:
    """A negative value keeps every digit."""

    def test_a_negative_value_beyond_28_digits_is_kept(self):
        """
        GIVEN a negative value with 35 significant digits in the data
        WHEN the answer quotes it to two decimals, and then quotes a nearby value
        THEN the first is grounded and the nearby one is flagged
        """
        grounding = ["value=-1234567890123456789012345678.1234567"]
        exact = "-1234567890123456789012345678.12"
        nearby = "-1234567890123456789012345678.13"

        assert find_ungrounded_numbers(f"It is {exact}", grounding) == []
        assert find_ungrounded_numbers(f"It is {nearby}", grounding) == [nearby]

    def test_a_negative_answer_beyond_28_digits_is_not_rounded_into_the_data(self):
        """
        GIVEN a data value that is the neighbouring whole number
        WHEN the answer quotes a negative value with decimals beyond 28 digits
        THEN it is flagged, not rounded onto the data
        """
        answer = "It is -1234567890123456789012345678.99"

        assert find_ungrounded_numbers(answer, ["-1234567890123456789012345679"]) == [
            "-1234567890123456789012345678.99"
        ]


class TestCitationLabels:
    """Every number in a citation bracket may carry its own label."""

    def test_a_label_before_every_number_is_one_citation(self):
        """
        GIVEN [Source 1, Source 2]
        WHEN only source 1 was given, and then both
        THEN the check fails, and then passes
        """
        assert check_citations("see [Source 1, Source 2]", {1}) is False
        assert check_citations("see [Source 1, Source 2]", {1, 2}) is True

    def test_the_digits_of_a_labelled_list_do_not_reach_the_number_scan(self):
        """
        GIVEN [Source 1, Source 2]
        WHEN the numbers are checked against a grounding with no digits
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("see [Source 1, Source 2]", ["nothing"]) == []

    def test_a_label_before_a_range_end(self):
        """
        GIVEN [Source 1 - Source 3]
        WHEN source 2 was not given
        THEN the check fails
        """
        assert check_citations("see [Source 1 - Source 3]", {1, 3}) is False

    def test_the_full_width_dagger_form_is_not_read(self):
        """
        GIVEN a full-width bracket holding a number, a dagger and a word
        WHEN the citations are checked with no sources
        THEN it is not seen as a citation (a known limit)
        """
        dagger = chr(0x2020)
        answer = f"see {chr(0x3010)}4{dagger}source{chr(0x3011)}"

        assert check_citations(answer, set()) is True


class TestGuards:
    """Two small edge cases, pinned."""

    def test_a_citation_in_parentheses_after_a_citation_is_stripped_on_its_own(self):
        """
        GIVEN a citation followed by a parenthesis that holds another citation
        WHEN citations are stripped
        THEN both citations go, once, and the parentheses and the words stay
        """
        assert strip_citations("a [1]([2]) b").split() == ["a", "(", ")", "b"]

    def test_a_reversed_range_names_only_its_two_ends(self):
        """
        GIVEN the reversed range [5-1]
        WHEN sources 1 and 5 were given, and then only 1
        THEN it passes, and then fails (the numbers between the ends are not named)
        """
        assert check_citations("see [5-1]", {1, 5}) is True
        assert check_citations("see [5-1]", {1}) is False


class TestRoundThousandsAreNotInvented:
    """A group that starts with a zero is a thousands group, never a list member."""

    @pytest.mark.parametrize(
        "answer",
        [
            "The panel had 5 000 experts",
            "About 2 000 people",
            "It reached 20 000",
            "A total of 5 000,5 units",
        ],
    )
    def test_a_round_thousand_is_flagged_when_the_data_holds_no_such_number(self, answer: str):
        """
        GIVEN a grounding of small numbers and a decimal below one
        WHEN the answer states a round thousand such as 5 000
        THEN it is flagged, and the zero group is not read as a member that any value
            below one grounds
        """
        grounding = ["20 40 2 3", "Number of experts: 5", "Maximum error: 0.83"]

        assert find_ungrounded_numbers(answer, grounding) != []

    def test_the_flagged_token_is_reported_as_written(self):
        """
        GIVEN 5 000 in the answer and small numbers in the grounding
        WHEN the numbers are checked
        THEN the token comes back as written
        """
        grounding = ["20 40 2 3", "Number of experts: 5", "Maximum error: 0.83"]

        assert find_ungrounded_numbers("The panel had 5 000 experts", grounding) == ["5 000"]

    def test_a_list_of_groups_without_zeros_is_still_a_list(self):
        """
        GIVEN (100 200 300)
        WHEN the grounding states them separately
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("Values (100 200 300)", ["100, 200, 300"]) == []

    def test_a_zero_group_is_still_grounded_by_the_whole_number(self):
        """
        GIVEN 5 000
        WHEN the grounding states 5000
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("It is 5 000", ["5000"]) == []

    def test_a_zero_group_that_is_not_the_first_is_still_a_thousands_group(self):
        """
        GIVEN 2 500 000 and 10 050, whose zero-led group is not the first after the head
        WHEN the grounding holds their parts separately, and then the whole numbers
        THEN they are flagged, and then grounded
        """
        parts = ["2, 500, 0, 10, 50"]

        assert find_ungrounded_numbers("It is 2 500 000", parts) == ["2 500 000"]
        assert find_ungrounded_numbers("It is 10 050", parts) == ["10 050"]
        assert find_ungrounded_numbers("It is 2 500 000", ["2500000"]) == []
        assert find_ungrounded_numbers("It is 10 050", ["10050"]) == []

    def test_a_space_grouped_decimal_is_not_read_as_a_list(self):
        """
        GIVEN 1 000,5
        WHEN the grounding holds 1 and 0.5 separately, and then 1000.5
        THEN it is flagged, and then grounded
        """
        assert find_ungrounded_numbers("It is 1 000,5", ["1 and 0.5"]) == ["1 000,5"]
        assert find_ungrounded_numbers("It is 1 000,5", ["1000.5"]) == []

    def test_digits_around_a_dropped_citation_do_not_run_together(self):
        """
        GIVEN 5[1]000
        WHEN the grounding holds 5 and 0
        THEN nothing is flagged, because it is two numbers, not 5000
        """
        assert find_ungrounded_numbers("It is 5[1]000", ["5 and 0"]) == []
        assert find_ungrounded_numbers("It is 5[1]000", ["5 and 7"]) == ["000"]


class TestDotGroupedThousands:
    """Czech and German answers group thousands with dots and use a decimal comma."""

    def test_a_dotted_thousands_number_with_a_decimal_comma_is_one_number(self):
        """
        GIVEN 1.000,50
        WHEN the grounding holds 1000.50
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("It is 1.000,50", ["value 1000.50"]) == []

    def test_a_dotted_thousands_number_is_reported_when_only_its_parts_are_known(self):
        """
        GIVEN 1.000,50
        WHEN the grounding holds only 1 and 50
        THEN it is flagged as written
        """
        assert find_ungrounded_numbers("It is 1.000,50", ["1 and 50"]) == ["1.000,50"]

    def test_one_dot_group_reads_as_a_decimal_or_as_thousands(self):
        """
        GIVEN 1.234
        WHEN the grounding holds 1234, and then 1.234
        THEN it is grounded both times
        """
        assert find_ungrounded_numbers("It is 1.234", ["1234"]) == []
        assert find_ungrounded_numbers("It is 1.234", ["1.234"]) == []

    def test_one_dot_group_is_reported_when_neither_reading_holds(self):
        """
        GIVEN 7.250
        WHEN the grounding holds 7 and 250 separately
        THEN it is flagged
        """
        assert find_ungrounded_numbers("It is 7.250", ["7 and 250"]) == ["7.250"]

    def test_two_dot_groups_read_only_as_thousands(self):
        """
        GIVEN 12.345.678
        WHEN the grounding holds 12345678, and then only 12.345 and 678
        THEN it is grounded, and then flagged
        """
        assert find_ungrounded_numbers("It is 12.345.678", ["12345678"]) == []
        assert find_ungrounded_numbers("It is 12.345.678", ["12.345 and 678"]) == ["12.345.678"]

    def test_a_decimal_below_one_is_not_read_as_a_thousands_group(self):
        """
        GIVEN 0.250 and 0,250, which no thousands group can start with a zero
        WHEN the grounding holds 250, and then 0.25
        THEN they are flagged, and then grounded
        """
        assert find_ungrounded_numbers("It is 0.250", ["250"]) == ["0.250"]
        assert find_ungrounded_numbers("It is 0,250", ["250"]) == ["0,250"]
        assert find_ungrounded_numbers("It is 0.250", ["0.25"]) == []
        assert find_ungrounded_numbers("It is 0,250", ["0.25"]) == []

    def test_a_decimal_with_four_digits_after_the_dot_is_not_a_thousands_group(self):
        """
        GIVEN 1.2345
        WHEN the grounding holds 1.2345, and then 12345
        THEN it is grounded, and then flagged
        """
        assert find_ungrounded_numbers("It is 1.2345", ["1.2345"]) == []
        assert find_ungrounded_numbers("It is 1.2345", ["12345"]) == ["1.2345"]


class TestCommaGroupsWithZeros:
    """A comma group of three digits that starts with zero is a thousands group."""

    def test_a_zero_led_comma_group_is_never_a_list_member(self):
        """
        GIVEN 5,000,000
        WHEN the grounding holds 5 and 0.83
        THEN it is flagged, because 000 is not the 0 that 0.83 truncates to
        """
        assert find_ungrounded_numbers("It is 5,000,000", ["5", "0.83"]) == ["5,000,000"]

    def test_a_zero_led_comma_group_is_grounded_by_the_whole_number(self):
        """
        GIVEN 5,000,000
        WHEN the grounding holds 5000000
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("It is 5,000,000", ["5000000"]) == []

    def test_short_zero_members_of_a_list_are_still_members(self):
        """
        GIVEN 6,0,8
        WHEN the grounding holds 6, 0 and 8, and then only 6 and 8
        THEN it is grounded, and then flagged
        """
        assert find_ungrounded_numbers("It is 6,0,8", ["6 0 8"]) == []
        assert find_ungrounded_numbers("It is 6,0,8", ["6 8"]) == ["6,0,8"]

    def test_a_comma_before_three_digits_may_be_a_decimal_comma(self):
        """
        GIVEN 5,000
        WHEN the grounding holds 5, and then only 6
        THEN it is grounded, and then flagged
        """
        assert find_ungrounded_numbers("It is 5,000", ["5"]) == []
        assert find_ungrounded_numbers("It is 5,000", ["6"]) == ["5,000"]


class TestNarrowCompoundNames:
    """Only names that start with a capital lose their hyphenated number."""

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("The error-15.3 was high", ["15.3"]),
            ("The peak-3 was high", ["3"]),
            ("The n-1 rule", ["1"]),
        ],
    )
    def test_a_lowercase_hyphenated_number_is_still_checked(self, answer: str, reported: list[str]):
        """
        GIVEN a lowercase word, a hyphen and a number
        WHEN the grounding lacks the number
        THEN the number is reported
        """
        assert find_ungrounded_numbers(answer, ["nothing"]) == reported

    def test_a_dropped_name_does_not_turn_a_following_hyphen_into_a_sign(self):
        """
        GIVEN GPT-4-5
        WHEN the grounding has nothing
        THEN -5 is not reported, and 5 is checked as a plain number
        """
        assert find_ungrounded_numbers("Use GPT-4-5 here", ["nothing"]) == ["5"]

    @pytest.mark.parametrize("answer", ["doc1-5", "[1]-5", "2026-09-29-5"])
    def test_a_dropped_token_of_another_kind_does_not_make_a_sign_either(self, answer: str):
        """
        GIVEN a mixed token, a citation and a date, each directly followed by -5
        WHEN the grounding has 5
        THEN nothing is flagged, because no minus became a sign
        """
        assert find_ungrounded_numbers(answer, ["5"]) == []

    def test_a_range_after_a_lowercase_word_is_a_range(self):
        """
        GIVEN x-20-40
        WHEN the grounding has 20 and 40
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("Set x-20-40 now", ["20 40"]) == []

    def test_a_week_range_does_not_report_a_negative(self):
        """
        GIVEN week-3-5
        WHEN the grounding has nothing
        THEN no negative number is reported
        """
        assert find_ungrounded_numbers("In week-3-5", ["nothing"]) == ["3", "5"]

    @pytest.mark.parametrize(
        "name",
        [
            "\u010cSN-73",
            "\u00daP-4",
            "\u0413\u041e\u0421\u0422-12",
            "\u0413\u041e\u0421\u0422-12.5",
        ],
    )
    def test_a_name_that_starts_with_an_accented_or_cyrillic_capital_is_dropped(self, name: str):
        """
        GIVEN a name that starts with a capital outside ASCII, a hyphen and a number
        WHEN the grounding has nothing
        THEN the number belongs to the name and is not reported
        """
        assert find_ungrounded_numbers(f"Standard {name} applies", ["nothing"]) == []

    def test_a_word_with_an_underscore_before_a_hyphen_is_not_a_name(self):
        """
        GIVEN Foo_bar-5, a capitalised word that is not made of letters only
        WHEN the grounding has nothing
        THEN the number is reported
        """
        assert find_ungrounded_numbers("Use Foo_bar-5 here", ["nothing"]) == ["5"]

    def test_a_hyphen_digit_run_after_a_mixed_word_is_still_checked(self):
        """
        GIVEN a word that mixes letters and digits, followed by a hyphen and digits
        WHEN the grounding has nothing
        THEN the word goes and the hyphen-joined digits are reported
        """
        assert find_ungrounded_numbers("Use doc1-5 here", ["nothing"]) == ["5"]
        assert find_ungrounded_numbers("Use Qwen3-5.5 here", ["nothing"]) == ["5.5"]

    def test_a_lowercase_cyrillic_word_before_a_hyphen_is_not_a_name(self):
        """
        GIVEN a lowercase Cyrillic word, a hyphen and a number
        WHEN the grounding has nothing
        THEN the number is reported
        """
        answer = "\u0433\u043e\u0441\u0442-12"

        assert find_ungrounded_numbers(answer, ["nothing"]) == ["12"]


class TestAdversarialInputs:
    """Long inputs of one repeated shape are read in linear time."""

    @pytest.mark.parametrize(
        "unit",
        [
            "a",
            "1",
            "1.",
            "1,",
            "[",
            "]",
            "(",
            "1 ",
            "-",
            "\n1.",
            "a1",
            "1.000",
            "[1](",
            "  ",
            "_",
            "1_",
            "_1_ ",
            "[_1_](",
            "1_a_",
            "1_ 1",
            "1. 1. 7001\n",
            "1. 1. 700 ",
            "7001-01-0 ",
        ],
    )
    def test_a_text_of_one_shape_takes_time_in_proportion_to_its_length(self, unit: str):
        """
        GIVEN one repeated unit, made once at 6 250 characters and once at 100 000
        WHEN the numbers are checked and the citations are read,
             and the shortest time of each size counts
        THEN the time grows in proportion to the length
        """

        def read(text: str) -> None:
            clear_text_caches()
            find_ungrounded_numbers(text, [text])
            check_citations(text, set())
            strip_citations(text)

        assert_linear_time(lambda n: unit * (n // len(unit)), 100_000, read)


class TestDecimalsInCompactLists:
    """A decimal below one is a list member, not a zero-led thousands group."""

    @pytest.mark.parametrize(
        ("answer", "grounding"),
        [
            ("The interval is [0.2,0.8]", "0.2 0.8"),
            ("The pair is (0.5,0.7)", "0.5 0.7"),
            ("The pair is 6,0.5", "6 0.5"),
            ("The triple is (0.1,0.25,0.9)", "0.1 0.25 0.9"),
        ],
    )
    def test_a_compact_list_with_decimals_below_one_is_grounded_by_its_members(
        self, answer: str, grounding: str
    ):
        """
        GIVEN a comma-joined list whose members include a decimal like 0.5
        WHEN the grounding holds the members separately
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers(answer, [grounding]) == []

    def test_a_source_holding_a_compact_list_grounds_its_members(self):
        """
        GIVEN a grounding text that holds [0.2,0.8]
        WHEN the answer quotes 0.2
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("The lower value is 0.2", ["range [0.2,0.8]"]) == []

    def test_a_compact_list_with_decimals_is_flagged_when_the_data_lacks_a_member(self):
        """
        GIVEN [0.2,0.8]
        WHEN the grounding holds only 0.2, and then nothing
        THEN it is flagged as written
        """
        assert find_ungrounded_numbers("It is [0.2,0.8]", ["0.2"]) == ["0.2,0.8"]
        assert find_ungrounded_numbers("It is [0.2,0.8]", ["nothing"]) == ["0.2,0.8"]

    def test_a_group_of_four_digits_that_starts_with_zero_is_a_list_member(self):
        """
        GIVEN 6,0123, whose second part has four digits and is no thousands group
        WHEN the grounding holds 6 and 123
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("It is 6,0123", ["6 123"]) == []

    def test_a_zero_led_group_of_three_digits_is_still_thousands(self):
        """
        GIVEN 5,000,000
        WHEN the grounding holds 5 and 0.83
        THEN it is flagged
        """
        assert find_ungrounded_numbers("It is 5,000,000", ["5", "0.83"]) == ["5,000,000"]


class TestOneListMarkerPerLine:
    """A line start loses at most one list marker; a bracketed number after it stays."""

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("1. (42) is the answer", ["42"]),
            ("1) (42) x", ["42"]),
            ("- 1. (42) x", ["42"]),
            ("1. - (2) x", ["2"]),
            ("(1) (42) x", ["1", "42"]),
            ("**1.** (42) x", ["42"]),
        ],
    )
    def test_a_bracketed_number_after_a_marker_is_scanned(self, answer: str, reported: list[str]):
        """
        GIVEN a line that opens with a list marker or a bold title number and then a bracketed
              number, or with a bracketed number that is no marker
        WHEN the grounding lacks the bracketed number
        THEN a list marker or title number is dropped and the bracketed number is reported; a
             bracketed number that is no marker is reported with it
        """
        assert find_ungrounded_numbers(answer, ["nothing"]) == reported

    def test_a_marker_line_on_its_own_is_still_dropped(self):
        """
        GIVEN lines that hold only a marker and a word
        WHEN the grounding has no digits
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("1. First\n2. Second\n3) Third", ["nothing"]) == []

    def test_a_bracketed_number_is_no_marker_and_a_later_item_joins_the_paragraph(self):
        """
        GIVEN a list item followed by a line that opens with a bracketed number and a line that
              opens with ``3)``, which a paragraph does not let a list start
        WHEN the grounding has no digits
        THEN both numbers are flagged: the panel shows both lines as text of the item
        """
        assert find_ungrounded_numbers("1. First\n(2) Second\n3) Third", ["nothing"]) == ["2", "3"]

    def test_an_unbalanced_parenthesis_is_not_a_marker(self):
        """
        GIVEN a line that opens with "(13." rather than "(13)"
        WHEN the grounding lacks 13
        THEN 13 is reported
        """
        assert find_ungrounded_numbers("(13. The panel agreed)", ["nothing"]) == ["13"]


class TestDottedThousandsAreNotGreedy:
    """The dotted form with a decimal comma does not swallow a list of dotted members."""

    def test_a_list_of_two_dotted_members_is_a_list(self):
        """
        GIVEN (1.500,2.500)
        WHEN the grounding holds 1.5 and 2.5
        THEN nothing is flagged, and 2.5 missing makes it flagged
        """
        assert find_ungrounded_numbers("It is (1.500,2.500)", ["1.5 2.5"]) == []
        assert find_ungrounded_numbers("It is (1.500,2.500)", ["1.5"]) == ["1.500,2.500"]

    def test_a_decimal_comma_part_followed_by_a_dot_digit_is_not_a_dotted_number(self):
        """
        GIVEN 1.000,55.5
        WHEN the grounding holds 1 and 55.5
        THEN nothing is flagged, because it is a list
        """
        assert find_ungrounded_numbers("It is 1.000,55.5", ["1 55.5"]) == []

    def test_a_dotted_pair_inside_a_longer_comma_list_is_a_list(self):
        """
        GIVEN (12.642,13,12345.88), a compact list whose first two members look like 12.642,13
        WHEN the grounding holds the members, and then lacks 12345.88
        THEN nothing is flagged, and then it is flagged
        """
        answer = "It is (12.642,13,12345.88)"

        assert find_ungrounded_numbers(answer, ["12.642 13 12345.88"]) == []
        assert find_ungrounded_numbers(answer, ["12.642 13"]) == ["12.642,13,12345.88"]

    def test_a_dotted_number_that_starts_with_zero_is_a_list(self):
        """
        GIVEN 0.250,5
        WHEN the grounding holds 0.250 and 5, and then 250 and 5
        THEN it is grounded, and then flagged
        """
        assert find_ungrounded_numbers("It is 0.250,5", ["0.250 5"]) == []
        assert find_ungrounded_numbers("It is 0.250,5", ["250 5"]) == ["0.250,5"]

    def test_a_dotted_number_with_a_decimal_comma_is_still_one_number(self):
        """
        GIVEN 1.000,50
        WHEN the grounding holds 1000.50, and then only 1 and 50
        THEN it is grounded, and then flagged
        """
        assert find_ungrounded_numbers("It is 1.000,50", ["1000.50"]) == []
        assert find_ungrounded_numbers("It is 1.000,50", ["1 and 50"]) == ["1.000,50"]


class TestNumbersSeparatedBySpaces:
    """Numbers in a table, written with spaces between them, are not one grouped number."""

    def test_a_decimal_after_a_three_digit_number_is_read_as_one_number_or_a_pair(self):
        """
        GIVEN a grounding table "56 123.025"
        WHEN the answer says 123.025 or 123,025
        THEN nothing is flagged
        """
        grounding = ["values 56 123.025 0.235"]

        assert find_ungrounded_numbers("It is 123.025", grounding) == []
        assert find_ungrounded_numbers("It is 123,025", grounding) == []

    def test_the_same_pair_read_as_space_thousands_is_still_a_number(self):
        """
        GIVEN 56 123.025 in the answer
        WHEN the grounding holds 56123.025, and then only 56
        THEN it is grounded, and then flagged as written
        """
        assert find_ungrounded_numbers("It is 56 123.025", ["56123.025"]) == []
        assert find_ungrounded_numbers("It is 56 123.025", ["56"]) == ["56 123.025"]


class TestTokensWithoutAReading:
    """A token that fits no reading is reported as written, whatever the grounding says."""

    @pytest.mark.parametrize("token", ["1,000,5", "5.5,000", "0.000.000"])
    def test_a_token_that_fits_no_reading_is_reported_as_written(self, token: str):
        """
        GIVEN a token that is neither a decimal, a thousands number nor a list
        WHEN the grounding holds the same text
        THEN it is still reported as written
        """
        assert find_ungrounded_numbers(f"It is {token}", [f"value {token}"]) == [token]


class TestFullWidthBracketsInLinkTargets:
    """A citation swallowed by the link target that follows an earlier one is not cut twice."""

    def test_a_full_width_citation_inside_a_link_target_goes_with_the_target(self):
        """
        GIVEN a citation followed by a target that holds a full-width citation and a number
        WHEN citations are stripped
        THEN both citations and the target go, and the words around them stay
        """
        text = f"a [1]({chr(0x3010)}2{chr(0x3011)}4.5) b"

        assert strip_citations(text).split() == ["a", "b"]


class TestUnitsThatHoldDigits:
    """A number glued to a unit is not checked, even when the unit holds a digit."""

    @pytest.mark.parametrize("glued", ["12.5m2", "3.5cm3", "1.5e3", "14.19px", "8mm", "2.5kg"])
    def test_a_number_glued_to_a_unit_is_not_reported(self, glued: str):
        """
        GIVEN a number written directly against its unit
        WHEN the grounding has nothing
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers(f"It weighs {glued} in total", ["nothing"]) == []

    @pytest.mark.parametrize(
        "glued",
        [
            *("5,737bc", "5 000km", "12 250m2", "1\u00a0000kg", "Qwen3,5", "v1,2,3", "3,5x2"),
            *("x10 000", "A1 050", "CZK5a", "5CZKx", "XCZK5", "30sek", "5msek"),
        ],
    )
    def test_a_grouped_or_comma_number_glued_to_letters_is_not_cut_in_pieces(self, glued: str):
        """
        GIVEN a grouped or comma-joined number written directly against letters
        WHEN the grounding has nothing
        THEN nothing is flagged, because the whole token is glued
        """
        assert find_ungrounded_numbers(f"It is {glued} here", ["nothing"]) == []

    @pytest.mark.parametrize(
        ("amount", "written"),
        [
            ("CZK5 000", "5 000"),
            ("CZK1 250 000", "1 250 000"),
            ("K\u010d12 500", "12 500"),
            ("k\u010d12 500", "12 500"),
            ("K\u010c12 500", "12 500"),
            ("Kc12 500", "12 500"),
            ("kc12 500", "12 500"),
            ("z\u014212 500", "12 500"),
            ("zl12 500", "12 500"),
            ("CZK12 500", "12 500"),
            ("czk12 500", "12 500"),
            ("Eur12 500", "12 500"),
            ("KC12 500", "12 500"),
            ("kEur12 500", "12 500"),
            ("mUSD12 500", "12 500"),
            ("tCZK12 500", "12 500"),
            ("eur5.50", "5.50"),
            ("7 000Czk", "7 000"),
            ("eur12 500", "12 500"),
            ("usd12 500", "12 500"),
            ("gbp12 500", "12 500"),
            ("pln12 500", "12 500"),
            ("huf12 500", "12 500"),
            ("chf12 500", "12 500"),
            ("EUR12 500", "12 500"),
            ("USD12 500", "12 500"),
            ("GBP12 500", "12 500"),
            ("PLN12 500", "12 500"),
            ("HUF12 500", "12 500"),
            ("CHF12 500", "12 500"),
            ("SEK12 500", "12 500"),
            ("NOK12 500", "12 500"),
            ("DKK12 500", "12 500"),
            ("UAH12 500", "12 500"),
            ("RUB12 500", "12 500"),
            ("JPY12 500", "12 500"),
            ("CNY12 500", "12 500"),
            ("kEUR12 500", "12 500"),
            ("5000CZK", "5000"),
            ("7 000K\u010d", "7 000"),
            ("EUR5.50", "5.50"),
        ],
        ids=ascii,
    )
    def test_an_amount_glued_to_its_currency_is_read_whole(self, amount: str, written: str):
        """
        GIVEN an amount written directly against the name of a currency
        WHEN the grounding has nothing
        THEN the whole amount is flagged as written
        """
        assert find_ungrounded_numbers(f"It is {amount} here", ["nothing"]) == [written]

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("Budget: _kEUR5 250_", ["5 250"]),
            ("It is _CZK5 000_", ["5 000"]),
            ("It is _5 000CZK_", ["5 000"]),
            ("x -_CZK 5_", ["-5"]),
            ("x -__K\u010d__ 5", ["-5"]),
            ("It is 5EUR-7EUR", ["5", "7"]),
        ],
        ids=ascii,
    )
    def test_a_currency_name_may_stand_beside_an_underscore_or_a_digit(
        self, answer: str, reported: list[str]
    ):
        """
        GIVEN the name of a currency beside an underscore mark or a digit
        WHEN the grounding has nothing
        THEN its amount is flagged as written
        """
        assert find_ungrounded_numbers(answer, ["nothing"]) == reported

    @pytest.mark.parametrize("amount", ["EUR_5", "usd_2024.12.31", "kc_v1.5.2"])
    def test_the_digits_of_an_identifier_that_starts_like_a_currency_stay_unread(self, amount: str):
        """
        GIVEN an identifier that joins the name of a currency and digits with an underscore
        WHEN the grounding has nothing
        THEN nothing is flagged, and no part of the number is read
        """
        assert find_ungrounded_numbers(f"It is {amount} here", ["nothing"]) == []

    def test_the_digits_after_a_spaced_glued_unit_are_still_checked(self):
        """
        GIVEN a number glued to its unit, then a space and a number
        WHEN the grounding has neither
        THEN only the number after the space is flagged
        """
        assert find_ungrounded_numbers("It is 5km 7", ["nothing"]) == ["7"]

    def test_a_name_that_starts_right_after_a_decimal_is_not_cut_out_of_it(self):
        """
        GIVEN 84.3W-1, a decimal glued to a capital and a hyphen digit
        WHEN the grounding holds 1
        THEN nothing is flagged, because 84.3 is glued to the W
        """
        assert find_ungrounded_numbers("It is 84.3W-1 here", ["1"]) == []

    def test_a_digit_tail_after_a_mixed_word_with_a_dot_tail_and_a_comma_is_dropped(self):
        """
        GIVEN 59Q1.00,6, a mixed word followed by a dot tail and a comma continuation
        WHEN the grounding has nothing
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("It is 59Q1.00,6 here", ["nothing"]) == []

    def test_a_number_with_a_space_before_its_unit_is_checked(self):
        """
        GIVEN 12.5 m2, with a space
        WHEN the grounding lacks 12.5
        THEN 12.5 is reported
        """
        assert find_ungrounded_numbers("It covers 12.5 m2", ["nothing"]) == ["12.5"]

    @pytest.mark.parametrize(
        "text",
        ["results.COVID-19.csv", "data.COVID-19 cases", "docs.GPT-4", "done.ISO-8601"],
    )
    def test_a_name_after_a_dot_is_a_name(self, text: str):
        """
        GIVEN a capitalised name with a hyphenated number, written right after a dot
        WHEN the grounding has nothing
        THEN nothing is flagged, as for the same name after a space
        """
        assert find_ungrounded_numbers(f"See {text} now", ["nothing"]) == []

    def test_a_word_after_a_dot_keeps_its_glued_digits_out_of_the_check(self):
        """
        GIVEN x.y6_1,3, an identifier after a dot whose digits a comma continues
        WHEN the grounding has nothing
        THEN nothing is flagged, because the digits are glued to the identifier
        """
        assert find_ungrounded_numbers("see x.y6_1,3 here", ["nothing"]) == []

    def test_a_mixed_word_after_a_hyphen_digit_run_is_dropped_whole(self):
        """
        GIVEN 2-1x7, where the hyphen-joined 1 is the start of the mixed word 1x7
        WHEN the grounding has 2
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("It is 2-1x7", ["2"]) == []

    def test_a_mixed_word_with_a_dot_tail_after_a_hyphen_digit_run_is_dropped_whole(self):
        """
        GIVEN 870-14cm.104, where 14cm.104 is a word with a dot tail
        WHEN the grounding has 870
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("It is 870-14cm.104", ["870"]) == []

    def test_a_number_glued_to_a_unit_after_a_hyphen_run_is_left_to_the_neighbour_rule(self):
        """
        GIVEN 12-5.5mm
        WHEN the grounding holds 12
        THEN 5.5 is not reported, because it is glued to its unit
        """
        assert find_ungrounded_numbers("It is 12-5.5mm", ["12"]) == []


class TestCharactersBesideANumber:
    """Raised and lowered characters, fractions and circled digits are no letters beside a number."""

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("It is 100\u00b2 in all", ["100"]),
            ("It costs 7000\u00b9 CZK", ["7000"]),
            ("It is \u00b27000 in all", ["7000"]),
            ("It is 10\u207b\u2075 in all", ["10"]),
            ("It is 2\u207f in all", ["2"]),
            ("It is 7000\u1d43 in all", ["7000"]),
            ("It is 7000\u2090 in all", ["7000"]),
            ("It is 7000\u2460 in all", ["7000"]),
            ("It is \u00bd7000 in all", ["7000"]),
            ("Points (3\u00b2,4\u00b2) here", ["3", "4"]),
            ("It is \u00b9250 000 in all", ["250 000"]),
            ("It costs 5000CZK\u00b9", ["5000"]),
            ("It is 100\u2082 in all", ["100"]),
            ("It is 100\U0001f10b in all", ["100"]),
            ("U is 0.15 W/m\u00b2K-0.30 W/m\u00b2K", ["0.15", "0.30"]),
            ("U is 0.15 W\u00b7m\u207b\u00b2K-0.30 W\u00b7m\u207b\u00b2K", ["0.15", "0.30"]),
            ("The H\u2082O-2030 plan", ["2030"]),
            ("Note\u00b9Total-7000 CZK", ["7000"]),
        ],
        ids=ascii,
    )
    def test_a_number_beside_one_is_read(self, answer: str, reported: list[str]):
        """
        GIVEN a number beside a superscript or subscript digit, a fraction, a digit in a circle or
              a raised or lowered letter, on either side
        WHEN the grounding has nothing
        THEN the number is flagged without the mark
        """
        assert find_ungrounded_numbers(answer, ["nothing"]) == reported

    @pytest.mark.parametrize(
        "text",
        [
            *("m\u00b2", "H\u2082O", "CO\u2082", "CN\u2085", "8mm\u00b2"),
            *("5\u1d57\u02b0", "1\u02e2\u1d57", "2\u207f\u1d48", "3\u02b3\u1d48", "5th", "1st"),
            *("COVID-19\u00b2", "\u00b92027-05-17", "2027-05-17T10:30\u00b2"),
        ],
        ids=ascii,
    )
    def test_a_mark_a_unit_an_ordinal_a_name_or_a_date_holds_no_number(self, text: str):
        """
        GIVEN a formula, a unit, an ordinal, or a name or a date beside a raised digit
        WHEN the grounding has nothing
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers(f"It is {text} here", ["nothing"]) == []

    def test_a_grounding_number_with_a_footnote_mark_supports_it(self):
        """
        GIVEN a grounding that writes 7000 with a footnote mark
        WHEN an answer states 7000
        THEN nothing is flagged
        """
        assert find_ungrounded_numbers("It is 7000 here", ["total 7000\u00b9"]) == []


class TestFractions:
    """A fraction right after a whole number belongs to it, and one alone is no number."""

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("It is 5\u00bd in all", ["5\u00bd"]),
            ("It is 1 000\u00bd in all", ["1 000\u00bd"]),
            ("It costs 5\u00bd CZK", ["5\u00bd"]),
            ("It is -5\u00bd in all", ["-5\u00bd"]),
            ("It is _5\u00bd_ in all", ["5\u00bd"]),
            ("From 5\u00bd \u20ac-7\u00bd \u20ac", ["5\u00bd", "7\u00bd"]),
            ("It is 5\u00bd MW-7", ["5\u00bd", "7"]),
        ],
        ids=ascii,
    )
    def test_the_whole_number_and_the_fraction_are_one(self, answer: str, reported: list[str]):
        """
        GIVEN a fraction right after a whole number, alone, signed, emphasised or in a range
        WHEN the grounding has nothing
        THEN the two are flagged as one number, as written
        """
        assert find_ungrounded_numbers(answer, ["nothing"]) == reported

    @pytest.mark.parametrize(
        ("answer", "grounding"),
        [
            ("5\u00bd", "5.5"),
            ("5.5", "5\u00bd"),
            ("1 000\u00bd", "1000.5"),
            ("-5\u00bd", "-5.5"),
            ("3\u2153", "3.3333"),
            ("3\u2153", "3.33"),
            ("1\u2154", "1.6667"),
            ("5\u2159", "5.17"),
            ("5\u2150", "5.14"),
            ("5\u2151", "5.11"),
            ("5\u215b", "5.125"),
            ("1" + "0" * 39 + "\u00bd", "1" + "0" * 39 + ".5"),
        ],
        ids=ascii,
    )
    def test_its_decimal_supports_it(self, answer: str, grounding: str):
        """
        GIVEN a number with a fraction on one side and its decimal form on the other
        WHEN the numbers are checked
        THEN nothing is flagged; a third or a sixth is read with two decimals
        """
        assert find_ungrounded_numbers(answer, [grounding]) == []

    def test_the_whole_number_alone_does_not_support_it(self):
        """
        GIVEN an answer that states five and a half, and a grounding that holds 5
        WHEN the numbers are checked
        THEN the number with its fraction is flagged
        """
        assert find_ungrounded_numbers("5\u00bd", ["5"]) == ["5\u00bd"]

    def test_a_long_one_in_a_grounding_does_not_break_the_check(self):
        """
        GIVEN a grounding with a whole number of 40 digits and a fraction
        WHEN an answer is checked against it
        THEN its own number is supported
        """
        long_number = "1" + "0" * 39 + "\u00bd"

        assert find_ungrounded_numbers("It is 5", [f"5 and {long_number}"]) == []

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("\u00bd", []),
            ("5 \u00bd", ["5"]),
            ("x \u00bc 0.26", ["0.26"]),
            ("j\u00bc1", ["1"]),
            ("2\u00bc1", ["2", "1"]),
        ],
        ids=ascii,
    )
    def test_a_fraction_that_joins_no_whole_number_is_no_number(
        self, answer: str, reported: list[str]
    ):
        """
        GIVEN a fraction that stands alone, or between two digits, as a damaged equals sign does
        WHEN the grounding has nothing
        THEN no number is read from the fraction
        """
        assert find_ungrounded_numbers(answer, ["nothing"]) == reported

    def test_a_damaged_equals_sign_in_a_grounding_supports_no_quarter(self):
        """
        GIVEN a grounding whose text writes the quarter sign where an equals sign was
        WHEN an answer states 0.25
        THEN it is flagged
        """
        assert find_ungrounded_numbers("It is 0.25", ["MaxAgM \u00bc 0.26"]) == ["0.25"]


class TestCitationLabelSet:
    """Only source words label a citation; any other word makes the bracket ordinary."""

    def test_a_bracket_with_quantity_words_is_not_a_citation(self):
        """
        GIVEN [lower 6, upper 11]
        WHEN the citations are checked with no sources
        THEN it passes, because the bracket is not a citation
        """
        assert check_citations("The range [lower 6, upper 11].", set()) is True

    def test_the_numbers_of_such_a_bracket_are_checked(self):
        """
        GIVEN [lower 6, upper 11]
        WHEN the grounding has 6 and 11, and then has neither
        THEN nothing is flagged, and then both are
        """
        answer = "The range [lower 6, upper 11]."

        assert find_ungrounded_numbers(answer, ["6 11"]) == []
        assert find_ungrounded_numbers(answer, ["nothing"]) == ["6", "11"]

    def test_a_range_of_quartile_names_is_not_a_citation(self):
        """
        GIVEN [Q1-Q3]
        WHEN the citations are checked with no sources
        THEN it passes
        """
        assert check_citations("Between [Q1-Q3].", set()) is True

    @pytest.mark.parametrize(
        ("form", "named"),
        [
            ("[Source 1, Source 2]", {1, 2}),
            ("[SOURCE 3]", {3}),
            ("[sources 1-2]", {1, 2}),
            ("[src 4]", {4}),
            ("[doc1]", {1}),
            ("[Docs 2]", {2}),
            ("[Document 5]", {5}),
            ("[Ref. 3]", {3}),
            ("[refs 2, 3]", {2, 3}),
            ("[Reference: 4]", {4}),
            ("[Excerpt 2]", {2}),
            ("[Passage #6]", {6}),
            ("[Zdroj 1]", {1}),
            ("[zdroje 1, 2]", {1, 2}),
            ("[Dokument 3]", {3}),
            ("[\u00daryvek 2]", {2}),
            ("[Pas\u00e1\u017e 4]", {4}),
            ("[\u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a 3]", {3}),
            ("[\u0418\u0441\u0442\u043e\u0447\u043d\u0438\u043a 3]", {3}),
        ],
    )
    def test_a_source_word_labels_a_citation(self, form: str, named: set[int]):
        """
        GIVEN a bracket labelled with a source word, in any case, in English, Czech or Russian
        WHEN the citations are checked against exactly the numbers it names, and against none
        THEN it passes, and then fails, and its digits are not scanned as numbers
        """
        answer = f"See {form} here."

        assert check_citations(answer, named) is True
        assert check_citations(answer, set()) is False
        assert find_ungrounded_numbers(answer, ["nothing"]) == []

    @pytest.mark.parametrize(
        ("form", "named"),
        [
            ("[Documents 1, 9]", {1, 9}),
            ("[References 1-3]", {1, 2, 3}),
            ("[Excerpts 2]", {2}),
            ("[Passages 4, 5]", {4, 5}),
            ("[Pas\u00e1\u017ee 3]", {3}),
            ("[Pas\u00e1\u017e\u00ed 3]", {3}),
            ("[Zdroje 1]", {1}),
            ("[Zdroj\u016f 2]", {2}),
            ("[Dokumenty 3]", {3}),
            ("[\u00daryvky 2]", {2}),
            ("[\u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u0438 2]", {2}),
            ("[\u0438\u0441\u0442\u043e\u0447\u043d\u0438\u043a\u043e\u0432 1]", {1}),
        ],
    )
    def test_a_plural_or_inflected_source_word_labels_a_citation(self, form: str, named: set[int]):
        """
        GIVEN a bracket labelled with a plural or inflected source word
        WHEN the citations are checked against exactly the numbers it names, and against none
        THEN it passes, and then fails
        """
        answer = f"See {form} here."

        assert check_citations(answer, named) is True
        assert check_citations(answer, set()) is False

    def test_a_plural_label_counts_every_number(self):
        """
        GIVEN [Documents 1, 9]
        WHEN only source 1 was given
        THEN the check fails
        """
        assert check_citations("see [Documents 1, 9]", {1}) is False

    @pytest.mark.parametrize(
        "form",
        [
            "[reflection 3]",
            "[docker 3]",
            "[documentation 3]",
            "[document-like 3]",
            "[sourcery 3]",
            "[lower 6, upper 11]",
        ],
    )
    def test_a_longer_unrelated_word_does_not_label_a_citation(self, form: str):
        """
        GIVEN a bracket whose word only begins like a source word
        WHEN the citations are checked with no sources
        THEN it passes, because the bracket is ordinary text, and its numbers are scanned
        """
        answer = f"See {form} here."

        assert check_citations(answer, set()) is True
        assert find_ungrounded_numbers(answer, ["nothing"]) != []


class TestUnicodeDigits:
    """The digit class of the patterns reads every Unicode decimal digit."""

    def test_a_full_width_digit_that_is_not_in_the_grounding_is_reported(self):
        """
        GIVEN a number written with full-width digits
        WHEN the grounding has nothing
        THEN it is reported as written
        """
        five = chr(0xFF15)

        assert find_ungrounded_numbers(f"It is {five}{five}", ["nothing"]) == [f"{five}{five}"]

    def test_a_full_width_digit_that_is_in_the_grounding_is_grounded(self):
        """
        GIVEN a number written with full-width digits
        WHEN the grounding holds the same digits, and then the ASCII ones
        THEN nothing is flagged
        """
        five = chr(0xFF15)

        assert find_ungrounded_numbers(f"It is {five}{five}", [f"value {five}{five}"]) == []
        assert find_ungrounded_numbers(f"It is {five}{five}", ["value 55"]) == []
        assert find_ungrounded_numbers("It is 55", [f"value {five}{five}"]) == []


class TestInvisibleCharacters:
    """Characters that render as nothing neither hide a number nor split one."""

    def test_a_number_split_by_a_zero_width_space_is_read_whole(self):
        """
        GIVEN an answer whose 23 is split by a zero-width space, and grounding with 2 and 3
        WHEN the numbers are checked
        THEN 23 is read whole and reported, though 2 and 3 are grounded
        """
        assert find_ungrounded_numbers("It is 2\u200b3.", ["2 and 3"]) == ["23"]

    def test_a_soft_hyphen_inside_a_source_number_still_grounds_it(self):
        """
        GIVEN grounding whose 14.19 holds a soft hyphen
        WHEN an answer that says 14.19 is checked
        THEN nothing is reported
        """
        assert find_ungrounded_numbers("It is 14.19.", ["value 14\u00ad.19"]) == []

    def test_a_bidi_override_does_not_hide_a_number(self):
        """
        GIVEN an answer whose number follows a right-to-left override
        WHEN the numbers are checked
        THEN the number is read and reported
        """
        assert find_ungrounded_numbers("It is \u202e14.19", ["nothing"]) == ["14.19"]

    def test_an_invisible_character_inside_a_citation_is_handled_as_absent(self):
        """
        GIVEN a citation with a zero-width space inside its bracket
        WHEN the numbers are checked
        THEN the citation is dropped as if the character were absent, and 1 is not read
        """
        assert find_ungrounded_numbers("See [1\u200b] for it.", ["nothing"]) == []

    def test_an_invisible_character_before_a_minus_sign_is_handled_as_absent(self):
        """
        GIVEN a minus sign that follows a zero-width space after a space
        WHEN the numbers are checked
        THEN the number is read with its sign
        """
        assert find_ungrounded_numbers("It is \u200b-5.", ["nothing"]) == ["-5"]

    def test_a_number_split_by_a_control_character_is_read_whole(self):
        """
        GIVEN an answer whose 23 is split by a null character
        WHEN the numbers are checked
        THEN 23 is reported
        """
        assert find_ungrounded_numbers("It is 2\x003.", ["2 and 3"]) == ["23"]


class TestUnderscoreEmphasis:
    """An underscore run that the chat panel takes for emphasis is no glue to a number.

    The shapes the panel and the check read alike are in
    ``tests/shared/assistant_emphasis_shapes.json`` (``test_checks_emphasis_shapes.py``). Here is
    what that file cannot say: grounding, copies, names, and the readers themselves.
    """

    def test_a_grounded_number_in_emphasis_is_not_reported(self):
        """
        GIVEN a number the data holds, written in bold with underscores
        WHEN the numbers are checked
        THEN nothing is reported
        """
        assert find_ungrounded_numbers("The total is __7000__ CZK.", ["7000"]) == []

    def test_a_grounding_text_is_read_with_its_emphasis_marks_taken_out(self):
        """
        GIVEN a grounding text whose 7000 is written in underscores
        WHEN an answer states 7000, written in underscores as well
        THEN nothing is reported: a text that writes _7000_ states 7000, read as the answer is
        """
        assert find_ungrounded_numbers("__7000__", ["The total is _7000_."]) == []
        assert find_ungrounded_numbers("It is 7000", ["a _7000_ b"]) == []

    def test_a_grounding_text_keeps_the_underscores_inside_a_word(self):
        """
        GIVEN a grounding text whose 7000 is glued to letters by underscores
        WHEN an answer states 7000
        THEN it is reported, as the glued number is no number there either
        """
        assert find_ungrounded_numbers("It is 7000", ["foo_7000_bar"]) == ["7000"]

    def test_a_name_with_underscores_is_masked_as_a_copy(self):
        """
        GIVEN a name that holds an emphasised number, repeated in the answer
        WHEN the numbers are checked with the name as a copy, and without it
        THEN the copy hides the 7, and without it the 7 is reported
        """
        answer = "We read Plan _7_ beta today."

        assert find_ungrounded_numbers(answer, [], copies=["Plan _7_ beta"]) == []
        assert find_ungrounded_numbers(answer, []) == ["7"]

    def test_a_copy_that_is_emphasised_in_the_answer_is_masked(self):
        """
        GIVEN a name repeated between underscores, with a number in it
        WHEN the numbers are checked with the name as a copy, and without it
        THEN the copy hides the 2027, and without it the 2027 is reported
        """
        answer = "The _Budget 2027_ is big."

        assert find_ungrounded_numbers(answer, [], copies=["Budget 2027"]) == []
        assert find_ungrounded_numbers(answer, []) == ["2027"]

    def test_a_copy_that_overlaps_a_date_after_a_mark_leaves_the_date_whole(self):
        """
        GIVEN a dotted date written after an underscore mark, and a name that starts inside the
              date and goes on past it
        WHEN the numbers are checked with the name as a copy, and without it
        THEN the date is dropped whole as the plain scan drops it, so the copy adds no number
             (the masked scan must take the marks out as the plain scan does: a literal
             underscore before the 1 would keep ``_1. 2. 2027`` from being a date)
        """
        answer = "on _1. 2. 2027 Plan 5 end"

        assert find_ungrounded_numbers(answer, []) == ["5"]
        assert find_ungrounded_numbers(answer, [], copies=["2027 Plan 5"]) == []

    def test_numbers_in_reads_a_name_as_the_answer_reads_its_copy(self):
        """
        GIVEN names whose numbers are in underscore emphasis or glued to a word
        WHEN the numbers the names hold are read
        THEN the emphasised one is read and the glued one is not
        """
        assert checks.numbers_in(["_Budget 2027_", "Plan_7", "_Plan 5"]) == {"2027", "5"}

    def test_a_character_no_table_knows_before_a_run_reads_as_punctuation(self):
        """
        GIVEN a run after U+0378, which Python's tables do not know (category Cn)
        WHEN the numbers are checked
        THEN the run is a mark, as after any punctuation (a browser that knows the character
             may read it as a letter, so this can only add a warning)
        """
        assert find_ungrounded_numbers("\u0378_7000", []) == ["7000"]

    def test_the_marks_of_a_text_are_its_runs_next_to_a_digit_that_can_open_or_close(self):
        """
        GIVEN texts with underscore runs
        WHEN their marks are found
        THEN a run is a mark when it can open and a digit follows it, or can close and a digit
             precedes it, and the range is the whole run
        """
        assert checks._underscore_marks("a __7__ b") == [(2, 4), (5, 7)]
        assert checks._underscore_marks("a_7 _ b __ c") == []
        assert checks._underscore_marks("_7") == [(0, 1)]
        assert checks._underscore_marks("7_") == [(1, 2)]

    def test_a_run_before_a_minus_and_a_digit_is_a_mark(self):
        """
        GIVEN runs before a minus sign, with more runs between the minus and the digit
        WHEN their marks are found
        THEN each is a mark when a digit follows the minus and the runs, and none is when nothing
             does (a minus at the end of the text, before a letter, or after a letter)
        """
        assert checks._underscore_marks("a _-5_") == [(2, 3), (5, 6)]
        assert checks._underscore_marks("__-_5_ x__") == [(0, 2), (3, 4), (5, 6)]
        assert checks._underscore_marks("x _-") == []
        assert checks._underscore_marks("_-a") == []
        assert checks._underscore_marks("a_-5 _x") == []

    def test_a_mark_is_filled_by_what_follows_it(self):
        """
        GIVEN marks in a text
        WHEN their fillers are found
        THEN a run between a sign minus and its digit is empty, with a break put in front of the
             minus, a run right before a sign minus is a break, and any other run is the dropped
             filler, which makes no sign
        """
        dropped, breaks = checks._DROPPED, checks._BREAK

        assert checks._mark_cuts("x -_5_") == ((2, 2, breaks), (3, 4, ""), (5, 6, dropped))
        assert checks._mark_cuts("[4,-_5]") == ((3, 3, breaks), (4, 5, ""))
        assert checks._mark_cuts("_-5_") == ((0, 1, breaks), (3, 4, dropped))
        assert checks._mark_cuts("3-_5_") == ((2, 3, dropped), (4, 5, dropped))
        assert checks._mark_cuts("_20_-40") == ((0, 1, dropped), (3, 4, dropped))
        assert checks._mark_cuts("__-_5_ x__") == (
            (0, 2, breaks),
            (3, 4, ""),
            (5, 6, dropped),
        )

    def test_a_range_after_a_mark_does_not_ground_a_sign(self):
        """
        GIVEN a range written with a mark, and a grounding that holds a negative number
        WHEN the numbers are checked
        THEN the 40 is reported: the panel shows 20-40, not 20 and -40
        """
        assert find_ungrounded_numbers("_20_-40", ["20 and -40"]) == ["40"]
        assert find_ungrounded_numbers("Range _10_-20 CZK", ["10, 20"]) == []

    @pytest.mark.parametrize(
        "answer",
        [
            "see https://a.b/_2027_",
            "see https://a.b/x?id=_2027",
            "see [doc](http://a.b/_2027)",
            "see [doc](http://a.b/x/_5_/y)",
            "[docs](https://example.com/report_2024_?page=3)",
            "https://example.com/_2024_/x",
            "see https://a.b/x?id=_-5_",
            "[doc](http://a.b/x?q=_-5_)",
        ],
    )
    def test_a_mark_in_a_url_or_a_link_target_leaves_it_whole(self, answer: str):
        """
        GIVEN a bare URL or a link target with an underscore mark in it
        WHEN the numbers are checked
        THEN nothing is reported, as before: the address is dropped whole and its digits unread
        """
        assert find_ungrounded_numbers(answer, []) == []

    def test_a_run_before_a_minus_in_an_address_is_dropped_and_elsewhere_a_break(self):
        """
        GIVEN a run before a sign minus, inside a URL, and the same run after a comma in text
        WHEN the fillers are found and the numbers are checked
        THEN inside the address it is the dropped filler, which keeps the address whole, and in
             text it is a break, so that ``[4,_-5]`` is no citation as ``[4,-5]`` is
        """
        dropped, breaks = checks._DROPPED, checks._BREAK

        assert checks._mark_cuts("see https://a.b/x?id=_-5_") == (
            (21, 22, dropped),
            (24, 25, dropped),
        )
        assert checks._mark_cuts("[4,_-5]") == ((3, 4, breaks),)
        assert find_ungrounded_numbers("[4,-5]", []) == []
        assert find_ungrounded_numbers("[4,_-5]", []) == ["4", "-5"]
        assert find_ungrounded_numbers("1.](__-100)2027", []) == ["1", "-100", "2027"]

    @pytest.mark.parametrize("after", [",", ";", "(", "="])
    def test_a_run_after_a_link_target_that_holds_a_scheme_keeps_its_sign(self, after: str):
        """
        GIVEN a link whose target holds ``https://``, then a run before a sign minus, with a
              grounding that holds -5
        WHEN the numbers are checked
        THEN nothing is reported: the drop steps replace the target first, so no bare URL starts
             inside it and the run after the link is read as text, the minus staying a sign
        """
        answer = f"[doc](https://a.b/x){after}_-5_"

        assert find_ungrounded_numbers(answer, ["-5"]) == []
        assert find_ungrounded_numbers(answer, []) == ["-5"]

    def test_a_grounding_text_reads_the_digits_of_an_address_as_text(self):
        """
        GIVEN a grounding text with a URL that holds a run before a sign minus
        WHEN an answer states -5
        THEN it is grounded, as it is by the same URL written without the run
        """
        grounding = "see https://a.b/x?id=_-5_"

        assert find_ungrounded_numbers("-5", [grounding]) == []
        assert find_ungrounded_numbers("-5", ["see https://a.b/x?id=-5"]) == []
        assert checks._mark_cuts(grounding)[0][2] == checks._DROPPED
        assert checks._mark_cuts(grounding, address_rule=False)[0][2] == checks._BREAK

    def test_a_minus_that_a_run_separates_from_its_digit_does_not_make_a_citation(self):
        """
        GIVEN ``[4,-_5]``, which dev checked as 4 because the run kept it from being a citation
        WHEN the numbers are checked
        THEN the 4 is reported, with the -5, and a plain ``[4,-5]`` is still a citation
        """
        assert find_ungrounded_numbers("[4,-5]", []) == []
        assert find_ungrounded_numbers("[4,-_5]", []) == ["4", "-5"]


class TestSquareBracketsInsideFullWidthOnes:
    """A square bracket inside full-width ones is read on its own, as the panel draws it."""

    def test_the_check_reads_it(self):
        """
        GIVEN an answer citing source 9, which was never given, inside full-width brackets
        WHEN the citations are checked
        THEN the answer fails and the square bracket is named
        """
        answer = "Claim \u3010see [9]\u3011."

        assert check_citations(answer, {1}) is False
        assert unknown_citations(answer, {1}) == ["[9]"]

    def test_the_history_clean_up_removes_it(self):
        """
        GIVEN an earlier answer with a citation inside full-width brackets
        WHEN its citations are stripped
        THEN only the square bracket goes
        """
        assert strip_citations("\u3010see [9]\u3011") == "\u3010see  \u3011"

    def test_the_number_check_does_not_read_its_number(self):
        """
        GIVEN an answer whose only digit is a citation inside full-width brackets
        WHEN its numbers are checked against nothing
        THEN none is reported
        """
        assert find_ungrounded_numbers("Claim \u3010see [9]\u3011.", []) == []

    def test_the_removal_takes_what_the_check_reads(self):
        """
        GIVEN a source cited inside full-width brackets
        WHEN the citations of the answer are removed, sources being hidden
        THEN the square bracket goes, with the blank before it
        """
        assert remove_citations("\u3010see [1]\u3011", {1}) == "\u3010see\u3011"


class TestUnknownCitations:
    """The brackets that name a number with no source, as the answer writes them."""

    def test_is_empty_when_every_number_is_a_source(self):
        """
        GIVEN an answer whose citations all name a source
        WHEN the unknown citations are listed
        THEN there is none
        """
        assert unknown_citations("See [1], [1-2] and [Source 2].", {1, 2}) == []

    def test_lists_each_spelling_once_in_order_of_appearance(self):
        """
        GIVEN an answer that repeats brackets with no source, in two spellings of one number
        WHEN the unknown citations are listed
        THEN each spelling is there once, in the order of its first appearance
        """
        answer = "a [Source 9], b [1] c [4, 5] d [Source 9] e [9] f [4, 5]"

        assert unknown_citations(answer, {1}) == ["[Source 9]", "[4, 5]", "[9]"]

    def test_names_a_bracket_without_the_link_target_after_it(self):
        """
        GIVEN a citation with no source that is the text of a markdown link
        WHEN the unknown citations are listed
        THEN only the bracket is named
        """
        assert unknown_citations("See [9](https://example.org/a).", {1}) == ["[9]"]


class TestSizeMarks:
    """A number with a mark of size right after it is read, as written or multiplied out."""

    @pytest.mark.parametrize(
        ("answer", "reported", "value"),
        [
            ("It costs 250k CZK.", "250k", "250 000"),
            ("It costs 5tis. K\u010d.", "5tis", "5000"),
            ("It costs 3M CZK.", "3M", "3,000,000"),
            ("It costs 75mil. K\u010d.", "75mil", "75000000"),
            ("It costs 75mio EUR.", "75mio", "75000000"),
            ("It costs 75mln z\u0142.", "75mln", "75000000"),
            ("It costs \u20ac5mn.", "5mn", "5000000"),
            ("It costs \u20ac7.5bn.", "7.5bn", "7500000000"),
            ("It costs 7,5mld. K\u010d.", "7,5mld", "7500000000"),
            ("It costs 2mrd CZK.", "2mrd", "2000000000"),
            ("It costs 250kEUR.", "250k", "250 000"),
        ],
    )
    def test_the_number_or_the_value_it_stands_for_supports_it(
        self, answer: str, reported: str, value: str
    ):
        """
        GIVEN an answer with a mark of size right after a number
        WHEN it is checked against nothing, the number, the value and ten times the value
        THEN the number and the value support it, and the report names it with its mark
        """
        written = "".join(char for char in reported if not char.isalpha())

        assert find_ungrounded_numbers(answer, []) == [reported]
        assert find_ungrounded_numbers(answer, [written]) == []
        assert find_ungrounded_numbers(answer, [value]) == []
        assert find_ungrounded_numbers(answer, [f"{value}0".replace(" ", "")]) == [reported]

    @pytest.mark.parametrize(
        ("answer", "reported", "value"),
        [
            ("Rozpo\u010det je 75 mil. K\u010d.", "75", "75 000 000"),
            ("It costs 7.5 billion CZK.", "7.5", "7500000000"),
            ("It costs 250 thousand CZK.", "250", "250000"),
            ("Stoj\u00ed to 250\u00a0tis. K\u010d.", "250", "250000"),
            ("Stoj\u00ed to 250 tis\u00edc K\u010d.", "250", "250000"),
            ("Stoj\u00ed to 7,5 milionu K\u010d.", "7,5", "7500000"),
            ("Stoj\u00ed to 20 mili\u00f3n\u016f K\u010d.", "20", "20000000"),
            ("It costs 3 Million CZK.", "3", "3000000"),
            ("It costs \u20ac5 mn.", "5", "5000000"),
            ("Stoj\u00ed to 7,5 mld. K\u010d.", "7,5", "7500000000"),
            ("O 60 miliard\u00e1ch K\u010d.", "60", "60000000000"),
            ("Stoj\u00ed to 3 biliony K\u010d.", "3", "3000000000000"),
            ("It costs 3 mio EUR.", "3", "3000000"),
            ("It costs 3 mln z\u0142.", "3", "3000000"),
            ("It costs 3 bn CZK.", "3", "3000000000"),
            ("It costs 3 mrd CZK.", "3", "3000000000"),
            ("It costs **75** mil. K\u010d.", "75", "75000000"),
            ("It costs 75 **million** CZK.", "75", "75000000"),
            ("It costs __75__ million CZK.", "75", "75000000"),
            ("It costs 75 _million_ CZK.", "75", "75000000"),
            ("It costs 75 **_million_** CZK.", "75", "75000000"),
            ("It costs 75 **__million__** CZK.", "75", "75000000"),
        ],
    )
    def test_a_word_of_size_after_a_blank_counts_too(self, answer: str, reported: str, value: str):
        """
        GIVEN an answer with a word of size one blank after a number
        WHEN it is checked against nothing, the number, the value and ten times the value
        THEN the number and the value support it, and the report names the number alone
        """
        assert find_ungrounded_numbers(answer, []) == [reported]
        assert find_ungrounded_numbers(answer, [reported]) == []
        assert find_ungrounded_numbers(answer, [value]) == []
        assert find_ungrounded_numbers(answer, [f"{value}0".replace(" ", "")]) == [reported]

    @pytest.mark.parametrize(
        ("answer", "values", "reported"),
        [
            ("200-250k CZK", ["200000", "250000"], ["200", "250k"]),
            ("200\u2013250 tis. K\u010d", ["200000", "250000"], ["200", "250"]),
            ("200 - 250 thousand CZK", ["200000", "250000"], ["200", "250"]),
            ("5 to 60 billion CZK", ["5000000000", "60000000000"], ["5", "60"]),
            ("od 5 do 60 miliard K\u010d", ["5000000000", "60000000000"], ["5", "60"]),
            ("5 a\u017e 60 miliard K\u010d", ["5000000000", "60000000000"], ["5", "60"]),
            ("between 5 and 60 million CZK", ["5000000", "60000000"], ["5", "60"]),
            ("mezi 5 a 60 mil. K\u010d", ["5000000", "60000000"], ["5", "60"]),
            ("5\u201460 million CZK", ["5000000", "60000000"], ["5", "60"]),
            ("5\u221260 million CZK", ["5000000", "60000000"], ["5", "60"]),
            ("5\u201560 million CZK", ["5000000", "60000000"], ["5", "60"]),
            ("5 or 60 million CZK", ["5000000", "60000000"], ["5", "60"]),
            ("5 nebo 60 milion\u016f K\u010d", ["5000000", "60000000"], ["5", "60"]),
            ("-5 to -3 million CZK", ["-5000000", "-3000000"], ["-5", "-3"]),
            ("$5-$60 million", ["5000000", "60000000"], ["5", "60"]),
            ("\u20ac5 to \u20ac60 million", ["5000000", "60000000"], ["5", "60"]),
            ("CZK 5 to CZK 60 million", ["5000000", "60000000"], ["5", "60"]),
            ("**5**\u2013**60** million CZK", ["5000000", "60000000"], ["5", "60"]),
            ("_5_ - _60 million_ CZK", ["5000000", "60000000"], ["5", "60"]),
            ("**$5** to **$60** million", ["5000000", "60000000"], ["5", "60"]),
        ],
    )
    def test_the_first_number_of_a_range_shares_the_size(
        self, answer: str, values: list[str], reported: list[str]
    ):
        """
        GIVEN a range of two numbers with a size after the second alone
        WHEN it is checked against nothing, both values and the second one only
        THEN both values support it, and without the first the first number is reported
        """
        assert find_ungrounded_numbers(answer, []) == reported
        assert find_ungrounded_numbers(answer, values) == []
        assert find_ungrounded_numbers(answer, values[1:]) == reported[:1]

    @pytest.mark.parametrize(
        ("answer", "reported"),
        [
            ("5% to 60 million", "5"),
            ("5, 60 million", "5"),
            ("5k-60 million", "5k"),
            ("5 K\u010d to 60 million", "5"),
        ],
    )
    def test_a_number_outside_a_range_keeps_its_own_size(self, answer: str, reported: str):
        """
        GIVEN a number with a unit, a comma or a size of its own before one with a size
        WHEN the data holds the first number only as multiplied by the size of the second
        THEN it is reported
        """
        assert find_ungrounded_numbers(answer, ["5000000", "60"]) == [reported]

    @pytest.mark.parametrize(
        "answer",
        [
            "5 m",
            "5 k 10",
            "5 K",
            "5 milling",
            "5 tis\u00edcin",
            "5 million_CZK",
            "5  million",
            "5\nmillion",
        ],
    )
    def test_no_other_word_after_a_blank_is_a_size(self, answer: str):
        """
        GIVEN a letter, a longer word, or a word of size that no single blank parts from a number
        WHEN the data holds only the multiplied values and the 10
        THEN the number is reported
        """
        assert find_ungrounded_numbers(answer, ["5000", "5000000", "10"]) == ["5"]

    @pytest.mark.parametrize("answer", ["0 to 60 million CZK", "0k", "0.0 million CZK"])
    def test_a_zero_with_a_size_is_only_supported_by_a_zero(self, answer: str):
        """
        GIVEN a zero that has a size of its own or shares one
        WHEN the data holds small numbers, which round to zero thousand or million, and then a zero
        THEN only the zero supports it
        """
        zero = answer.split(" ")[0]

        assert find_ungrounded_numbers(answer, ["3", "40", "60"]) == [zero]
        assert find_ungrounded_numbers(answer, ["0", "60"]) == []

    def test_a_scale_unit_that_starts_with_a_size_keeps_it(self):
        """
        GIVEN a scale unit that starts with a word of size and holds a number, repeated in an answer
        WHEN the answer is checked with the unit as a copy against the value written out
        THEN the value supports the number, and the number of the unit is not reported
        """
        unit = "mil. K\u010d 2027"
        answer = f"Rozpo\u010det je 75 {unit}."

        assert find_ungrounded_numbers(answer, ["75000000"], copies=[unit], units=[unit]) == []
        assert find_ungrounded_numbers(answer, [], copies=[unit], units=[unit]) == ["75"]

    def test_a_source_with_a_word_of_size_states_both(self):
        """
        GIVEN sources that write a size after a blank, one of them after a range
        WHEN an answer writes the values out, and the numbers alone
        THEN all are supported
        """
        sources = ["Rozpo\u010det je 75 mil. K\u010d.", "5\u201360 billion CZK"]
        answer = "75 000 000, then 75; 5 000 000 000 and 60000000000, then 5 and 60."

        assert find_ungrounded_numbers(answer, sources) == []

    @pytest.mark.parametrize("answer", ["250k-300k CZK", "CZK250k-300k", "250k\u2013300k"])
    def test_both_numbers_of_a_range_are_read(self, answer: str):
        """
        GIVEN a range of two numbers with a mark of size, also with a currency in front
        WHEN it is checked against nothing
        THEN both are reported, and neither has a sign
        """
        assert find_ungrounded_numbers(answer, []) == ["250k", "300k"]

    def test_a_rounded_value_supports_it(self):
        """
        GIVEN 7.5bn in an answer and a longer value in the data
        WHEN the value rounds or shortens to it, and when it does not
        THEN only the first supports it
        """
        assert find_ungrounded_numbers("It costs 7.5bn.", ["7 532 000 000"]) == []
        assert find_ungrounded_numbers("It costs 7.5bn.", ["7 632 000 000"]) == ["7.5bn"]

    def test_a_source_with_such_a_mark_states_both(self):
        """
        GIVEN a source that writes 250k
        WHEN an answer writes the value out, and the number alone
        THEN both are supported
        """
        assert find_ungrounded_numbers("It is 250 000 or 250.", ["250k"]) == []

    def test_a_long_number_keeps_all_its_digits(self):
        """
        GIVEN a number of 40 digits
        WHEN it is checked against itself and against one that differs in the last digit
        THEN only itself supports it
        """
        number = "1234567890" * 4

        assert find_ungrounded_numbers(number, [number, "250k"]) == []
        assert find_ungrounded_numbers(number, [number[:-1] + "1", "250k"]) == [number]

    @pytest.mark.parametrize("answer", ["It is 7x higher.", "Je 7x vy\u0161\u0161\u00ed."])
    def test_a_multiple_before_a_word_is_a_number(self, answer: str):
        """
        GIVEN a multiple such as 7x before a word
        WHEN it is checked against nothing and against 7
        THEN only the second supports it
        """
        assert find_ungrounded_numbers(answer, []) == ["7x"]
        assert find_ungrounded_numbers(answer, ["7"]) == []

    @pytest.mark.parametrize(
        "answer",
        [
            "A 4K screen",
            "GPT-4k",
            "a 9B model",
            "5m wide",
            "2x",
            "3x3",
            "5kg",
            "5min",
            "Q3k",
            "5Mb",
        ],
    )
    def test_a_name_or_a_unit_is_still_left_alone(self, answer: str):
        """
        GIVEN a letter that belongs to a name, a unit or a formula
        WHEN the numbers are checked
        THEN none is reported
        """
        assert find_ungrounded_numbers(answer, []) == []

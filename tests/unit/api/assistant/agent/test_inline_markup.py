"""Tests for the reader of emphasis marks, which says what the chat panel hides in an answer.

No network and no database. The reader (``inline_markup.emphasis_underscores``) says which
underscores of an answer are marks of emphasis, the ones the panel hides, so that the number in
``__7000__`` is read as the bare 7000 the user sees. Each row gives an answer and the same answer
with every underscore the reader takes for a mark replaced by ``^``, so the row shows which marks
are read and which underscores stay as they are. The readings of the rows were settled with
micromark, the parser of the panel (``fromMarkdown`` of ``mdast-util-from-markdown``), and the
rows where the reader reads more than micromark does say why.
"""

import pytest

from api.assistant.agent.inline_markup import doubtful_underscores, emphasis_underscores
from tests.shared.timing import assert_linear_time

# A surrogate pair split in two: in a Python string, two lone surrogates.
_SURROGATES = chr(0xD83D) + chr(0xDE00)
# The digits 7000 in full width, and a no-break space.
_WIDE = "".join(chr(code) for code in (0xFF17, 0xFF10, 0xFF10, 0xFF10))
_NBSP = chr(0xA0)


def _shown(text):
    """Show the answer with each underscore the reader takes for a mark replaced by ``^``."""
    marks = set(emphasis_underscores(text))
    return "".join("^" if number in marks else char for number, char in enumerate(text))


def _case(name, answer, expected):
    """Build a row: the answer and the answer with its marks replaced by ``^``."""
    return pytest.param(answer, expected, id=name)


# fmt: off
_EMPHASIS = [
    _case("strong-in-a-sentence", "The total is __7000__ CZK.", "The total is ^^7000^^ CZK."),
    _case("emphasis", "_7000_", "^7000^"),
    _case("strong-and-emphasis-together", "___7000___", "^^^7000^^^"),
    _case("a-title-number", "__7.__ Million", "^^7.__ Million"),
    _case("a-title-number-after-a-bold-one", "**1.** Intro\n__7.__ Million",
          "**1.** Intro\n^^7.__ Million"),
    _case("a-number-with-a-space-inside", "_7 000_", "^7 000^"),
    _case("a-decimal-comma", "_7,5_", "^7,5^"),
    _case("a-negative-number-keeps-the-underscore-before-the-sign", "_-5_", "_-5^"),
    _case("a-full-stop-after-the-closing-mark", "__7000__.", "^^7000^^."),
    _case("inside-bold-stars", "**_7000_**", "**^7000^**"),
    _case("full-width-digits", f"_{_WIDE}_", f"^{_WIDE}^"),
    _case("typographic-quotes-around", "„__7000__“", "„^^7000^^“"),
    _case("a-no-break-space-before", f"{_NBSP}_7000_", f"{_NBSP}^7000^"),
    _case("several-in-one-line", "_7000_ and snake_case_2 and __8__",
          "^7000^ and snake_case_2 and ^^8^^"),
    _case("an-inner-emphasis-in-an-outer-one", "_7000 __8__ x_", "^7000 ^^8^^ x_"),
    # What the opening run cannot use stays text: three marks opened, one closes.
    _case("only-the-inner-mark-of-an-opening-run-pairs", "___7000_", "__^7000^"),
]

# The blocks that hold the text: the marks of the quote, the item and the heading are not the
# text's, and the positions come back to the answer.
_BLOCKS = [
    _case("a-list-item", "- __7000__ x", "- ^^7000^^ x"),
    _case("an-ordered-list-item", "1. __7000__ x\n   _8_ y", "1. ^^7000^^ x\n   ^8^ y"),
    _case("a-block-quote", "> __7000__ x", "> ^^7000^^ x"),
    _case("a-heading", "# __7000__", "# ^^7000^^"),
    _case("a-heading-with-a-closing-sequence", "# __7000__ #", "# ^^7000^^ #"),
    _case("a-heading-in-an-item-in-a-quote", "> - # __7000__ #", "> - # ^^7000^^ #"),
    _case("a-setext-heading", "__7000__\n===", "^^7000^^\n==="),
    _case("emphasis-over-the-lines-of-an-item", "- a _7\n  b 8_ c", "- a ^7\n  b 8^ c"),
    _case("emphasis-over-the-lines-of-a-quote", "> _7\n> 8_", "> ^7\n> 8^"),
    _case("a-continuation-line-with-a-tab", "a\n\t_7000_ b", "a\n\t^7000^ b"),
    _case("a-tab-under-an-item", "1. a\n\n\t_7_ b", "1. a\n\n\t^7^ b"),
    _case("a-setext-underline-and-a-final-newline", "_7000_\n=====\n", "^7000^\n=====\n"),
    _case("a-line-after-a-numeric-definition-line", "[1]: x _7_\n_7_", "[1]: x ^7^\n^7^"),
]

# Links and images: the text of a link is paired by itself, and a link keeps its destination.
_LINKS = [
    _case("the-text-of-a-link", "[_7000_](http://a.b)", "[^7000^](http://a.b)"),
    _case("a-link-with-more-text-and-a-mark-after-it", "[a _7000_ b](<http://x>) _8_",
          "[a ^7000^ b](<http://x>) ^8^"),
    _case("a-reference-link", "[_7000_][x]\n\n[x]: http://a.b", "[^7000^][x]\n\n[x]: http://a.b"),
    # micromark shows the description of an image as plain text; here its marks are read, which
    # is the safe side.
    _case("the-description-of-an-image", "![_7000_](http://a.b)", "![^7000^](http://a.b)"),
    # The parser reads the description on its own, so its marks have positions of their own, which
    # must not land on an underscore of the text around it.
    _case("the-description-of-an-image-moves-no-mark", "_x_7 ![_a_](http://a.b)",
          "_x_7 ![_a_](http://a.b)"),
]

# Underscores that are no marks: nothing is left of them for the check to treat as markup.
_TEXT = [
    _case("no-closing-mark", "_7000", "_7000"),
    _case("no-opening-mark", "7000_", "7000_"),
    _case("a-closing-run-inside-a-word", "__7000__CZK", "__7000__CZK"),
    _case("an-escaped-pair", "x\\_7000\\_ y", "x\\_7000\\_ y"),
    _case("a-code-span", "`_7000_`", "`_7000_`"),
    _case("a-fenced-code-block", "```\n_7000_\n```", "```\n_7000_\n```"),
    _case("marks-that-no-digit-is-beside", "_[1]_ 7000", "_[1]_ 7000"),
    _case("a-digit-before-and-text-after", "_7000\nand more_", "^7000\nand more_"),
    _case("identifier-with-a-digit-after", "a_1", "a_1"),
    _case("identifier-with-a-year", "x_2027", "x_2027"),
    _case("identifier-with-several-underscores", "snake_case_2", "snake_case_2"),
    _case("a-number-between-words", "foo_7000_bar", "foo_7000_bar"),
    _case("a-capital-letter-and-a-zero", "C_0", "C_0"),
]

# Where the two parsers may read an answer differently, an underscore that could be a mark is read
# as one (see ``doubtful_underscores``). Each row would be read differently by the exact reading.
_DOUBT = [
    _case("after-a-line-that-may-start-html", "<div>\n_7000 x", "<div>\n^7000 x"),
    _case("a-block-that-crosses-into-the-html-region", "_7000\n<b>x", "^7000\n<b>x"),
    _case("before-the-html-region-the-reading-is-exact", "_7000_\n\n<div>\n\n_7000_",
          "^7000^\n\n<div>\n\n^7000^"),
    _case("before-the-html-region-an-unpaired-mark-is-text", "_7000\n\n<div>", "_7000\n\n<div>"),
    # The null character is a character of the answer that the parser replaces, so the block
    # cannot be placed in the answer.
    _case("a-block-that-cannot-be-placed-in-the-answer", "\x00 _7000", "\x00 ^7000"),
    # A run that can both open and close is where markdown-it and micromark add up the lengths
    # for the rule of three differently once part of a run is used: micromark pairs the last
    # run with the one before it, markdown-it does not.
    _case("a-run-that-both-opens-and-closes", "_>____>7__", "_>____>7^^"),
    # An indented line right under a definition is a paragraph for micromark and code for
    # markdown-it; indented code is read as marks too, shown or not.
    _case("an-indented-line-under-a-definition", "[a]: http://u\n    _7_ x",
          "[a]: http://u\n    ^7^ x"),
    _case("indented-code", "text\n\n    _7_", "text\n\n    ^7^"),
    # micromark reads the line indented by four spaces under a nested quote as a lazy line of the
    # quote's paragraph, so the mark after 5466 closes the one before foo; markdown-it ends the
    # paragraph at the code line and starts another, so the doubt covers the paragraph after it.
    _case("a-paragraph-after-code-under-a-nested-quote", "> > a\n    - b _foo\n5466_ x",
          "> > a\n    - b _foo\n5466^ x"),
    # The mark before 2097 pairs with one on the next line for micromark; the region of doubt
    # starts at the line that may start HTML, and covers the lines of its paragraph above it.
    _case("a-paragraph-above-the-html-region", '\ttotal x\n0. (_2097\n2) <a title="_8848_">x</a> _3191__',
          '\ttotal x\n0. (^2097\n2) <a title="^8848^">x</a> ^3191^^'),
]
# fmt: on


class TestEmphasisUnderscores:
    """The underscores of an answer that the panel reads as emphasis marks."""

    @pytest.mark.parametrize(
        ("answer", "expected"), [*_EMPHASIS, *_BLOCKS, *_LINKS, *_TEXT, *_DOUBT]
    )
    def test_marks_are_read_where_the_panel_hides_them(self, answer, expected):
        """
        GIVEN an answer with underscores beside digits, in a sentence, a list, a quote, a heading,
              a link or in no markup at all
        WHEN the marks of emphasis are read
        THEN the answer with the marks replaced by ``^`` is the one the row gives
        """
        assert _shown(answer) == expected

    def test_the_positions_are_sorted_and_without_repeats(self):
        """
        GIVEN an answer with marks in several blocks, one of them read by the doubt rule
        WHEN the marks are read
        THEN the positions come in order, each once
        """
        positions = emphasis_underscores("__7__\n\n- _8_\n\n<b>\n\n_9_")

        assert list(positions) == sorted(set(positions))
        assert len(positions) == 4 + 2 + 2

    def test_a_block_too_long_for_the_exact_reading_is_read_by_the_doubt_rule(self):
        """
        GIVEN a paragraph of 40 000 characters with a mark that has no closing one
        WHEN the marks are read
        THEN the mark is read as one, where the exact reading would find none
        """
        assert emphasis_underscores("_7000 " + "x " * 20_000) == (0,)

    def test_a_split_surrogate_pair_raises_a_value_error(self):
        """
        GIVEN an answer with a split surrogate pair (two lone surrogates), after a pair of marks
        WHEN the marks are read
        THEN a ValueError is raised, as the parser raises on it where it reads such a pair
        """
        with pytest.raises(ValueError, match="surrogate"):
            emphasis_underscores(f"_7000_ {_SURROGATES}")


class TestDoubtfulUnderscores:
    """The reading for a text the exact one cannot take."""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            _case("an-emphasis-pair", "_7000_", (0, 5)),
            _case("a-strong-pair", "__7__ x", (0, 1, 3, 4)),
            _case("an-opening-run-without-a-closing-one", "_7000", (0,)),
            _case("a-closing-run-without-an-opening-one", "7000_ x", (4,)),
            _case("inside-a-word", "snake_case_2 and a_7_b", ()),
            _case("a-run-with-no-digit-beside-it", "_x_ y", ()),
            _case("a-run-between-a-digit-and-a-letter", "7__a", ()),
            _case("a-run-and-a-digit-with-a-space-between", "_ 7 _", ()),
        ],
    )
    def test_a_run_beside_a_digit_is_read_when_it_can_open_or_close_there(self, text, expected):
        """
        GIVEN a text with runs of underscores, beside digits or not
        WHEN the underscores that could be marks are found
        THEN a run with a digit after it that can open there, or a digit before it that can close
              there, is read, every character of it, and no other
        """
        assert doubtful_underscores(text) == expected

    def test_only_the_stretch_asked_for_is_read(self):
        """
        GIVEN a text with a pair of marks on each of three lines
        WHEN the underscores are found from the start of the second line to the start of the third
        THEN only those of the second line are
        """
        text = "_1_\n_2_\n_3_"

        assert doubtful_underscores(text, 4, 8) == (4, 6)

    def test_the_end_of_the_text_is_the_default(self):
        """
        GIVEN a text with a pair of marks on each of two lines
        WHEN the underscores are found from the start of the second line
        THEN those of the second line to the end of the text are
        """
        assert doubtful_underscores("_1_\n_2_", 4) == (4, 6)

    def test_a_split_surrogate_pair_is_read_like_any_other_character(self):
        """
        GIVEN a text with a split surrogate pair, which the exact reading refuses
        WHEN the underscores that could be marks are found
        THEN the marks are found and nothing is raised
        """
        assert doubtful_underscores(f"_7000_ {_SURROGATES}") == (0, 5)


def _a_long_unpaired_run(size):
    """Make a run of ``size`` underscores in front of a number."""
    return "_" * size + "7000"


class TestMarksAreReadInLinearTime:
    """Long answers of one shape are read in time that grows with their length."""

    @pytest.mark.parametrize(
        ("build", "size"),
        [
            pytest.param(_a_long_unpaired_run, 100_000, id="a-long-unpaired-run"),
            pytest.param(
                lambda n: "7" + "_" * n + "7", 100_000, id="a-long-run-between-two-digits"
            ),
            pytest.param(lambda n: "_1 " * n, 20_000, id="a-mark-and-a-number-on-and-on"),
            pytest.param(lambda n: "_1_ " * n, 20_000, id="pairs-on-and-on"),
            pytest.param(lambda n: "_1" * n + "_" * n, 15_000, id="marks-nested-deep"),
            pytest.param(lambda n: "[_1_](" * n, 10_000, id="links-that-never-close"),
            pytest.param(lambda n: "[_1 " * n, 20_000, id="brackets-that-never-close"),
            pytest.param(lambda n: "[_1_](http://a.b) " * n, 10_000, id="links-on-and-on"),
            pytest.param(lambda n: "\n".join(["- _7_ x"] * n), 15_000, id="a-list-item-per-line"),
            pytest.param(lambda n: "_7 x\n" * n, 15_000, id="a-paragraph-of-many-lines"),
            pytest.param(lambda n: "\x00 _7000\n" * n, 10_000, id="blocks-that-cannot-be-placed"),
            pytest.param(
                lambda n: "_>____>7__\n" * n, 10_000, id="blocks-with-a-run-for-the-rule-of-three"
            ),
            pytest.param(
                lambda n: "# h\n    _1_\n" * n, 3_000, id="code-blocks-that-end-at-a-heading"
            ),
            pytest.param(
                lambda n: "# h\n    _1_\nx __2__ y\n" * n,
                3_000,
                id="code-blocks-and-paragraphs-in-one-run-of-lines",
            ),
        ],
    )
    def test_a_long_answer_takes_time_in_proportion_to_its_length(self, build, size):
        """
        GIVEN an answer of about 100 000 characters of one shape, made once at a quarter of its
              size and once at its full size
        WHEN the marks are read, each answer read three times and the shortest time kept
        THEN the time grows in proportion to the length
        """
        assert_linear_time(build, size, emphasis_underscores)

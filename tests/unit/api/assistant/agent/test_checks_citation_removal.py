"""Tests for removing citations from an answer, whole and piece by piece."""

import random

import pytest

from api.assistant.agent import checks
from api.assistant.agent.checks import (
    CitationStreamFilter,
    cited_numbers,
    remove_citations,
)
from api.assistant.agent.prompt import ASSISTANT_TAGS
from tests.shared.timing import assert_linear_time

SOURCES = {1, 2, 3}

_ANSWERS = [
    "The midpoint [1].",
    "The compromise is the midpoint [1](https://example.org/a) of the median [2], [3].",
    "[1] Starts with a citation.\n[2] [3] And so does this line.\nPlain line.",
    "The range is [11.54, 14.19], see [source 2] and [1-3][4].",
    "Full-width \u30101\u3011 and \u30102, 3\u3011 end the sentence \u30101\u3011",
    "A markdown [link text](https://example.org/b) stays, a [1] (5 experts) goes.",
    "Open bracket [ never closes and neither does [1",
    "Link target [1](https://exa mple stops at the space.",
    "Link target [1](https://never.closes",
    "Nested [a [1] b] and a lone ] and a lone [.",
    "Trailing blanks before the end [1]   ",
    "Tabs\t[1]\tand nbsp\u00a0[2]\u00a0here.",
    "No citations here at all, only 5 experts and 11.54.",
    "Nested [[1]2] and [1[2]] and [[1]1] and [ [1] 2] here.",
    "A list:\n  [1] indented item\n\t[2]\ttabbed item\n  [3]\n[1]  x",
    "Crisp [5, 5, 5], [0, 0, 0], [0, 0] and [1, 1] stay; [2] goes, [7] stays.",
    "The scale is [1-3] [1]. The values: [1, 2] and [3], twice [2, 2].",
    "Code `opinions[1]`, ``x`[2]`` [2] and `[1] never closed\n\n[3] ends.",
    "Fence [1]:\n```python\nopinions[1]\n\nx = [1, 2]\n```\nafter [2].",
    "An open fence [1]\n```\nopinions[1]\n\nrow[2]",
    f"Far{' ' * 30}```\n\na[1]\n```",
    "Link [1](https://x/`[2]`) and [docs]`[1]` and [`[1]`] and ` [1] ``.",
    "A fuzzy number [6, 8, 11], a scale [1, 5], [0, 1], a value [4] and a pair [1, 2] [7].",
    "Mixed [ \u30101\u3011 2] and \u3010 [1] 2\u3011 and [1](\u30102\u3011) here.",
    "Names [project_data] and [Project Data](https://x/y) and [a_ij] and [TODO] stay or go.",
    "See [docs](https://docs.example.com/x) and [data] (b) then [Source](u) [1](v) [docs](w",
    "[docs][docs](u)[1](v)[data] [[docs]data](x) [[docs] data] [data\n](y) [docs]\n[docs](",
    "[tool result] Starts\n  [System Instruction] indented [source]\nPlain [search_docs]  ",
    "Nested [[project_data] data] and [a [get_project_result] b] and [project_data",
    "The error is 5.68 [project_data",
    "Cut [TODO [docs [data ",
    "Cut at a line\n  \u3010Earlier Answer",
    "Kept `[docs] and `[data",
    "`x\n[1]\n[docs [data",
    "",
]

# What the person's own words may hold, so that the answers above keep such a bracket.
_OWN_TEXTS = [(), ("Why [project_data] and \u3010Docs\u3011?", "[ data ]")]

# Every tag of the prompt, as a model may spell it between brackets.
_TAG_SPELLINGS = sorted(
    {
        spelling
        for tag in ASSISTANT_TAGS
        for spelling in (tag, tag.upper(), tag.replace("_", "-"), tag.replace("_", " "))
    }
)


def _streamed(text: str, pieces: list[str], own_texts: tuple[str, ...] = ()) -> str:
    """Feed pieces of ``text`` to a filter with :data:`SOURCES` and join what it lets out."""
    assert "".join(pieces) == text
    stream = CitationStreamFilter(SOURCES, own_texts=own_texts)
    return "".join(stream.feed(piece) for piece in pieces) + stream.finish()


# Recorded answers of the evaluation run e18 (questions dev-P-01 and dev-P-08), which cite
# the internal tag of the project block as if it were a source.
_RECORDED_EN = (
    "The overall result is a best compromise with a centroid of 30.68, which corresponds to a "
    'Likert reading of 25 ("Rather disagree") [project_data]. The panel shows a "high" '
    "agreement level, indicated by a maximum error of 5.68 [project_data].\n\nRegarding the "
    "lean, the result leans towards **no** (disagreement). Although the arithmetic mean is "
    "higher at 36.36, the median is 25.00, and the final compromise is pulled closer to the "
    "median. With 14 out of 22 experts answering 0 or 25, the panel clearly leans toward "
    "disagreement [1]."
)
_RECORDED_EN_CLEAN = (
    "The overall result is a best compromise with a centroid of 30.68, which corresponds to a "
    'Likert reading of 25 ("Rather disagree"). The panel shows a "high" '
    "agreement level, indicated by a maximum error of 5.68.\n\nRegarding the "
    "lean, the result leans towards **no** (disagreement). Although the arithmetic mean is "
    "higher at 36.36, the median is 25.00, and the final compromise is pulled closer to the "
    "median. With 14 out of 22 experts answering 0 or 25, the panel clearly leans toward "
    "disagreement."
)
_RECORDED_CS = "Maxim\u00e1ln\u00ed chyba (\u0394max) \u010din\u00ed 5,68 [project_data]."
_RECORDED_CS_CLEAN = "Maxim\u00e1ln\u00ed chyba (\u0394max) \u010din\u00ed 5,68."


class TestRemoveCitations:
    """A citation goes with the blanks before it and the link target after it."""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("The midpoint [1].", "The midpoint."),
            ("a [1], b [2][3].", "a, b."),
            ("see [1](https://x/y) now", "see now"),
            ("[1] Start", "Start"),
            ("first\n[1] second", "first\nsecond"),
            ("a\n  [1] b", "a\n  b"),
            ("  [1] b", "  b"),
            ("[1, 2] and [2] and [7]", "and and [7]"),
            ("a\n  [1]\n[2]  c", "a\n  \nc"),
            ("a [1-3] b [1, 2] c [source 2] d", "a b c d"),
            ("\u30101\u3011 x \u30102, 3\u3011", "x"),
            ("Result [1] (5 experts)", "Result (5 experts)"),
            ("Result [1](a", "Result(a"),
            ("It is 5.68 [project_data].", "It is 5.68."),
            ("see [docs] (https://x/y) now", "see (https://x/y) now"),
            ("a [data]", "a"),
            ("a [project data]\n", "a\n"),
            ("see [1](https://x/y) and [docs]", "see and"),
            ("[tool result] Start", "Start"),
            ("first\n[project_data] second", "first\nsecond"),
            ("a\n  [System Instruction] b", "a\n  b"),
            ("a [project_data] b [search_docs][get_project_result].", "a b."),
            ("a [b [project_data] c] d", "a [b c] d"),
            ("[[project_data] data]", ""),
        ],
    )
    def test_removes_the_citation_and_the_blanks_around_it(self, text: str, expected: str):
        """
        GIVEN an answer with citations in several forms and positions
        WHEN the citations are removed
        THEN no marker, link target or doubled blank is left
        """
        assert remove_citations(text, SOURCES) == expected

    @pytest.mark.parametrize(
        "text",
        [
            "The range is [11.54, 14.19].",
            "A [link](https://example.org) here.",
            "A group [lower 6, upper 11] is words.",
            "No brackets, 5 experts.",
        ],
    )
    def test_keeps_a_bracket_that_is_not_a_citation(self, text: str):
        """
        GIVEN a text whose brackets are decimals, a link or words
        WHEN the citations are removed
        THEN the text is unchanged
        """
        assert remove_citations(text, SOURCES) == text

    @pytest.mark.parametrize(
        "text",
        [
            "The scale is [1-3].",
            "the values are [1, 2, 3]",
            "A value between [1, 3] is low.",
            "**Values:** [1, 2, 3]",
            "x = [1, 2]",
            "x \u2208 [1, 3] and $x \\in [1, 3]$ and $x\\in[1, 3]$",
            "The interval\n[1, 3]",
            "\u0160k\u00e1la je [1-3].",
            "pokud by byly hodnoty [1, 2, 3], pak",
            "na stupnici [1\u20133]",
            "mezi fuzzy \u010d\u00edslem [1, 2, 3] a st\u0159edem",
            "They gave [1, 1, 1, 3, 3] in the end.",
        ],
    )
    def test_keeps_several_numbers_that_are_a_value(self, text: str):
        """
        GIVEN a bracket of numbers that all name a source, right after a word that a value
              follows, or with a number written twice
        WHEN the citations are removed
        THEN the text is unchanged
        """
        assert remove_citations(text, SOURCES) == text

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("how close the mean and median are [1].", "how close the mean and median are."),
            ("on a five-point scale [3]", "on a five-point scale"),
            ("within a given range [1][3].", "within a given range."),
            ("The values are low [1, 2].", "The values are low."),
            (
                "It works with triangular fuzzy numbers [1, 2].",
                "It works with triangular fuzzy numbers.",
            ),
            ("The analysis [1, 2] and the upscale [1, 2].", "The analysis and the upscale."),
            ("The scale [Source 1, Source 1] is wide.", "The scale is wide."),
        ],
    )
    def test_removes_a_citation_near_such_a_word(self, text: str, expected: str):
        """
        GIVEN one number or a labelled one after a word that a value may follow, and several
              numbers after a word that only looks like one
        WHEN the citations are removed
        THEN each goes
        """
        assert remove_citations(text, SOURCES) == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("Read `opinions[1]` first [1].", "Read `opinions[1]` first."),
            ("Read ``a`[1]`` first [1].", "Read ``a`[1]`` first."),
            ("A `[docs]` stays, [docs] goes.", "A `[docs]` stays, goes."),
            ("```\na[1]\n\nb[2]\n```\nThen [1].", "```\na[1]\n\nb[2]\n```\nThen."),
            ("Open:\n```\na[1]\n\nb[2]", "Open:\n```\na[1]\n\nb[2]"),
            ("A stray ` sign [1].\n\nThen ` again [2].", "A stray ` sign.\n\nThen ` again."),
            ("A stray `` sign [1] and ` one [2].", "A stray `` sign and ` one."),
            (
                "A stray ` sign [1].\n \t\r\nThen ` again [2].",
                "A stray ` sign.\n \t\r\nThen ` again.",
            ),
            ("Use ``` to fence [1].\n\nThen [2].", "Use ``` to fence.\n\nThen."),
            ("```\na[1]\n````\nThen [1].", "```\na[1]\n````\nThen."),
            ("- ```\n  a[1]\n\n  b[2]\n  ```\n- c [1]", "- ```\n  a[1]\n\n  b[2]\n  ```\n- c"),
            ("> ```\n> a[1]\n>\n\n> b[2]\n> ```\nc [1]", "> ```\n> a[1]\n>\n\n> b[2]\n> ```\nc"),
            (
                "1. ```\n   a[1]\n\n   b[2]\n   ```\n2. c [1]",
                "1. ```\n   a[1]\n\n   b[2]\n   ```\n2. c",
            ),
            ("[1]`[2]`", "`[2]`"),
        ],
    )
    def test_leaves_a_bracket_in_code_alone(self, text: str, expected: str):
        """
        GIVEN brackets inside a code span or a fenced block, and beside a backtick that opens none
        WHEN the citations are removed
        THEN those in code stay as written and the others go
        """
        assert remove_citations(text, SOURCES) == expected

    @pytest.mark.parametrize(
        "name",
        [
            "project_data",
            "project data",
            "Project Data",
            "PROJECT-DATA",
            "project\u2011data",
            " project_data ",
            "project result",
            "project_result",
            "tool result",
            "Tool_Result",
            "tool results",
            "search_docs",
            "Search Docs",
            "get_project",
            "list_my_projects",
            "get_project_result",
            "get project opinions",
            "get_project_opinions",
            "System Instruction",
            "system_instructions",
            "source",
            "Sources",
            "doc",
            "DOCS",
            "Document",
            "documents",
            "data",
            "Zdroj",
            "zdroje",
            "project  data",
            "Project\u00a0Data",
            "project \t_ data",
            "tool\u202fresult",
            "tool\u2003result",
            "search \n docs",
        ],
    )
    def test_removes_a_bracket_naming_an_internal_tag_or_tool(self, name: str):
        """
        GIVEN a bracket whose whole content is a name the model writes as a fake citation
        WHEN the citations are removed
        THEN the bracket goes with the blank before it, whatever its case and separators
        """
        assert remove_citations(f"The result is high [{name}].", SOURCES) == "The result is high."

    @pytest.mark.parametrize(
        "text",
        [
            "The entry [a_ij] of the matrix.",
            "The order [A, C, B] is kept.",
            "A placeholder [TODO] stays.",
            "The quartiles [Q1-Q3] stay.",
            "The range [11.54, 14.19] stays.",
            "The method [BeCoMe] stays.",
            "A name [project_data_extra] that only begins like one stays.",
            "A bracket [project] or [result] or [search] alone stays.",
            "Words around [the project data] stay.",
            "Two names in one bracket [project_data, tool_result] stay.",
            "A numbered name [project_data 1] is not removed as a name.",
        ],
    )
    def test_keeps_a_bracket_that_only_resembles_an_internal_name(self, text: str):
        """
        GIVEN a text with a bracketed formula, list, placeholder or word that is not one of
              the fixed internal names
        WHEN the citations are removed
        THEN the text is unchanged
        """
        assert remove_citations(text, SOURCES) == text

    @pytest.mark.parametrize(
        "text",
        [
            "See [docs](https://docs.example.com/x) for more",
            "See [data](https://x/y) for more",
            "See [Source](https://x/y) for more",
            "See [project_data](https://x/y) for more",
            "See [Project Data](https://x/y) for more",
            "See [sources]( https://x/y) and [docs](unclosed",
            "[docs](u)",
            "[docs]()",
            "First\n[docs](u) second",
            "A name link [docs](u), twice [data](v).",
        ],
    )
    def test_keeps_a_name_that_is_the_text_of_a_markdown_link(self, text: str):
        """
        GIVEN a bracket that is an internal name and is immediately followed by a parenthesis
        WHEN the citations are removed
        THEN the bracket stays in the text with its link, whatever the link holds
        """
        assert remove_citations(text, SOURCES) == text

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("See [docs] (https://x/y) for more", "See (https://x/y) for more"),
            ("See [docs]\n(https://x/y)", "See\n(https://x/y)"),
            ("See [docs]", "See"),
            ("See [docs]   ", "See   "),
            ("See [docs], then [data].", "See, then."),
            ("See [docs][data](u)", "See[data](u)"),
            ("See [docs][1](u) now", "See now"),
            ("See [1](u)[docs](v)", "See[docs](v)"),
            ("See [[docs]x] and [[docs]data](u)", "See [x] and [data](u)"),
            ("[docs]", ""),
        ],
    )
    def test_removes_a_name_that_is_not_directly_followed_by_a_parenthesis(
        self, text: str, expected: str
    ):
        """
        GIVEN an internal name followed by a blank, a bracket, other text or the end
        WHEN the citations are removed
        THEN it goes as before, and a numbered citation still takes its link target with it
        """
        assert remove_citations(text, SOURCES) == expected

    def test_removes_the_tags_a_recorded_answer_cites(self):
        """
        GIVEN answers recorded from an evaluation run, which cite [project_data] and [1]
        WHEN the citations are removed
        THEN each reads as the same text without them
        """
        assert remove_citations(_RECORDED_EN, {1}) == _RECORDED_EN_CLEAN
        assert remove_citations(_RECORDED_CS, {1}) == _RECORDED_CS_CLEAN

    @pytest.mark.parametrize(
        "text",
        [
            "The value lies in [0, 1].",
            "A Likert scale [1, 5] is used.",
            "The fuzzy number [6, 8, 11] is triangular.",
            "The scale is [0, 100].",
            "A pair [1, 5] stays.",
            "A crisp number [5, 5, 5] or [0, 0, 0] or [0, 0] stays.",
        ],
    )
    def test_keeps_numbers_in_brackets_that_are_not_all_sources(self, text: str):
        """
        GIVEN three registered sources and a bracket of several numbers, one not a source
        WHEN the citations are removed
        THEN the bracket stays
        """
        assert remove_citations(text, SOURCES) == text

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("See [2].", "See."),
            ("See [1, 2].", "See."),
            ("See [1, 2, 3].", "See."),
            ("See [1-3].", "See."),
            ("See [source 2] and \u30103\u3011.", "See and."),
            ("See [4].", "See [4]."),
            ("See [7].", "See [7]."),
            ("See [1, 5].", "See [1, 5]."),
            ("See [source 9] and \u301015\u3011.", "See [source 9] and \u301015\u3011."),
        ],
    )
    def test_a_bracket_of_numbers_goes_only_when_every_number_is_a_source(
        self, text: str, expected: str
    ):
        """
        GIVEN sources 1 to 3
        WHEN citations are removed
        THEN a bracket goes when each number in it is a source, one number or several, and
             stays when any number in it is not
        """
        assert remove_citations(text, SOURCES) == expected

    def test_a_range_goes_only_when_every_number_in_it_is_a_source(self):
        """
        GIVEN sources 1 and 3 and a range [1-3], whose middle number is not a source
        WHEN citations are removed
        THEN the range stays, and a range of two sources only goes
        """
        assert remove_citations("See [1-3].", {1, 3}) == "See [1-3]."
        assert remove_citations("See [1-3].", {1, 2, 3}) == "See."

    def test_a_turn_with_no_sources_keeps_every_number_bracket(self):
        """
        GIVEN a turn that registered no source
        WHEN citations are removed
        THEN a number in brackets stays, and an internal name still goes
        """
        text = "Value [1] and [2, 3] [project_data]."

        assert remove_citations(text, set()) == "Value [1] and [2, 3]."

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("[[1]2]", ""),
            ("[1[2]]", ""),
            ("[[1]1]", ""),
            ("[ [1] 2]", ""),
            ("a [[1](x) 2] b", "a b"),
            ("a [b [1] c] d", "a [b c] d"),
        ],
    )
    def test_nested_brackets_leave_no_citation(self, text: str, expected: str):
        """
        GIVEN a citation inside another bracket, which becomes a citation once the inner one
              is gone
        WHEN the citations are removed
        THEN neither is left
        """
        assert remove_citations(text, SOURCES) == expected

    @pytest.mark.parametrize("name", _TAG_SPELLINGS)
    @pytest.mark.parametrize("ending", ["].", ""], ids=["closed", "unclosed"])
    def test_removes_every_tag_name_of_the_prompt_closed_or_left_open(self, name: str, ending: str):
        """
        GIVEN a bracket naming a tag of the prompt, closed or left open at the end of the answer
        WHEN the citations are removed from the whole text and from the stream, in one piece and
             character by character
        THEN the bracket goes with the blank before it
        """
        text = f"The error is 5.68 [{name}{ending}"
        expected = "The error is 5.68" + ("." if ending else "")

        assert remove_citations(text, SOURCES) == expected
        assert _streamed(text, [text]) == expected
        assert _streamed(text, list(text)) == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("See [docs [data", "See"),
            ("[docs [data", ""),
            ("a [TODO [docs", "a [TODO"),
            ("a \u3010docs [data", "a"),
            ("a [project_data ", "a"),
            ("a [project_data\n", "a"),
            ("a [docs [1]", "a"),
            ("a [data [docs]", "a"),
            ("line\n  [docs", "line\n  "),
            ("A `code` span [docs", "A `code` span"),
            ("A stray ` sign.\n\nThen [docs", "A stray ` sign.\n\nThen"),
            ("`x\n[1]\n[docs", "`x\n\n"),
            ("a [1](`) [docs", "a"),
        ],
    )
    def test_removes_the_names_left_open_at_the_end_from_the_innermost_outwards(
        self, text: str, expected: str
    ):
        """
        GIVEN brackets that the end of the answer leaves open, the innermost ones naming an
              internal name, and code that closed or ended with its paragraph before them
        WHEN the citations are removed
        THEN each innermost name goes, with the blanks before it, until the bracket then
             innermost is none, and removing again changes nothing
        """
        assert remove_citations(text, SOURCES) == expected
        assert remove_citations(expected, SOURCES) == expected
        assert _streamed(text, list(text)) == expected

    @pytest.mark.parametrize(
        "text",
        [
            "The value [project_d",
            "A placeholder [TODO",
            "It says [project_data and more",
            "A number [1",
            "Read `opinions[data",
            "A span `x [project_data",
            "``two`` then ` [docs",
            "```\n[project_data",
            "An open fence:\n```python\n[docs\n\nmore [data",
            "[docs](u",
            "[data [TODO",
        ],
    )
    def test_keeps_anything_else_that_the_end_leaves_open(self, text: str):
        """
        GIVEN a bracket the end leaves open that is no exact internal name, or one inside a code
              span or a fenced block that the end cuts short
        WHEN the citations are removed from the whole text and from the stream
        THEN the text is unchanged
        """
        assert remove_citations(text, SOURCES) == text
        assert _streamed(text, list(text)) == text

    @pytest.mark.parametrize(
        "own",
        ["Why [project_data]?", "What is \u3010Project-Data\u3011", "[ PROJECT data ] it is"],
    )
    @pytest.mark.parametrize(
        "text",
        [
            "It is [project_data].",
            "It is [Project Data] here",
            "It is [project_data",
            "It is \u3010project_data",
        ],
    )
    def test_keeps_a_name_that_the_persons_own_words_hold(self, own: str, text: str):
        """
        GIVEN own words that hold a bracketed internal name, in either kind of bracket, any case
              and any separators
        WHEN the citations are removed from an answer that holds it, closed or left open
        THEN the answer is unchanged, whole or streamed
        """
        assert remove_citations(text, SOURCES, own_texts=[own]) == text
        assert _streamed(text, list(text), (own,)) == text

    def test_own_words_keep_neither_another_name_nor_a_number(self):
        """
        GIVEN own words that hold [project_data] and [1], and a name outside any bracket
        WHEN the citations are removed from an answer with another name and with [1]
        THEN both go
        """
        own = ["[project_data] [1] and the docs"]

        assert remove_citations("It is [docs] [1].", SOURCES, own_texts=own) == "It is."
        assert remove_citations("It is [docs", SOURCES, own_texts=own) == "It is"

    @pytest.mark.parametrize("own_texts", _OWN_TEXTS, ids=["no-own-words", "own-words"])
    @pytest.mark.parametrize("text", _ANSWERS)
    def test_removing_again_changes_nothing(self, text: str, own_texts: tuple[str, ...]):
        """
        GIVEN the result of removing the citations from an answer
        WHEN they are removed again
        THEN the text is the same
        """
        once = remove_citations(text, SOURCES, own_texts=own_texts)

        assert remove_citations(once, SOURCES, own_texts=own_texts) == once

    def test_random_texts_are_stable_and_independent_of_how_they_are_cut(self):
        """
        GIVEN random texts made of brackets, digits, blanks and link parentheses, each cut
              in random places
        WHEN they are fed to the stream filter
        THEN the pieces join to what the whole text gives, which removing again leaves alone
        """
        rng = random.Random(7)
        alphabet = [
            *["[", "]", "\u3010", "\u3011", "1", "2", "7", " ", ",", "-", "(", ")", "x", "\n"],
            *["docs", "data", "project_data", "\u00a0", "`", "``", "```", "\n\n", "is", "="],
            *["[docs", "[data", "\u3010earlier_answer", "\n[1]\n"],
        ]
        for _ in range(12000):
            text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24)))
            own_texts = rng.choice(_OWN_TEXTS)
            whole = remove_citations(text, SOURCES, own_texts=own_texts)
            assert remove_citations(whole, SOURCES, own_texts=own_texts) == whole, text
            cuts = sorted(rng.randint(0, len(text)) for _ in range(rng.randint(0, 4)))
            pieces = [text[a:b] for a, b in zip([0, *cuts], [*cuts, len(text)], strict=True)]
            assert _streamed(text, pieces, own_texts) == whole, (text, pieces)


class TestCitedNumbers:
    """The numbers an answer cites are read as the citation check reads them."""

    def test_lists_every_number_named_with_ranges_expanded(self):
        """
        GIVEN an answer citing 1, a range of 3 to 4 and a labelled 7
        WHEN the cited numbers are listed
        THEN the set holds 1, 3, 4 and 7
        """
        assert cited_numbers("a [1] b [3-4] c [Source 7] d [1.5]") == {1, 3, 4, 7}


class TestCitationStreamFilter:
    """The pieces let out join to the cleaned answer and are never revised."""

    @staticmethod
    def _assert_exact(answer: str, pieces: list[str], own_texts: tuple[str, ...] = ()) -> None:
        expected = remove_citations(answer, SOURCES, own_texts=own_texts)
        stream = CitationStreamFilter(SOURCES, own_texts=own_texts)
        joined = ""
        for piece in pieces:
            joined += stream.feed(piece)
            # What is let out is the start of the final text, so nothing is ever taken back.
            assert expected.startswith(joined), (pieces, joined)
        joined += stream.finish()
        assert joined == expected, pieces

    @pytest.mark.parametrize("own_texts", _OWN_TEXTS, ids=["no-own-words", "own-words"])
    @pytest.mark.parametrize("answer", _ANSWERS)
    def test_every_split_in_two_adds_up_to_the_cleaned_answer(
        self, answer: str, own_texts: tuple[str, ...]
    ):
        """
        GIVEN an answer and every index at which it can be cut in two
        WHEN the two pieces are fed through the filter
        THEN the text let out is at every moment the start of the cleaned answer, and joins
             to it
        """
        for index in range(len(answer) + 1):
            self._assert_exact(answer, [answer[:index], answer[index:]], own_texts)

    @pytest.mark.parametrize("own_texts", _OWN_TEXTS, ids=["no-own-words", "own-words"])
    @pytest.mark.parametrize("answer", _ANSWERS)
    def test_one_character_pieces_add_up_to_the_cleaned_answer(
        self, answer: str, own_texts: tuple[str, ...]
    ):
        """
        GIVEN an answer arriving one character at a time
        WHEN it is fed through the filter
        THEN the text let out joins to the cleaned answer
        """
        self._assert_exact(answer, list(answer), own_texts)

    @pytest.mark.parametrize(
        ("answer", "clean"),
        [(_RECORDED_EN, _RECORDED_EN_CLEAN), (_RECORDED_CS, _RECORDED_CS_CLEAN)],
    )
    def test_a_recorded_answer_cut_anywhere_joins_to_the_cleaned_answer(
        self, answer: str, clean: str
    ):
        """
        GIVEN an answer recorded from an evaluation run, which cites [project_data] and [1]
        WHEN it is cut in two at every index, and again fed one character at a time
        THEN the text let out is always the start of the cleaned answer and joins to it
        """
        for index in range(len(answer) + 1):
            self._assert_exact(answer, [answer[:index], answer[index:]])
        self._assert_exact(answer, list(answer))
        assert remove_citations(answer, SOURCES) == clean

    @pytest.mark.parametrize(
        ("answer", "clean"),
        [
            ("Value [4] stays and [2] goes.", "Value [4] stays and goes."),
            ("A set [1, 2, 3] goes and [1, 5] stays.", "A set goes and [1, 5] stays."),
            ("A value [1] [project_data] [4].", "A value [4]."),
        ],
    )
    def test_a_number_that_names_no_source_stays_however_the_answer_is_cut(
        self, answer: str, clean: str
    ):
        """
        GIVEN an answer with a number in brackets that is no source of the turn
        WHEN it is fed one character at a time, and cut in two at every index
        THEN the pieces join to the cleaned answer, which keeps that bracket
        """
        self._assert_exact(answer, list(answer))
        for index in range(len(answer) + 1):
            self._assert_exact(answer, [answer[:index], answer[index:]])
        assert remove_citations(answer, SOURCES) == clean

    def test_a_closed_name_is_held_back_until_the_next_character_decides_it(self):
        """
        GIVEN a stream that has just read an internal name in brackets
        WHEN a parenthesis arrives, and in another run any other character, or the end
        THEN only the text before its blank is let out first; a parenthesis then lets the
             bracket out with its link, anything else or the end removes it
        """
        link = CitationStreamFilter(SOURCES)
        assert link.feed("See [docs]") == "See"
        assert link.feed("(") == " [docs]("
        assert link.feed("u)") + link.finish() == "u)"

        gone = CitationStreamFilter(SOURCES)
        assert gone.feed("See [docs]") == "See"
        assert gone.feed(" x") + gone.finish() == " x"

        end = CitationStreamFilter(SOURCES)
        assert end.feed("See [docs]") == "See"
        assert end.finish() == ""

    @pytest.mark.parametrize("own_texts", _OWN_TEXTS, ids=["no-own-words", "own-words"])
    @pytest.mark.parametrize("answer", _ANSWERS)
    def test_every_split_in_three_adds_up_to_the_cleaned_answer(
        self, answer: str, own_texts: tuple[str, ...]
    ):
        """
        GIVEN an answer cut in three at every pair of indices
        WHEN the pieces are fed through the filter
        THEN the text let out joins to the cleaned answer
        """
        for first in range(0, len(answer) + 1, 2):
            for second in range(first, len(answer) + 1, 3):
                pieces = [answer[:first], answer[first:second], answer[second:]]
                self._assert_exact(answer, pieces, own_texts)

    def test_a_citation_split_across_pieces_is_never_let_out(self):
        """
        GIVEN a citation with its link target arriving in four pieces
        WHEN they are fed one after another
        THEN nothing of the citation is let out, and the sentence ends clean
        """
        stream = CitationStreamFilter(SOURCES)

        shown = [
            stream.feed(piece) for piece in ("The midpoint [", "1", "](https://example.org/a)", ".")
        ]

        assert shown == ["The midpoint", "", "", "."]
        assert stream.finish() == ""

    def test_a_turn_with_no_source_keeps_a_number_bracket_and_drops_an_internal_tag(self):
        """
        GIVEN a filter with no source number, and a number bracket and an internal tag, each
              arriving in pieces
        WHEN the pieces are fed one after another
        THEN the number bracket is let out as written and the tag is dropped with its blank
        """
        stream = CitationStreamFilter(set())
        pieces = ("The midpoint [", "1", "]", " and [proj", "ect_data", "]", " end.")

        joined = "".join(stream.feed(piece) for piece in pieces) + stream.finish()

        assert joined == "The midpoint [1] and end."

    def test_a_bracket_naming_no_source_keeps_its_link_target_split_across_pieces(self):
        """
        GIVEN a filter with source 1 only and a bracket that names 9, followed by a link
              target, in five pieces
        WHEN the pieces are fed one after another
        THEN the bracket and its link target are let out whole, as written
        """
        stream = CitationStreamFilter({1})
        pieces = ("The midpoint [", "9", "](https://exam", "ple.org/a)", ".")

        joined = "".join(stream.feed(piece) for piece in pieces) + stream.finish()

        assert joined == "The midpoint [9](https://example.org/a)."

    @pytest.mark.parametrize(
        ("answer", "expected"),
        [
            ("[1] The midpoint is here.", "The midpoint is here."),
            ("[1]   The midpoint is here.", "The midpoint is here."),
            ("Intro.\n[1] The midpoint is here.", "Intro.\nThe midpoint is here."),
            ("  [1] The midpoint is here.", "  The midpoint is here."),
        ],
    )
    def test_the_words_after_a_citation_that_opens_a_line_keep_their_spaces(
        self, answer: str, expected: str
    ):
        """
        GIVEN a citation at the start of a line followed by several words
        WHEN the answer is fed in one piece, and again one character at a time
        THEN the blanks right after the citation go and the spaces between the words stay
        """
        one_shot = CitationStreamFilter(SOURCES)
        by_character = CitationStreamFilter(SOURCES)

        assert one_shot.feed(answer) + one_shot.finish() == expected
        assert "".join(by_character.feed(char) for char in answer) + by_character.finish() == (
            expected
        )

    def test_an_outer_bracket_holds_what_follows_until_it_is_closed(self):
        """
        GIVEN a bracket that opens, holds a citation and is not closed yet
        WHEN the pieces arrive
        THEN nothing after the outer bracket is let out until it closes, and then none of it
             is left
        """
        stream = CitationStreamFilter(SOURCES)

        shown = [stream.feed(piece) for piece in ("Hi [", "[1]", " 2", "]", " there")]

        assert shown == ["Hi", "", "", "", " there"]

    def test_a_full_width_bracket_inside_a_closed_group_holds_nothing_back(self):
        """
        GIVEN a full-width bracket that opens inside a square group and is closed by the
              square one
        WHEN the text after the group arrives
        THEN it is let out at once, as the full-width bracket is ordinary text by then
        """
        stream = CitationStreamFilter(SOURCES)
        text = f"[ {chr(0x3010)} 1] and the rest"

        assert stream.feed(text) == text

    @pytest.mark.parametrize(
        "pieces",
        [
            ["[1] "] * 400,
            [" [", "1", "]"] * 300,
            ["[ "] * 300 + ["1] "] * 300,
            ["["] * 2000 + ["]"] * 2000,
            ["a ["] * 2000 + ["]"] * 2000,
            ["["] * 2000 + [chr(0x3011)] * 2000 + ["]"] * 2000,
            ["[ " + "x" * 10] * 500 + ["]"] * 500,
        ],
    )
    def test_the_work_grows_with_the_text_not_with_the_square_of_it(self, monkeypatch, pieces):
        """
        GIVEN hundreds of pieces, each a citation or part of one, or a deep nest of brackets
              that stay in the text
        WHEN they are fed through the filter
        THEN the text handed to the citation reader adds up to no more than twice the text, as
             it would not if every closing bracket read all that is nested in it
        """
        text = "".join(pieces)
        handed: list[int] = []
        real = checks._cited_numbers
        monkeypatch.setattr(checks, "_cited_numbers", lambda c: handed.append(len(c)) or real(c))
        stream = CitationStreamFilter(SOURCES)

        joined = "".join(stream.feed(piece) for piece in pieces) + stream.finish()
        streamed = sum(handed)

        assert joined == remove_citations(text, SOURCES)
        assert streamed <= 2 * len(text)

    def test_a_long_run_of_blanks_arriving_in_pieces_costs_no_more_than_its_length(self):
        """
        GIVEN thousands of pieces of blanks, which are all held back until text follows, made
              once at a sixteenth of the run and once at its full length
        WHEN they are fed through the filter, each run fed at least three times and the
             shortest time kept
        THEN the blanks are let out once the text arrives, and the time grows in proportion to
             the length
        """

        def feed_in_pieces(blanks: str) -> str:
            stream = CitationStreamFilter(SOURCES)
            shown = [stream.feed(blanks[i : i + 16]) for i in range(0, len(blanks), 16)]
            shown.append(stream.feed("end"))
            return "".join(shown)

        assert feed_in_pieces(" " * 64000) == " " * 64000 + "end"
        assert_linear_time(lambda n: " " * n, 64000, feed_in_pieces)

    @pytest.mark.parametrize(
        ("opening", "piece", "size"),
        [
            ("`", "a ", 64000),
            ("`", "`a[1]` ", 64000),
            ("`", "`a\n\n", 64000),
            ("", "[docs ", 200000),
            ("", "[docs\n", 200000),
            ("", "[x ", 200000),
            ("", "\u3010data [", 200000),
            ("`", "\n\n[docs ", 200000),
        ],
    )
    def test_code_and_unclosed_brackets_are_read_in_time_that_grows_with_the_answer(
        self, opening: str, piece: str, size: int
    ):
        """
        GIVEN a backtick and a long text after it (code that never ends, many spans, paragraphs
              with a backtick that opens none), or many brackets that nothing closes, names that
              the end removes one by one and others that stay
        WHEN it is fed one character at a time
        THEN the time grows with the length of the answer
        """

        def feed_each(answer: str) -> str:
            stream = CitationStreamFilter(SOURCES)
            return "".join([*map(stream.feed, answer), stream.finish()])

        assert_linear_time(lambda n: opening + piece * (n // len(piece)), size, feed_each)

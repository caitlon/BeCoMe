"""How an assistant answer numbers its lists and titles, as the chat panel is expected to show them.

The panel renders an answer with react-markdown (micromark, CommonMark). It numbers an ordered
list itself, so the number an item is written with is never seen, except on the first item. The
number check must not take such a number for a quantity. This module reads the block structure of
an answer with markdown-it, which follows CommonMark as micromark does, and says which numbers at
the start of a line are list numbering or the number of a title. Where the two parsers differ it
follows rules that read the line as text, so that its number is checked, which costs at most a
warning.

The reader is not exact: in rare shapes the parsers still disagree on what counts as a list, and a
number can then be read as numbering where the panel shows text. Where they are known to end a list
in different places, no later list goes on from it. Two rules bound what such a shape can hide. An
item after the first is numbering only when its number is 1, equals the number the panel shows there
(the number of the list's first item plus the item's index) or repeats the item before it; the first
item is numbering only when its number is 1 or goes on from the last list at the same place. So the
only numbers the reader can skip wrongly are 1, a repeat, a number equal to its place in a list and
a number that continues a chain.

The entry is :func:`break_ranges`. :func:`inline_ranges` gives the paragraphs and headings of the
same reading, and :func:`literal_ranges` its blocks of code and HTML. :func:`definition_labels` and
:func:`may_read_otherwise` say where a reading of links is in doubt.
"""

import re
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from itertools import accumulate, pairwise
from typing import Literal, NamedTuple

from markdown_it import MarkdownIt
from markdown_it.rules_block import StateBlock, blockquote, html_block
from markdown_it.token import Token
from markdown_it.utils import EnvType

from api.assistant.agent.reference_characters import REFERENCE, decode_reference
from api.utils.invisible import strip_invisible

# The block structure of an answer, read as the chat panel reads it: CommonMark, as micromark
# (react-markdown) parses it, so that a number is list numbering exactly where the panel shows a
# list.
_MARKDOWN = MarkdownIt("commonmark")
# The same parser without the inline rule, which costs most of the parse and is needed for the few
# blocks that may carry a title number only (see :func:`_titles`).
_BLOCKS = MarkdownIt("commonmark").disable("inline")
# The most lines that the quotes of a text may look through, all together. markdown-it-py looks from
# a quote to the next blank line before it knows where the quote ends, so many short quotes with no
# blank line between them take time that grows with the square of their number. The count runs to that
# blank line too, also where a list or a heading ends the quote before it. The most in a stored answer
# is 14.
_QUOTE_LINES_LIMIT = 8_000


class _TooManyQuotesError(ValueError):
    """The quotes of a text look through more than ``_QUOTE_LINES_LIMIT`` lines."""


def _bounded_quote(state: StateBlock, line: int, end: int, silent: bool) -> bool:
    """Read a block quote as markdown-it does, unless the quotes of the text cost too much.

    The parameters and the result are those of a block rule. The token of the quote keeps in its
    ``meta`` how many columns the list items around it take before its marks, counted from the quote
    around those items.

    :raises _TooManyQuotesError: When this quote takes them over the limit.
    """
    if not silent and state.src.startswith(">", state.bMarks[line] + state.tShift[line]):
        seen = state.env.get("quote_lines", 0)
        for number in range(line, end):
            if state.isEmpty(number):
                break
            seen += 1
            if seen > _QUOTE_LINES_LIMIT:
                raise _TooManyQuotesError
        state.env["quote_lines"] = seen
    place, columns = len(state.tokens), state.blkIndent
    found = blockquote(state, line, end, silent)
    if found and not silent:
        state.tokens[place].meta["columns"] = columns
    return found


def _html_unless_text(state: StateBlock, line: int, end: int, silent: bool) -> bool:
    """Read a block of HTML as markdown-it does, but not a declaration that may be text.

    The parameters and the result are those of a block rule. Under ``declarations_are_text`` in the
    ``env`` of the parse (see :func:`_parsed_blocks`) a line that starts with a declaration in small
    letters opens no block, so it stays in the paragraph above.
    """
    if state.env.get("declarations_are_text") and _LOWER_DECLARATION.match(
        state.src, state.bMarks[line] + state.tShift[line]
    ):
        return False
    return html_block(state, line, end, silent)


_BLOCKS.block.ruler.at(
    "blockquote", _bounded_quote, {"alt": ["paragraph", "reference", "blockquote", "list"]}
)
_BLOCKS.block.ruler.at(
    "html_block", _html_unless_text, {"alt": ["paragraph", "reference", "blockquote"]}
)
# The longest block that is read for a title number, in characters. It bounds the time of the inline
# parse, which a block of unusual markup makes longest. A longer block has no title, so its number is
# checked, and so are the titles after it, until one numbered 1. The longest one in a stored answer
# has 685.
_TITLE_BLOCK_LIMIT = 4000
# ``strip_invisible`` has turned every ``\r`` into a line break before an answer reaches the panel,
# so a line ends at ``\r\n``, ``\r`` or ``\n`` here as it does for the panel.
_NEWLINE = re.compile(r"\r\n|\r|\n")
# A no-break space and the like, which CommonMark takes for no blank.
_OTHER_BLANK = re.compile(r"[^\S \t\r\n]")
_NEWLINE_KEPT = re.compile(r"(\r\n|\r|\n)")
# The panel hides a ``[n]:`` line from its parser (``neutraliseDefinitions`` in
# ``frontend/src/components/assistant/AssistantMarkdown.tsx``), and these are its patterns, with
# ``[0-9]`` for the ``\d`` of JavaScript, which matches no other digit.
_DEFINITION_PREFIX = re.compile(r"^(?:[ \t]*(?:>|[-*+]|[0-9]+[.)]))*[ \t]*")
_DEFINITION_LABEL = re.compile(r"\[[ \t]*[1-9][0-9]*[ \t]*\]:")
# What may be a link reference definition for either parser: a label at the start of a line, then an
# address, and after it nothing or what may open a title. Which of these are definitions the parsers
# do not agree on.
_DEFINITION = re.compile(
    _DEFINITION_PREFIX.pattern
    + r"\[((?:\\[\[\]\\]|[^\[\]]){1,999}+)\]:[ \t]*+(?:[\r\n]++[ \t>]*+)?"
    + r"(?:<(?:\\.|[^<>\r\n\\])*>|[^ \t\r\n]+)[ \t]*(?=[\r\n\"'(]|\Z)",
    re.MULTILINE,
)
# The lines the panel leaves as written: the opening of a fenced code block, and a line with four
# leading spaces or a tab (the ``FENCE`` and ``INDENTED_CODE`` of the same file).
_PANEL_FENCE = re.compile(r"^ {0,3}(`{3,}(?=[^`]*\Z)|~{3,})")
_INDENTED_CODE = re.compile(r"(?: {4}|\t)")
# What may stand in front of a list marker on its line (the indentation, the ``>`` of a block quote)
# and the two kinds of marker the CommonMark parser reads there: a bullet, and an ordered marker of
# one to nine digits. A marker ends at a space, a tab or the end of its line.
_BEFORE_MARKER = re.compile(r"[ \t>]*")
_BULLET_MARKER = re.compile(r"[-+*](?=[ \t]|\Z)")
_ORDERED_MARKER = re.compile(r"([0-9]{1,9})([.)])(?=[ \t]|\Z)")
# The number of a section below the first level, at the start of a heading: ``1.2``, ``1.2.`` or
# ``1.2.3``.
_SECTION_NUMBER = re.compile(r"([0-9]{1,2}(?:\.[0-9]{1,2}){1,2})\.?(?=[ \t]|\Z)")
# The text after it starts with a word that is no size, unit or currency, so that a value
# (``### 1.1 %``, ``## 1.1 million``) is no number of a section.
_QUANTITY_WORDS = (
    *("thousands?", "millions?", "billions?", "bn", "mn", "times", "percent", "pp"),
    *("tis", r"tis\u00edc\w{0,3}", "mil", "mio", "mln", r"mili[o\u00f3]n\w{0,3}"),
    *("mld", "mrd", r"miliard\w{0,3}", "kr\u00e1t", "procent[ao]?"),
    *("CZK", "K\u010d", "EUR", "USD", "GBP"),
)
_SECTION_TEXT = re.compile(
    r"[ \t*_\"'(\u201c\u201e\u00ab]*"
    rf"(?!(?i:{'|'.join(_QUANTITY_WORDS)})(?![^\W_]))[^\W\d_]"
)
_MARK_OR_INDENT = re.compile(
    rf" {{4}}| *(?:\t|>|{_BULLET_MARKER.pattern}|{_ORDERED_MARKER.pattern})"
)
_BLANKS_AFTER_MARKER = re.compile(r"[ \t]*")
_BLANK_OR_QUOTE = " \t>"
# A line that ends a paragraph without a blank line before it (after the quote marks, each behind
# up to three spaces; four spaces make it text of the paragraph): an ATX heading, a code fence, a
# thematic break.
_LEAD = r"(?: {0,3}>)* {0,3}"
_ENDS_PARAGRAPH = re.compile(
    rf"{_LEAD}(?:#{{1,6}}(?:[ \t]|\Z)|`{{3,}}|~{{3,}}"
    r"|(?:\*[ \t]*){3,}\Z|(?:-[ \t]*){3,}\Z|(?:_[ \t]*){3,}\Z)"
)
# The opening of a code fence, under the same rules.
_FENCE_LINE = re.compile(rf"{_LEAD}(?:`{{3,}}|~{{3,}})")
# An item with nothing after its marker: the whole line is quote marks, bullets and ordered markers
# (``1.``, ``- 2.``), not a line whose text ends in a number (``Read chapter 2.``).
_ONLY_MARKERS = re.compile(r"(?:[ \t]*(?:>|[-+*]|[0-9]{1,9}[.)]))+\Z")
# What a line starts with, once its quote and list marks are off, when a parser may take it for the
# start of an HTML block of any kind: ``<`` and a letter, ``/``, ``!`` or ``?``, but not an
# autolink that starts with a letter (``<https://a.example>``, ``<a@b.c>``), which is a paragraph
# for both parsers.
_AUTOLINK = (
    r"[A-Za-z][A-Za-z0-9+.-]{1,31}:[^\x00-\x20<>]*>"
    r"|[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*>"
)
# An address that starts with another character is no exception: ``<!a@b.c>`` is a declaration.
_HTML_START = re.compile(rf"<(?:[/!?]|(?!{_AUTOLINK})[A-Za-z])")
# The start of a declaration in small letters, and a line that starts with one after its quote and
# list marks.
_LOWER_DECLARATION = re.compile(r"<![a-z]")
_LOWER_DECLARATION_LINE = re.compile(
    rf"^[ \t>*+\-0-9.)]*{_LOWER_DECLARATION.pattern}", re.MULTILINE
)
# The blocks of HTML that end at a mark of their own: how each opens, and the mark. In a list item
# beside tabs and quotes the two parsers may still end one in different places. The mark of a CDATA
# block is the panel's: it reads the brackets in pairs, so ``]]]>`` ends none, though it does for
# markdown-it.
_LONG_HTML = tuple(
    (re.compile(opening, re.IGNORECASE), re.compile(mark, re.IGNORECASE))
    for opening, mark in (
        ("<!--", "-->"),
        (r"<\?", r"\?>"),
        (r"<!\[CDATA\[", r"(?<!\])(?:\]\])+>"),
        (r"<![a-z]", ">"),
        (r"<(?:script|pre|style|textarea)\b", "</(?:script|pre|style|textarea)>"),
    )
)
# A line with a quote mark four columns in, after a line of a quote: the quote again for
# markdown-it, and code for the panel when the quote has no paragraph open (it is empty, or the line
# is a heading, a thematic break or the end of a block).
_FAR_QUOTE = re.compile(
    r"^(?:[ \t>*+\-0-9.)]*>[ \t]*|(?:[ \t]*(?:[-*+]|[0-9]{1,9}[.)]))* {0,3}>[^\n]*)\n"
    r"((?: {0,3}>)*(?: {4}| {0,3}\t)[ \t]*>)",
    re.MULTILINE,
)
# A declaration four columns in, and a quote in a quote, see ``_has_misread_prefix``.
_FAR_DECLARATION = re.compile(r"(?:[ \t]*>)*(?: {4}| {0,3}\t)[ \t]*<!")
_NESTED_QUOTE = re.compile(r"[ \t*+\-0-9.)]*>[ \t*+\-0-9.)]*>")
# What a line starts with when the parsers measure its columns differently: a tab beside a space
# in the indentation; a quote mark behind four columns; a tab after three quote marks, whatever
# stands before them, with blanks or tabs between them; a tab after one to three spaces that
# follow a quote mark.
_MISREAD_PREFIX = re.compile(
    r"[ \t]*(?: \t|\t )|(?: {0,3}>)*(?: {4}|\t)[ \t]*>"
    r"|(?:[ \t]|[-*+]|[0-9]{1,9}[.)])*(?:>[ \t]*){3,}\t"
    r"|[ \t>]*>[ ]{1,3}\t[ \t]*>"
)
# A tab after three quote marks with list marks between them, which counts for HTML only.
_TAB_AFTER_QUOTES = re.compile(r"(?:(?:[-*+0-9.)]*[ \t])*>){3}[ \t*+\-0-9.)>]*\t")
_TAG_START = re.compile(r"<[A-Za-z/!?]")
# What follows the label of a definition: an address alone, or what may go on over the next lines
# (nothing yet, an address in angle brackets, an address and the start of a title).
_WHOLE_TARGET = re.compile(r"[ \t]*[^ \t<][^ \t]*[ \t]*\Z")
_OPEN_TARGET = re.compile(r"[ \t]*(?:\Z|<|[^ \t]+[ \t]+[\"'(])")
# The most characters of a line that a date with character references in it may take.
_DATE_LENGTH = 200
# A bracket that may open or close a label, once the escaped characters are read past.
_LABEL_BRACKET = re.compile(r"\\.|[\[\]]")
# A line that may close the label of a definition: what is left of the label, then the rest.
_LABEL_END = re.compile(r"((?:\\.|[^\\])*?)\]:(.*)", re.DOTALL)
_HEADING_PREFIX = re.compile(r"#{1,6}[ \t]*")


def with_plain_blanks(text: str) -> str:
    """Write another character for each blank that is none for the panel, one for each kind.

    :param text: A text.
    :return: One of the same length, whose only blanks are spaces, tabs and line breaks.
    """
    return _OTHER_BLANK.sub(lambda found: chr(0xF0000 + ord(found[0])), text)


def _escape_definition(line: str, bracket: str) -> str:
    """Escape the opening bracket of a ``[n]:`` line, as the chat panel does.

    :param line: One line of the answer.
    :param bracket: What to write for the bracket.
    :return: The line, with ``bracket`` for the first one of a numeric reference definition
        behind its quote and list markers; any other line unchanged.
    """
    rest = _DEFINITION_PREFIX.sub("", line, count=1)
    if not _DEFINITION_LABEL.match(rest):
        return line
    return f"{line[: len(line) - len(rest)]}{bracket}{rest[1:]}"


def _neutralise_definitions(text: str, bracket: str = "\\[") -> str:
    """Hide the ``[n]:`` lines of a text from the parser, as the chat panel does.

    The panel escapes the bracket of a numeric reference definition, so that the line is text and
    shows as written (it would otherwise be swallowed as a definition, and with it the item or
    paragraph it starts). This is ``neutraliseDefinitions`` in
    ``frontend/src/components/assistant/AssistantMarkdown.tsx``, port for port: a line inside a
    top-level fenced code block, a line that opens or closes one, and a line with four leading
    spaces or a tab are left as written, so a definition there is one for the parser here as it
    is for the panel's. Nothing before a bracket it escapes changes, so the positions of the
    markers are the answer's.

    :param text: The answer, with the invisible characters already removed.
    :param bracket: What to write for such a bracket; one character keeps every position.
    :return: The text the panel's parser reads.
    """
    pieces = _NEWLINE_KEPT.split(text)
    fence: str | None = None
    for index in range(0, len(pieces), 2):
        line = pieces[index]
        found = _PANEL_FENCE.match(line)
        run = found[1] if found else None
        if fence:
            if line.strip() == run and len(run) >= len(fence) and run.startswith(fence[0]):
                fence = None
            continue
        if run:
            fence = run
        elif not _INDENTED_CODE.match(line):
            pieces[index] = _escape_definition(line, bracket)
    return "".join(pieces)


@dataclass(frozen=True)
class _ListItem:
    """One item of a list, as the parser reads it.

    :ivar ordered: Whether the list is ordered (``1.``) and not a bullet list.
    :ivar mark: The closing mark of an ordered item, ``.`` or ``)``; the bullet of any other.
    :ivar digits: The number of an ordered item as written; empty for a bullet.
    :ivar numbering: Whether the chat panel shows an ordered item's marker as list numbering
        (see :class:`_ListReader`).
    """

    ordered: bool
    mark: str
    digits: str
    numbering: bool


@dataclass
class _OpenList:
    """A list the parser has opened and not yet closed.

    :ivar ordered: Whether the list is ordered.
    :ivar chain: The place of the list in the chain of its numbering: the number of block quotes
        around it and of list items around it.
    :ivar start: The number its first item is written with.
    :ivar items: How many items it has had.
    :ivar previous: The number the last item is written with.
    :ivar numbering: Whether its first item's marker is numbering.
    :ivar dated: Whether a dotted date starts at its first item's marker.
    :ivar text: Whether the panel shows the list as text, not as a list (see
        :func:`_interrupting_lines`).
    :ivar markup: The closing mark of an ordered list, ``.`` or ``)``.
    :ivar span: The lines the list covers, as the parser has it (the last one excluded).
    """

    ordered: bool
    chain: tuple[int, int]
    start: int = 0
    items: int = 0
    previous: int = 0
    numbering: bool = False
    dated: bool = False
    text: bool = False
    markup: str = ""
    span: tuple[int, int] = (0, 0)


_CONTAINERS = ("blockquote_open", "ordered_list_open", "bullet_list_open", "list_item_open")


def _run_from(lines: list[str], number: int) -> range:
    """Find the lines that a paragraph which starts on one runs on over.

    A paragraph ends at a blank line, and at a line that starts a block which interrupts one: a
    heading with ``#``, a code fence, a thematic break. A fence the panel opens here has no
    parser to end it at the end of an item, as markdown-it ends it, so it runs to the end of the
    answer.

    :param lines: The lines of the answer.
    :param number: The line to start from.
    :return: The line numbers from ``number`` up to the last line before the end of the paragraph,
        or to the last line of the answer when a code fence ends it.
    """
    end = number + 1
    while (
        end < len(lines)
        and lines[end].strip(_BLANK_OR_QUOTE)
        and not _ENDS_PARAGRAPH.match(lines[end])
    ):
        end += 1
    if end < len(lines) and _FENCE_LINE.match(lines[end]):
        end = len(lines)
    return range(number, end)


def _covering(tokens: list[Token]) -> dict[int, tuple[str, int]]:
    """Find, for each line a leaf block covers, the type and the nesting level of the block.

    :param tokens: The block tokens of the answer (see :func:`_ordered_markers`).
    :return: The ``(token type, level)`` of the paragraph, heading, code, fence, rule or HTML
        block on each line; a line no block covers is a link reference definition (the parser
        keeps no token for it) or the marker line of an empty item.
    """
    covering: dict[int, tuple[str, int]] = {}
    for token in tokens:
        if (
            token.map
            and token.nesting >= 0
            and token.type not in _CONTAINERS
            and token.type != "inline"
        ):
            for number in range(token.map[0], token.map[1]):
                covering[number] = (token.type, token.level)
    return covering


class _Page:
    """The lines of an answer with what stands on them, each looked up in one step.

    :ivar lines: The lines.
    :ivar covering: The lines a leaf block covers (see :func:`_covering`).
    :ivar above: For each line, and for the end of the answer, the nearest line above it that holds
        something: text, or a block. A line that no block covers and that holds only blanks and
        quote marks is passed over, so a definition or the marker of an empty item is such a line.
        It is -1 when there is none.
    :ivar in_definition: For each line that no block covers, whether it is one of a link reference
        definition. A definition runs over several lines when its destination or its title sits on
        the next one (``[a]:`` and ``b``), so the first line of the run of such lines decides, which
        is the one that starts with a bracket. A blank line, an item with nothing in it or a block
        ends the run above.
    """

    def __init__(self, lines: list[str], covering: dict[int, tuple[str, int]]) -> None:
        self.lines = lines
        self.covering = covering
        self.above = [-1]
        self.in_definition: list[bool] = []
        texts = [_DEFINITION_PREFIX.sub("", line) for line in lines]
        blanks = [not line.strip(_BLANK_OR_QUOTE) for line in lines]
        for number, text in enumerate(texts):
            held = number in covering or not blanks[number]
            self.above.append(number if held else self.above[-1])
            goes_on = number > 0 and number - 1 not in covering and texts[number - 1]
            self.in_definition.append(self.in_definition[-1] if goes_on else text.startswith("["))
        self._blanks = [0, *accumulate(blanks)]
        self._brackets = [0, *accumulate(text.startswith("[") for text in texts)]

    def only_one_kind(self, start: int, stop: int) -> bool:
        """Tell whether the lines between two lists are all blank, or all definitions.

        :param start: The first line after the end of one list.
        :param stop: The line the next list starts on.
        :return: True for blank lines alone or definitions alone, which the panel lets a list go on
            across; a definition followed by a blank line ends the list for it.
        """
        blanks = self._blanks[stop] - self._blanks[start]
        brackets = self._brackets[stop] - self._brackets[start]
        return blanks == stop - start or (blanks == 0 and brackets == stop - start)


def _misread_runs(lines: list[str]) -> set[int]:
    """Find the lines from one whose prefix the parsers measure differently to the end of its run.

    :param lines: The lines of the answer.
    :return: The lines (from 0) of each such line and the lines under it up to the next blank one.
    """
    joined: set[int] = set()
    for number, line in enumerate(lines):
        if number not in joined and _MISREAD_PREFIX.match(line):
            joined.update(_run_from(lines, number))
    return joined


def _container_ends(tokens: list[Token]) -> dict[int, int]:
    """Find where the quotes and items of the answer end.

    :param tokens: The block tokens of the answer (see :func:`_ordered_markers`).
    :return: For each line a quote or an item ends before, the deepest level of those that end
        there.
    """
    ends: dict[int, int] = {}
    for token in tokens:
        if token.map and token.type in ("list_item_open", "blockquote_open"):
            ends[token.map[1]] = max(token.level, ends.get(token.map[1], -1))
    return ends


def _closes_definition(
    token: Token,
    number: int,
    page: _Page,
    ends: dict[int, int],
) -> bool:
    """Tell whether a paragraph or setext heading comes right under a definition that ends a quote.

    :param token: The first token of the block.
    :param number: The line the block starts on.
    :param page: The lines of the answer (see :class:`_Page`).
    :param ends: The lines the containers end before (see :func:`_container_ends`).
    :return: Whether the block under the line above is read as the text of the container above.
    """
    paragraph = token.type == "paragraph_open" or (
        token.type == "heading_open" and token.markup in "=-"
    )
    return paragraph and ends.get(number, -1) >= token.level and page.in_definition[number - 1]


def _joins_above(
    token: Token, number: int, page: _Page, ends: dict[int, int]
) -> Literal["paragraph", "rest"] | None:
    """Tell whether the panel shows the block on a line as the text of a paragraph above.

    :param token: The first token of the block.
    :param number: The line the block starts on.
    :param page: The lines of the answer (see :class:`_Page`).
    :param ends: The lines the containers end before (see :func:`_container_ends`).
    :return: ``paragraph`` when the lines up to the end of the paragraph are that text, ``rest``
        when all the lines after are to be read as text, or None when the block starts a block of
        its own.
    """
    above = page.covering.get(number - 1)
    if above is None:
        if token.type == "code_block":
            return "paragraph"
        # The panel goes on with the item or the quote, over blank lines and indented lines, for as
        # far as the answer goes on, so nothing after it is read.
        return "rest" if _closes_definition(token, number, page, ends) else None
    under_paragraph = (
        token.type in ("paragraph_open", "code_block")
        and above[0] == "paragraph_open"
        and above[1] > token.level
    )
    return "paragraph" if under_paragraph else None


def _joined_lines(tokens: list[Token], page: _Page) -> set[int]:
    """Find the lines the panel shows as the continuation of a paragraph that the parser ends.

    CommonMark lets a paragraph run on over lazy lines, and the panel's parser does it in two
    places where markdown-it starts a block instead: a line indented by four spaces or a tab
    right after a link reference definition (it is no code there), a paragraph right under a
    definition that ends a quote or an item, and a paragraph or an indented line right under a
    paragraph held in a quote or an item (the quote ends at an indented line here). A line that
    opens a container (``- B`` under the nested list of ``- A``) continues nothing. The lines
    after such a line, up to the next blank one, are part of the same paragraph, so no
    list item or title that starts on them is one. A line whose prefix the parsers measure
    differently is left to the text as well, with the lines after it: indentation that mixes tabs
    and spaces, and a quote marker after four columns of indentation or a tab, which markdown-it
    takes for the continuation of a quote and micromark for code.

    :param tokens: The block tokens of the answer (see :func:`_ordered_markers`).
    :param page: The lines of the answer (see :class:`_Page`).
    :return: The lines (from 0) that are text of an earlier paragraph, or that no list item or
        title may start on.
    """
    joined = _misread_runs(page.lines)
    ends = _container_ends(tokens)
    starts, _held = _container_maps(tokens)
    for token in tokens:
        number = token.map[0] if token.map else 0
        if number < 1 or number in starts or not page.lines[number - 1].strip(_BLANK_OR_QUOTE):
            continue
        found = _joins_above(token, number, page, ends)
        if found == "rest":
            joined.update(range(number, len(page.lines)))
            break
        # A line that is joined already has the rest of its paragraph joined with it.
        if found and number not in joined:
            joined.update(_run_from(page.lines, number))
    return joined


def _container_maps(tokens: list[Token]) -> tuple[dict[int, int], dict[int, int]]:
    """Find where the containers of the answer start, and how deep they hold each line.

    :param tokens: The block tokens of the answer (see :func:`_ordered_markers`).
    :return: The level of the first container on each line it starts on; and the number of
        containers (a quote or an item) that hold each line, as a level above the deepest.
    """
    first_container: dict[int, int] = {}
    held: dict[int, int] = {}
    for token in tokens:
        if not token.map:
            continue
        if token.type in ("blockquote_open", "list_item_open"):
            for number in range(token.map[0], token.map[1]):
                held[number] = token.level + 1
        if token.type in _CONTAINERS:
            first_container.setdefault(token.map[0], token.level)
    return first_container, held


def _interrupts(
    number: int,
    level: int,
    page: _Page,
    held: dict[int, int],
) -> bool:
    """Tell whether a container that starts on a line interrupts what stands above it.

    :param number: The line the container starts on.
    :param level: Its level.
    :param page: The lines of the answer (see :class:`_Page`).
    :param held: How deep the containers hold each line (see :func:`_container_maps`).
    :return: Whether the line is an interruption in the sense of :func:`_interrupting_lines`.
    """
    previous = page.above[number]
    if previous < 0:
        return False
    kind = page.covering.get(previous)
    if kind is None:
        return (
            previous == number - 1
            and held.get(previous, 0) == level
            and page.in_definition[previous]
        )
    if kind[0] == "code_block":
        return kind[1] == level
    return previous == number - 1 and kind[0] == "paragraph_open" and kind[1] == level


def _interrupting_lines(tokens: list[Token], page: _Page) -> set[int]:
    """Find the lines on which a new container starts where the panel cannot start a list item.

    The panel's parser (micromark) refuses some list items that the parser used here (markdown-it)
    accepts, and every refusal would be a number read as numbering that the panel shows as text.
    Both follow CommonMark: an ordered item that does not start at 1, and an item with nothing
    after its marker, cannot interrupt a paragraph. They differ in how long a line is an
    interruption. In micromark it holds for the whole line, so it covers an item nested in the
    first one (``text`` then ``- 2. x``), while markdown-it asks only of the first item. And it
    holds after indented code, even with blank lines between, and after a link reference
    definition, where markdown-it sees a line that interrupts nothing.

    A line is an interruption when the first container on it (a quote, a list or an item) is a
    sibling of the paragraph that ends just before it, so that no open container closes (``1. a``
    then ``2) b`` closes the first item, and the new list is not an interruption), or when the
    nearest line before it that is not blank is a definition or the last line of an indented code
    block at the same level. A definition shows in the tokens as a line no block covers, and starts
    with a bracket; an empty item is a line no block covers either, and interrupts nothing.

    :param tokens: The block tokens of the answer (see :func:`_ordered_markers`).
    :param page: The lines of the answer (see :class:`_Page`).
    :return: The lines (from 0) on which the container construct rules for an interruption apply.
    """
    first_container, held = _container_maps(tokens)
    return {
        number
        for number, level in first_container.items()
        if _interrupts(number, level, page, held)
    }


def _brackets(text: str) -> list[str]:
    """List the square brackets of a text that no backslash escapes, in order."""
    return [found for found in _LABEL_BRACKET.findall(text) if len(found) == 1]


def _lines_after_code(lines: list[str], cut: set[int]) -> set[int]:
    """Find the lines that follow an indented line which only the panel may read as code.

    :param lines: The lines of the answer.
    :param cut: The lines the panel shows as text (see :func:`_joined_lines`).
    :return: The first line that is not blank after each run of ``cut`` that ends in such a line. An
        item that is empty or does not start at 1 cannot start there, as after any code.
    """
    after: set[int] = set()
    following = 0
    for number in sorted(cut):
        ends = number + 1 not in cut and number + 1 > following
        if ends and _is_far_in(lines[number]):
            following = number + 1
            while following < len(lines) and not lines[following].strip(_BLANK_OR_QUOTE):
                following += 1
            after.add(following)
    return after


def _refused(item: Token, line: int, lines: list[str], interrupting: set[int]) -> bool:
    """Tell whether the panel cannot start a list with the item that starts on a line.

    :param item: The first item of the list, as the parser reads it.
    :param line: The line the list starts on.
    :param lines: The lines of the answer.
    :param interrupting: The lines on which an item cannot start (see :func:`_interrupting_lines`).
    :return: True for an item on such a line that is empty or does not start at 1.
    """
    empty = bool(_ONLY_MARKERS.match(lines[line].rstrip()))
    return line in interrupting and (empty or item.info != "1")


class _ListReader:
    """The state of one pass over the block tokens of an answer, read for its list items.

    The panel numbers the items of an ordered list itself, from the number its first item is
    written with, so the number an item is written with is never shown, except the first. A later
    item is numbering when its number is 1, or equals the number the panel shows there (the
    list's first number plus the item's index), or repeats the number of the item before it; any
    other number (``42.`` as the third item) is checked, so that a number the panel never shows
    as a count can only be skipped where it equals its place. The first item of an ordered list
    has a number (``1.``, ``3.``) the panel shows, and it is numbering when the number is 1, or
    equals or follows the last number of an earlier list in the same chain that was numbering
    (the numbering of a list that goes on after a paragraph or a nested list: a list that opens
    at 3 after two items is the third item); any other opening number (a year, a total, a list
    that opens at 0, 3 or 5 by itself) is data and is checked, and the list it opens does not
    advance the chain, so that a number the check reports never makes the next one numbering. A
    chain is one place in the nesting: the number of block quotes around a list and the number of
    list items around it; ``.`` and ``)`` lists share one. The last number of a list the panel
    shows is its first number plus its items less one.

    So a number is skipped only where it is 1, continues a chain, repeats the number before it, or
    is its place counted from the first number of its list, and that first number is itself checked
    unless it is 1 or continues a chain: a list that opens at 2024 has its 2024 checked, and the
    2025 and 2026 after it, which the panel shows as its second and third items, are skipped.

    A list that a joined line follows sets no count, because the panel may read items in the lines
    after it that the parser used here takes for text. Nor does a list go on from an earlier one
    when a line in or after that one may be of a definition that goes on over the next lines: the
    two parsers may then end the earlier list in different places, so the first number of the later
    one is checked unless it is 1.

    A list that is followed by a list with the same closing mark, with only blank lines or only
    link reference definitions between them, is one list for the panel when the second starts
    with an item the panel can start there, and two for markdown-it. They are joined, so that the
    items of the second are later items of the first. A definition joins them only under a
    paragraph or another definition, which it cannot interrupt; under a heading, a fence or code,
    and after a blank line, it ends the first list.

    An item that cannot start where the panel reads it, as :func:`_interrupting_lines` says, is text
    there: the list it opens is no list, and nothing on its line after it is one either. The list
    right after such a list is held to the same rule when the first has an indented line, which may
    be code for the panel, and an item that is empty or does not start at 1 cannot start after code.
    The text of a refused item is a paragraph, which the lines under it join up to the next blank
    line, and what the parser puts in the refused list's items after that is text too, so no item or
    title that starts on one of those lines is read either (the panel shows them as text of that
    paragraph, which the parser used here does not know). More numbers are read as text than the
    panel shows in a few odd shapes, and that is the safe way to be wrong.

    A list whose first marker starts a dotted date (``1. 5. 2027``) is left whole for the date step
    and sets no count.

    :ivar items: The items that start on each line, left to right.
    :ivar cut: The lines the panel shows as text.
    """

    def __init__(self, tokens: list[Token], lines: list[str], date: re.Pattern[str]) -> None:
        self.tokens = tokens
        self.lines = lines
        self.date = date
        self.covering = _covering(tokens)
        self.page = _Page(lines, self.covering)
        self.interrupting = _interrupting_lines(tokens, self.page)
        self.cut = _joined_lines(tokens, self.page)
        self.interrupting |= _lines_after_code(lines, self.cut)
        self.items: defaultdict[int, list[_ListItem]] = defaultdict(list)
        self.lists: list[_OpenList] = []
        # How many lines before each are indented far.
        self.far_in = [0, *accumulate(map(_is_far_in, lines))]
        # By chain, the last number of its last numbering list and the line that list starts on.
        self.shown: dict[tuple[int, int], tuple[int, int]] = {}
        self.read_to = 0
        self.last_cut = -1  # The last line before ``read_to`` that is in doubt.
        self.in_label = False  # Whether a label may be open at the end of the line before it.
        self.quotes = self.depth = 0
        self.closed: tuple[int, _OpenList] | None = None
        self.per_line = Counter(t.map[0] for t in tokens if t.type == "list_item_open" and t.map)
        self.seen: Counter[int] = Counter()
        self.fences = sorted(t.map[0] for t in tokens if t.type == "fence" and t.map)
        self.runs: set[int] = set()

    def read(self) -> tuple[dict[int, list[_ListItem]], set[int]]:
        """Read every token.

        :return: The items by line, and the lines shown as text.
        """
        for index, token in enumerate(self.tokens):
            self._token(index, token)
        return self.items, self.cut

    def _token(self, index: int, token: Token) -> None:
        kind = token.type
        if kind == "blockquote_open":
            self.quotes += 1
        elif kind == "blockquote_close":
            self.quotes -= 1
        elif kind in ("ordered_list_open", "bullet_list_open"):
            self._open_list(index, token)
        elif kind in ("ordered_list_close", "bullet_list_close"):
            self._close_list(index)
        elif kind == "list_item_open":
            self._open_item(token)
        elif kind == "list_item_close":
            self.depth -= 1

    def _joins(self, index: int, token: Token, span: tuple[int, int]) -> bool:
        """Tell whether a list goes on the list that closed just before it, for the panel."""
        closed = self.closed
        return (
            closed is not None
            and closed[0] == index - 1
            and token.type == "ordered_list_open"
            and closed[1].ordered
            and closed[1].markup == token.markup
            and self._goes_on_across(closed[1], span[0])
            and not _refused(self.tokens[index + 1], span[0], self.lines, self.interrupting)
        )

    def _goes_on_across(self, closed: _OpenList, start: int) -> bool:
        """Tell whether the lines between two lists leave them one list for the panel.

        markdown-it keeps one list across blank lines, so two lists that follow each other have
        definitions between them, with one exception: after an empty item followed by two or more
        blank lines, with or without blanks on them (``1.``, a line of blanks, a blank line and
        ``2.``), it gives two lists with only blank lines between them.
        That item's line has no covering block, so ``last is None`` decides it. The panel reads a
        definition as a line of the paragraph above, which a definition cannot interrupt, so the
        lists are one only when the first ends in a paragraph or in another definition; under a
        heading, a fence, code or any other block, and after a blank line, a definition ends the
        list.

        :param closed: The list that closed just before.
        :param start: The line the next list starts on.
        :return: Whether the second list goes on the first.
        """
        previous = self.page.above[closed.span[1]]
        if not self.page.only_one_kind(previous + 1, start):
            return False
        last = self.covering.get(previous)
        if last is None:
            empty_item = _ONLY_MARKERS.match(self.lines[previous].rstrip())
            return not empty_item or not self.lines[start - 1].strip(_BLANK_OR_QUOTE)
        return last[0] == "paragraph_open"

    def _open_list(self, index: int, token: Token) -> None:
        span = (token.map[0], token.map[1]) if token.map else (0, 0)
        if self.closed is not None and self._joins(index, token, span):
            self.lists.append(self.closed[1])
            return
        ordered = token.type == "ordered_list_open"
        self.lists.append(
            _OpenList(ordered, (self.quotes, self.depth), markup=token.markup, span=span)
        )

    def _close_list(self, index: int) -> None:
        finished = self.lists.pop()
        self.closed = (index, finished)
        if finished.numbering and not finished.dated and finished.span[1] not in self.cut:
            count = finished.start + finished.items - 1
            self.shown[finished.chain] = (count, finished.span[0])
        first, last = finished.span
        if finished.text and self.far_in[last] > self.far_in[first]:
            self.interrupting.add(finished.span[1])

    def _open_item(self, token: Token) -> None:
        self.depth += 1
        current = self.lists[-1]
        line = token.map[0] if token.map else -1
        self.seen[line] += 1
        last_on_line = self.per_line[line] == self.seen[line]
        empty = last_on_line and bool(_ONLY_MARKERS.match(self.lines[line].rstrip()))
        if self._refuse(current, token, line, empty):
            return
        numbering = current.ordered and self._numbering(current, int(token.info), line)
        if token.map:
            item = _ListItem(current.ordered, token.markup, token.info, numbering)
            if current.ordered and current.items == 1:
                current.dated = self._starts_date(line, item)
            self.items[line].append(item)

    def _starts_date(self, line: int, item: _ListItem) -> bool:
        """Tell whether a dotted date starts at the marker of an item, walking its line.

        The walk goes over the items the parser reports on the line, the way the marker reader does
        (see :meth:`_MarkerReader._items`). No shape is known in which a marker is not found; one
        that was not would leave the walk where it was.
        """
        text = self.lines[line]
        position = _skip(_BEFORE_MARKER, text, 0)
        start = position
        for previous in [*self.items.get(line, ()), item]:
            found = _match_item(text, position, previous)
            if found:
                start, position = found.start(), _skip(_BEFORE_MARKER, text, found.end())
        return _starts_date(self.date, text, start)

    def _refuse(self, current: _OpenList, token: Token, line: int, empty: bool) -> bool:
        """Tell whether the panel shows an item as text, and count it when it does."""
        became_text = False
        if line in self.cut and not current.text:
            if current.items > 0:
                current.items += 1
                return True
            current.text = became_text = True
        if line in self.interrupting and current.items == 0 and not current.text:
            current.text = became_text = empty or (current.ordered and token.info != "1")
        if not current.text:
            return False
        # The whole span goes in when the list turns to text, so that a long list is not walked
        # item by item, whatever state its first line was in.
        if became_text or line not in self.cut:
            self._cut_list(current, line)
        current.items += 1
        return True

    def _cut_list(self, current: _OpenList, line: int) -> None:
        tail = max(line, current.span[1] - 1)
        while tail > line and not self.lines[tail].strip(_BLANK_OR_QUOTE):
            tail -= 1
        for start in (line, tail):
            # The run from a line that an earlier run holds ends where that one ends.
            if start not in self.runs:
                run = _run_from(self.lines, start)
                self.runs.update(run)
                self.cut.update(run)
        self.cut.update(range(*current.span))
        # A fence inside the list has no item to end it in the panel: it runs on.
        first = bisect_left(self.fences, current.span[0])
        if first < len(self.fences) and self.fences[first] < current.span[1]:
            self.cut.update(range(self.fences[first], len(self.lines)))

    def _numbering(self, current: _OpenList, number: int, line: int) -> bool:
        """Tell whether the marker of an ordered item is numbering, and count the item."""
        if current.items == 0:
            current.start = number
            last = self._count_before(current.chain, line)
            current.numbering = number == 1 or (last is not None and number in (last, last + 1))
            numbering = current.numbering
        else:
            numbering = number in (1, current.start + current.items, current.previous)
        current.previous = number
        current.items += 1
        return numbering

    def _count_before(self, chain: tuple[int, int], line: int) -> int | None:
        """Give the number that a list which starts on a line may go on from.

        :param chain: The place of the list.
        :param line: The line.
        :return: The last number of the last numbering list at that place, or None when there is
            none, or when a line from the start of that list on is in doubt: one of a definition
            that may go on over the next lines, or one under such a line, up to a blank one.
        """
        for number in range(self.read_to, line):
            goes_on = self.last_cut == number - 1 >= 0 and self.lines[number].strip(_BLANK_OR_QUOTE)
            if goes_on or self._leaves_a_definition_open(number):
                self.last_cut = number
            self._follow_label(number)
        self.read_to = line
        count, start = self.shown.get(chain, (None, 0))
        return count if self.last_cut < start else None

    def _follow_label(self, number: int) -> None:
        """Note whether a label that is open at the end of a line may close on the next one."""
        found = _brackets(self.lines[number])
        if found:
            self.in_label = found[-1] == "["
        elif not self.lines[number].strip(_BLANK_OR_QUOTE):
            self.in_label = False

    def _leaves_a_definition_open(self, number: int) -> bool:
        """Tell whether a line may be one of a definition that goes on over the next lines."""
        line, kind = self.lines[number], self.covering.get(number, ("", 0))[0]
        closing = _LABEL_END.match(_DEFINITION_PREFIX.sub("", line))
        if not closing or kind in ("fence", "code_block"):
            return False
        label, target = closing.groups()
        if not label.startswith("["):  # A numeric label is escaped, so it opens none.
            # The parsers may read different blocks from the line on which the label opens.
            return self.in_label and "[" not in _brackets(label)
        following = "".join(self.lines[number + 1 : number + 2])
        if not following.strip(_BLANK_OR_QUOTE):
            return False
        if not _WHOLE_TARGET.match(target):
            return bool(_OPEN_TARGET.match(target))
        # A definition is no heading: one that markdown-it refuses is, over a line of ``=``.
        title = _DEFINITION_PREFIX.sub("", following).startswith(("'", '"', "("))
        return title or kind == "heading_open"


@dataclass(frozen=True)
class _TitleBlock:
    """A paragraph or a heading that may start with the number of a title.

    :ivar content: The block's text, as the parser has it.
    :ivar heading: Whether the block is a heading, which may start with the number bare.
    :ivar children: The inline tokens of the text, without the empty ones.
    """

    content: str
    heading: bool
    children: list[Token]


def _titles(tokens: list[Token], cut: set[int], env: EnvType) -> dict[int, _TitleBlock | None]:
    """Find the blocks that could start with the number of a title, by the line each starts on.

    A title is the first line of a paragraph or a heading (ATX or setext) as the parser reads the
    block. A line that joins a paragraph (``1. a`` and ``2. b`` and then ``**3.** Million``) is no
    block start and stays text, and so is a block that starts in the text of a refused list item
    (see :class:`_ListReader`).

    :param tokens: The block tokens of the answer (see :func:`_ordered_markers`).
    :param cut: The lines on which the panel shows a list item as text (see :class:`_ListReader`).
    :param env: What the block parse collected, the link reference definitions among it, for the
        inline parse of a block.
    :return: The blocks, with their text. Only a heading and a paragraph that starts with ``*`` or
        ``_`` are read inline, as no other block can carry a title number. One that is longer than
        ``_TITLE_BLOCK_LIMIT`` is None, not read.
    """
    blocks: dict[int, _TitleBlock | None] = {}
    for token, inline in pairwise(tokens):
        if token.type not in ("paragraph_open", "heading_open") or not token.map:
            continue
        if token.map[0] in cut:
            continue
        heading = token.type == "heading_open"
        if not heading and not inline.content.startswith(("*", "_")):
            continue
        if len(inline.content) > _TITLE_BLOCK_LIMIT:
            blocks[token.map[0]] = None
            continue
        parsed = _MARKDOWN.parseInline(inline.content, env)[0].children or []
        children = [c for c in parsed if c.type != "text" or c.content]
        blocks[token.map[0]] = _TitleBlock(inline.content, heading, children)
    return blocks


def _emphasis_run(children: list[Token]) -> tuple[int, int] | None:
    """Count the emphasis that opens a block's text.

    :param children: The inline tokens of the block.
    :return: How many tokens open the text and how many characters their marks take; None when a
        run of marks was cut in two like ``**1. a* x**``, which the parsers split differently.
    """
    offset = 0
    for index, child in enumerate(children):
        if child.type not in ("em_open", "strong_open"):
            return index, offset
        previous = children[index - 1] if index else child
        if index and child.type == previous.type == "em_open" and child.markup == previous.markup:
            return None
        offset += len(child.markup)
    return len(children), offset


def _closing_marks(children: list[Token], start: int) -> int:
    """Count the characters of the emphasis marks that close one after the other from a token."""
    total = 0
    for child in children[start:]:
        if not child.type.endswith("_close"):
            break
        total += len(child.markup)
    return total


def _opens_and_closes_on_one_line(children: list[Token], start: int) -> bool:
    """Tell whether the emphasis around the first text of a block closes before any line break.

    The parsers pair the star and underscore runs of a paragraph that goes on over several lines
    differently (``*1. n`` and ``**a* x**t*``), so only a title whose emphasis closes on its first
    line is read. Every emphasis that opens before the number has to close first; an emphasis
    opened and closed after the number (``**1. *a*``), and a link, are passed over.

    :param children: The inline tokens of the block.
    :param start: The token the number's text is.
    :return: False when a line break comes before the close of the emphasis around the number.
    """
    depth = start
    for child in children[start:]:
        if child.type in ("em_open", "strong_open"):
            depth += 1
        elif child.type in ("em_close", "strong_close"):
            depth -= 1
        elif child.type in ("softbreak", "hardbreak"):
            return False
        if depth == 0:
            break
    return True


def _number_at_start(text: str, heading: bool) -> re.Match[str] | None:
    """Match the number that opens a title: ``1.``, or in a heading that of a section, ``1.2``."""
    found = _ORDERED_MARKER.match(text)
    return found if found or not heading else _SECTION_NUMBER.match(text)


def _title_number(block: _TitleBlock) -> tuple[int, str, int] | None:
    """Read the number a title starts with.

    A model numbers its sections in the text: ``**1. Title**``, ``**1.** Title``, ``## 1. Intro``.
    The panel shows such a number as written, but it is a title's number, not a quantity, so it
    is numbering under the rule lists have, on a chain of its own (see :func:`_ordered_markers`).
    The number is the first text of the block, inside emphasis that the parser really opens and
    closes (``**1. Title**``, ``**1.** Title``, ``***1.*** Title``, ``_**1. Title**_``), or bare at
    the start of a heading's text, followed by more text. An emphasis that never closes
    (``**1. Million``) or that cannot open (``__1. foo__bar``) is literal text, a heading that
    holds only ``1.`` has no title in it (nor ``**1.**`` alone, nor ``**1.**-5``, where no blank
    follows the emphasis, nor ``**1.*** Title``, where a mark is left over, nor a number whose
    text starts on the next line, as after a hard break or a backslash at the end of the line),
    and a bare ``1. Title`` in a paragraph opens a list instead. A line that ends in a backslash
    and a blank (``**1.** \\ ``) is over-checked the same way: micromark reads that backslash as
    text, so the panel shows text after the number, and the number is left checked, the safe
    direction. The text after the number is read as the block holds it, with the marks of the
    emphasis that closes right after the number taken off, not as the parser trims the line,
    because the panel shows what stands there: a no-break space after ``1.`` makes it part of a
    word. A heading may also start with the number of a section below the first level, before a
    word (``### 1.2 Peak``).

    :param block: The paragraph or heading.
    :return: How many characters of emphasis come before the number, the number as written, and
        its length with the closing mark; None for no title number.
    """
    run = _emphasis_run(block.children)
    if run is None:
        return None
    index, offset = run
    children = block.children
    if index == len(children) or children[index].type != "text" or not (offset or block.heading):
        return None
    if offset and not _opens_and_closes_on_one_line(children, index):
        return None
    found = _number_at_start(children[index].content, block.heading)
    if not found:
        return None
    ends = found.end() == len(children[index].content)
    closing = _closing_marks(children, index + 1) if ends else 0
    tail = block.content[offset + len(found[0]) + closing :].split("\n", 1)[0]
    text = tail.rstrip().removesuffix("\\")
    if tail[:1] not in (" ", "\t") or all(char in "*_" or char.isspace() for char in text):
        return None
    if found.re is _SECTION_NUMBER and not _SECTION_TEXT.match(text):
        return None
    return offset, found[1], len(found[0])


@dataclass(frozen=True)
class _Marker:
    """An ordered list marker, or the number of a title, in a text.

    :ivar start: Where the number starts.
    :ivar stop: Where the closing mark ends.
    :ivar end: Where the part that is broken off ends: the spaces and tabs after the marker on its
        line, none when the marker is a reported opening that an ordinal word follows (see
        :meth:`_MarkerReader._add`).
    :ivar numbering: Whether the chat panel shows it as list numbering (see :class:`_ListReader`),
        or the number is a title's numbering (see :func:`_titles`).
    """

    start: int
    stop: int
    end: int
    numbering: bool


def _unsure_line(line: str) -> bool:
    """Tell whether a line is one the two parsers read differently in too many ways for a rule.

    These are a line that may start an HTML block, and a line that holds only a space of another
    kind than a blank or a tab (a no-break space), which one parser counts as a blank line and the
    other as text.

    :param line: One line of the answer.
    :return: Whether nothing from this line to the end of the answer is read as numbering.
    """
    rest = _DEFINITION_PREFIX.sub("", line)
    return bool(_HTML_START.match(rest)) or (rest.strip() == "" and rest.strip(" \t") != "")


def _is_far_in(line: str) -> bool:
    """Tell whether the marks and blanks before the text of a line hold a tab or four blanks."""
    prefix = line[: _skip(_DEFINITION_PREFIX, line, 0)]
    return "\t" in prefix or "    " in prefix


class _MarkerReader:
    """The state of one pass over the lines that start a list item or a title.

    :ivar markers: The markers found so far.
    """

    def __init__(
        self,
        lines: list[str],
        starts: list[int],
        ordinal: re.Pattern[str],
        date: re.Pattern[str],
    ) -> None:
        self.lines = lines
        self.starts = starts
        self.ordinal = ordinal
        self.date = date
        self.markers: list[_Marker] = []
        self.last_title: tuple[int, ...] = ()
        self.blocked: set[int] = set()

    def _add(self, number: int, start: int, stop: int, numbering: bool) -> None:
        """Add the marker whose number and closing mark lie at a place on a line.

        A marker that is no numbering is a number the check reads, and its blanks are broken off
        so that it never joins the text after it into a date. Two cases keep them: an ordinal
        word right after it, and a dotted date that starts at it. ``5. listopadu 2027`` and
        ``9. 11. 1989`` at the start of a line open a list at 5 or 9 for the parser, but they are
        Czech dates, and the rules of the number check must read them as they read the same words
        in a sentence, which a line break would hide. A dotted date that starts at a marker that
        is numbering stays whole as well (``1. 2. 2027 Kickoff``): the date step drops the date,
        as it does in a sentence, and the marker is not taken out of it.

        :param number: The line the marker is on.
        :param start: Where the number starts on the line.
        :param stop: Where its closing mark ends on the line.
        :param numbering: Whether it is numbering.
        """
        line, base = self.lines[number], self.starts[number]
        if _starts_date(self.date, line, start):
            marker = _Marker(base + start, base + stop, base + stop, False)
        else:
            end = _skip(_BLANKS_AFTER_MARKER, line, stop)
            if not numbering and self.ordinal.match(line, start):
                end = stop
            marker = _Marker(base + start, base + stop, base + end, numbering)
        self.markers.append(marker)

    def read_line(self, number: int, items: list[_ListItem], block: _TitleBlock | None) -> None:
        """Find the markers of one line: those of its items, then a title's number."""
        position = self._items(number, items)
        if position is not None and block:
            self._title(number, block, position)

    def _items(self, number: int, items: list[_ListItem]) -> int | None:
        """Walk the items that start on a line; None when the walk ended before the last."""
        line = self.lines[number]
        position = _skip(_BEFORE_MARKER, line, 0)
        for item in items:
            found = _match_item(line, position, item)
            if found is None:
                return None
            if item.ordered:
                self._add(number, found.start(), found.end(), item.numbering)
                if _starts_date(self.date, line, found.start()):
                    return None
            position = _skip(_BEFORE_MARKER, line, found.end())
            if line[: found.start()].strip() and "\t" in line[found.end() : position]:
                self.blocked.update(_run_from(self.lines, number))
                return None
        return position

    def _title(self, number: int, block: _TitleBlock, position: int) -> None:
        line = self.lines[number]
        position = _skip(_HEADING_PREFIX, line, position)
        if not line.startswith(block.content.split("\n", 1)[0], position):
            return
        read = _title_number(block)
        if read is None:
            return
        offset, digits, length = read
        value = tuple(map(int, digits.split(".")))
        counted = self._goes_on(value)
        if not counted and len(value) > 1:
            return
        start = position + offset
        if counted and not _starts_date(self.date, line, start):
            self.last_title = value
        self._add(number, start, start + length, counted)

    def _goes_on(self, value: tuple[int, ...]) -> bool:
        """Tell whether a title number goes on from the last one that counted, or starts at 1.

        :param value: The number of each level: 1 and 2 for ``1.2``.
        :return: For a number of one level, whether it is 1, the last one or one more. For a number
            of several, whether it is all ones, opens a level below the last number, or is one more
            on one of its levels, with ones below.
        """
        last = self.last_title
        if len(value) == 1:
            return value == (1,) or (bool(last) and value[0] in (last[0], last[0] + 1))
        ones = (1,) * len(value)
        return value in (ones, (*last, 1)) or any(
            value == (*last[:level], last[level] + 1, *ones[level + 1 :])
            for level in range(len(last))
        )


def _starts_date(date: re.Pattern[str], line: str, start: int) -> bool:
    """Tell whether a dotted date starts at a number, as the panel shows the line.

    :param date: The pattern of a dotted date.
    :param line: The line, as it is written.
    :param start: Where the number starts. What stands before it (a blank, a mark of a quote, of
        emphasis or of a heading) is no part of a date.
    :return: Whether the pattern matches there once the character references are decoded.
    """
    piece = line[start : start + _DATE_LENGTH]
    if "&" in piece:
        piece = strip_invisible(
            REFERENCE.sub(lambda found: decode_reference(found) or found[0], piece)
        )
    return bool(date.match(piece))


def _match_item(line: str, position: int, item: _ListItem) -> re.Match[str] | None:
    """Find the marker of an item at a place on its line, when it is the one the parser reported.

    :param line: The line.
    :param position: Where the marker should start.
    :param item: The item the parser reported for the line.
    :return: The match of the marker, or None when the line holds another one there.
    """
    if item.ordered:
        found = _ORDERED_MARKER.match(line, position)
        return found if found and found[1] == item.digits and found[2] == item.mark else None
    found = _BULLET_MARKER.match(line, position)
    return found if found and found[0] == item.mark else None


def _ordered_markers(text: str, ordinal: re.Pattern[str], date: re.Pattern[str]) -> list[_Marker]:
    """Find the ordered list markers and the title numbers of a text, and tell which are numbering.

    The parser says which lines start a list item and of what kind, left to right, and which
    start a paragraph or heading; the markers of a line are then found by walking it: the
    indentation and the ``>`` of block quotes, then a bullet or an ordered marker, again for each
    item that starts on the line (``1. 2. x`` is two items), then the marks of a heading and the
    title's number. A marker the walk does not find as the parser reported it (another kind,
    another number or closing mark) ends the walk of its line, and it and what follows it on the
    line are not read as numbering, so a doubt leaves a number checked. So does a tab after a
    marker that is not the first on its line: the parsers count the columns of a tab inside the
    prefix of a quote or an item differently, so one may take what follows for code, and the
    paragraph the lines after it join.

    A number is numbering where the panel shows list numbering (see :class:`_ListReader`), and a
    title number is numbering by the same kind of rule on a chain of its own: it is 1, or equals
    or is one more than the number of the last title that counted (see :func:`_title_number`). The
    number of a section in a heading (``1.2``) goes on from the last one on any of its levels.
    Only a title that counted moves the chain, so a number the check reports
    (``**7.** Million``) never makes the next one numbering, and neither does a number kept
    whole because a dotted date starts at it (``## 1. 2. 2027``), which is left for the check
    like any other. There is one title chain for the whole answer: headings and bold titles
    share it, whatever they sit in, and the list chains never mix with it. A block too long to
    be read for a title ends it. A list chain is keyed by the number of quotes and of items
    around a list, not by the item it sits in, so lists in two items of the same depth share
    one. Both are design choices: what a shared chain can wrongly skip is a number equal to the
    last one or one more.

    From the first line that may start an HTML block (``<`` and a letter, ``/``, ``!`` or ``?``,
    after the quote and list marks) to the end of the answer, nothing is numbering. The two
    parsers disagree on where such a block ends and on what it swallows under a list item, in
    more shapes than are worth a rule each, so the numbers after it are checked, which costs a
    warning in a rare answer and never a skipped number.

    A number the parser reads as text is no marker: a line joined to the paragraph before it
    (``The total is`` and ``3. Million`` on the next line), ``(3)``, a full-width digit, a number
    in code or in an HTML block, and a bold or heading number that no title rule counts. A list
    nested deeper than the parser's limit is text as well.

    The lines are the ones the parser reads, with the bracket of a ``[n]:`` line escaped; the
    escape comes after every marker, so the positions are the answer's.

    The text is encoded first, so that a split surrogate pair (two lone surrogates in a Python
    string) raises :class:`UnicodeEncodeError` wherever it stands, as the parser raises on it in a
    link destination: the inline parse reaches only some of the blocks, and the answer is then
    unreadable in every shape.

    :param text: The answer, with the invisible characters already removed.
    :param ordinal: The pattern of a Czech ordinal (see :func:`break_ranges`).
    :param date: The pattern of a dotted date (see :func:`break_ranges`).
    :return: The markers, in order and apart.
    """
    neutral = _neutralise_definitions(text)
    neutral.encode()
    lines = _NEWLINE.split(neutral)
    starts = [0, *(found.end() for found in _NEWLINE.finditer(text))]
    env: EnvType = {}
    tokens = _BLOCKS.parse(neutral, env)
    items, cut = _ListReader(tokens, lines, date).read()
    titles = _titles(tokens, cut, env)
    reader = _MarkerReader(lines, starts, ordinal, date)
    html = next((n for n, line in enumerate(lines) if _unsure_line(line)), len(lines))
    for number in sorted(items.keys() | titles.keys()):
        if number >= html:
            break
        if number not in reader.blocked:
            reader.read_line(number, items.get(number, []), titles.get(number))
        if number in titles and titles[number] is None:
            reader.last_title = ()
    return reader.markers


def _skip(blanks: re.Pattern[str], line: str, position: int) -> int:
    """Move over the characters of a line that a pattern allows, possibly none.

    :param blanks: A pattern that matches a run of characters, empty included.
    :param line: One line of the answer.
    :param position: Where the run starts.
    :return: Where the run ends.
    """
    found = blanks.match(line, position)
    return found.end() if found else position


def break_ranges(
    text: str, ordinal: re.Pattern[str], date: re.Pattern[str]
) -> list[tuple[int, int]]:
    """Find what takes the list markers and title numbers of a text out of the way of the scan.

    The number check reads numbers in an answer that a chat
    panel shows, and a number the panel shows as list numbering is no quantity: an item after the
    first of an ordered list, the opening number of a list that goes on from an earlier one, a
    title's number such as ``**1. Method**``. The module reads the answer with markdown-it, which
    follows CommonMark as the panel's parser (micromark) does, and says which characters are such
    numbers; the caller turns each range into a line break, so that nothing around it joins it
    into a date or an ordinal.

    A marker that is numbering and the spaces and tabs after it are one range. A marker that is
    not numbering stays as written, its digits and its closing mark, and only the spaces and tabs
    after it are a range. Each range becomes one line break. Either way the marker ends up apart
    from the item's text, which the panel shows apart from it: the number is neither a date nor an
    ordinal with what follows it, and the item's text never joins what comes before the marker,
    which a removed marker would let it do (``2. 1. kroku`` is not ``2. kroku``).

    :param text: The answer, with the invisible characters already removed.
    :param ordinal: The pattern of a Czech ordinal. A number the check reads that opens a list and
        is followed by a word the pattern takes stays joined to it, so that it is read as the
        ordinal it is.
    :param date: The pattern of a dotted date (``9. 11. 1989``), which a number the check reads
        stays joined to in the same way.
    :return: The non-empty ``(start, end)`` ranges of the text, in order and apart.
    """
    markers = _ordered_markers(text, ordinal, date)
    return [(a, m.end) for m in markers if (a := m.start if m.numbering else m.stop) < m.end]


class InlineBlock(NamedTuple):
    """The lines of a paragraph or a heading.

    :ivar start: Where the first starts.
    :ivar end: Where the last ends.
    :ivar quotes: For each block quote around it, from the outside in, the columns that the list
        items between it and the quote before it take.
    """

    start: int
    end: int
    quotes: tuple[int, ...] = ()


def inline_ranges(text: str) -> list[InlineBlock]:
    """Find the paragraphs and headings of a text, the blocks in which emphasis can stand.

    :param text: The answer, with the invisible characters already removed.
    :return: The lines of each, in order. A line of code or of an HTML block is in none, and neither
        is one of a text with too many quotes.
    """
    starts, tokens = _parsed_blocks(text)
    blocks: list[InlineBlock] = []
    quotes: list[int] = []
    for token in tokens or ():
        if token.type == "blockquote_open":
            quotes.append(token.meta["columns"])
        elif token.type == "blockquote_close":
            quotes.pop()
        elif token.type == "inline" and token.map:
            blocks.append(InlineBlock(starts[token.map[0]], starts[token.map[1]], tuple(quotes)))
    return blocks


def flowing_ranges(text: str) -> list[tuple[int, int]]:
    """Find the blocks of a text in which the panel shows a line break as a space.

    :param text: The answer, with the invisible characters already removed.
    :return: The ``(start, end)`` range of the lines of each paragraph, heading and block of HTML,
        whose tags the panel shows as text, in order; none in a text with too many quotes.
    """
    starts, tokens = _parsed_blocks(text)
    return [
        (starts[token.map[0]], starts[token.map[1]])
        for token in tokens or ()
        if token.type in ("inline", "html_block") and token.map
    ]


def without_numeric_definitions(text: str) -> str:
    """Write a comma for each bracket that the panel escapes, so that no link starts or ends there.

    :param text: The answer, with the invisible characters already removed.
    :return: A text of the same length.
    """
    return _neutralise_definitions(text, ",")


def may_read_otherwise(text: str) -> bool:
    """Tell whether the panel's parser may see other paragraphs in a text than markdown-it.

    The two agree on plain paragraphs and headings. They differ in too many shapes to list around a
    quote or list mark, a line that is indented by a tab or four blanks, one that may start HTML or
    holds only a no-break space, and one that may be a link reference definition.

    :param text: The answer, with the invisible characters already removed.
    :return: Whether it holds such a line.
    """
    return "]:" in text or any(
        _MARK_OR_INDENT.match(line) or _unsure_line(line) for line in _NEWLINE.split(text)
    )


def line_ranges(text: str) -> list[InlineBlock]:
    """Give each line of a text that cannot be a definition, as a block of its own."""
    ends = [0, *(found.end() for found in _NEWLINE.finditer(text)), len(text)]
    return [InlineBlock(*line) for line in pairwise(ends) if not _DEFINITION.match(text, line[0])]


@lru_cache(maxsize=8)
def definition_labels(text: str) -> frozenset[str]:
    """Find the labels that a text may define for links.

    :param text: The answer, with the invisible characters already removed.
    :return: Each label as :func:`as_label` writes it, of every line that either parser may take for
        a definition. The panel escapes a numeric one, so ``[1]: url`` defines nothing, and in code,
        where it is not escaped, it is no definition either.
    """
    if "]:" not in text:
        return frozenset()
    labels: set[str] = set()
    code: list[tuple[int, int]] | None = None
    for found in _DEFINITION.finditer(without_numeric_definitions(text)):
        label = as_label(re.sub(r"[\r\n][ \t>]*", " ", found[1]))
        if label.isdecimal():
            code = _readable_literals(text) if code is None else code
            block = bisect_left(code, (found.end(), 0)) - 1
            if block >= 0 and found.start() < code[block][1]:
                continue
        labels.add(label)
    return frozenset(labels)


def has_too_many_quotes(text: str) -> bool:
    """Tell whether the quotes of a text cost too much to read its blocks.

    :param text: The text, with the invisible characters already removed.
    :return: Whether they look through more than ``_QUOTE_LINES_LIMIT`` lines.
    """
    if ">" not in text:
        return False
    try:
        return _parsed_blocks(text)[1] is None
    except ValueError:  # a lone surrogate
        return False


def _readable_literals(text: str) -> list[tuple[int, int]]:
    """Give the blocks of :func:`literal_ranges`, or none of a text the parser cannot read."""
    try:
        return literal_ranges(text)
    except ValueError:  # a lone surrogate
        return []


def as_label(text: str) -> str:
    """Write the text between two brackets as a label is compared: blanks and case folded."""
    return " ".join(with_plain_blanks(text).split()).lower().upper()


def literal_ranges(text: str) -> list[tuple[int, int]]:
    """Find the blocks of code and HTML of a text, whose text is shown as it is written.

    :param text: The answer, with the invisible characters already removed.
    :return: The ``(start, end)`` range of the lines of each, in order; none in a text with too many
        quotes.
    """
    starts, tokens = _parsed_blocks(text)
    return [
        (starts[token.map[0]], starts[token.map[1]])
        for token in tokens or ()
        if token.type in ("fence", "code_block", "html_block") and token.map
    ]


def open_html_start(text: str) -> int:
    """Find where a block of HTML starts that may go on further for the panel than it does here.

    :param text: The answer, with the invisible characters already removed.
    :return: The first such place, from which all may be shown as it is written, or the length of
        the text. What follows may still be a definition, a link or a decoded reference, so it bounds
        nothing: it only says where to look for more.
    """
    try:
        starts, tokens = _parsed_blocks(text)
    except ValueError:  # a lone surrogate
        return len(text)
    places = [len(text)]
    lines = _NEWLINE.split(text)
    items = 0
    for token in tokens or ():
        if token.type in ("list_item_open", "list_item_close"):
            items += token.nesting
        elif token.map and _may_go_on(token, token.map[1], lines, items > 0):
            places.append(starts[token.map[0]])
            break
    if _has_misread_prefix(text) and (declaration := _LOWER_DECLARATION_LINE.search(text)):
        places.append(declaration.start())
    if quote := _FAR_QUOTE.search(text):
        places.append(quote.start(1))
    return min(places)


def _may_go_on(token: Token, end: int, lines: list[str], in_item: bool) -> bool:
    """Tell whether HTML in a block may go on for the panel after the block ends here.

    :param token: The token of the block.
    :param end: The line after the block.
    :param lines: The lines of the answer.
    :param in_item: Whether the block stands in a list item.
    """
    if token.type == "html_block":
        return (in_item or "]]>" in token.content) and _lacks_its_end(token.content)
    # Text of the paragraph above for the panel, where a quote inside a quote ends here.
    if token.type == "code_block":
        return _lacks_its_end(token.content, anywhere=True)
    if token.type != "inline" or end >= len(lines) or not _MISREAD_PREFIX.match(lines[end]):
        return False
    # The next line is a deeper quote here, and the panel goes on with the paragraph and its tag.
    after = token.content.rfind(">") + 1
    return bool(_TAG_START.search(token.content, after)) or _lacks_its_end(
        token.content, anywhere=True
    )


def _lacks_its_end(html: str, *, anywhere: bool = False) -> bool:
    """Tell whether a text opens a block of HTML that ends at a mark of its own, but does not end it.

    :param html: The text.
    :param anywhere: Whether to look for what opens one in the whole text, not only at its start.
    """
    html = html.lstrip()
    for opening, mark in _LONG_HTML:
        starts = [
            found.start() for found in opening.finditer(html) if anywhere or not found.start()
        ]
        if starts and not mark.search(html, starts[-1]):
            return True
    return False


def _has_misread_prefix(text: str) -> bool:
    """Tell whether the parsers may measure the columns before some line of a text differently.

    A declaration four columns in counts as well where a quote stands in a quote: the panel takes it
    for text of the paragraph above, and markdown-it cuts the paragraph there.
    """
    lines = _NEWLINE.split(text)
    if any(_MISREAD_PREFIX.match(line) or _TAB_AFTER_QUOTES.match(line) for line in lines):
        return True
    return any(map(_FAR_DECLARATION.match, lines)) and any(map(_NESTED_QUOTE.match, lines))


@lru_cache(maxsize=8)
def _parsed_blocks(text: str) -> tuple[list[int], list[Token] | None]:
    """Parse the blocks of a text.

    :param text: The answer.
    :return: Where each line starts, with the end of the text after the last, and the tokens of the
        blocks, or None when its quotes cost too much to read.
    """
    neutral = _neutralise_definitions(text)
    neutral.encode()
    starts = [0, *(found.end() for found in _NEWLINE.finditer(text)), len(text)]
    # markdown-it may take a line for one of a quote that the panel takes for text of the paragraph
    # above. A declaration there would cut that paragraph in two.
    env: EnvType = {"declarations_are_text": _has_misread_prefix(neutral)}
    try:
        return starts, _BLOCKS.parse(neutral, env)
    except _TooManyQuotesError:
        return starts, None

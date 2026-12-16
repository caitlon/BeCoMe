"""Which characters of an assistant answer the chat panel reads as inline markup.

The panel renders an answer with react-markdown (micromark, CommonMark) and hides the marks of
emphasis: in ``The total is __7000__ CZK.`` it shows a bold 7000 with no underscore beside it. The
number check must read that number as the bare 7000 the user sees, so it needs to know which
underscores are marks and which are text (``snake_case_2``, ``x\\_7000\\_``, ``_7000`` with no
closing mark).

This module reads the inline structure of an answer with markdown-it, which follows CommonMark as
micromark does. The block structure comes first, because a block decides what its text is (a code
block holds no emphasis, a heading holds its text without its ``#``), and the inline parse of each
block then pairs its marks. Where the two parsers may disagree (see :func:`doubtful_underscores`)
an underscore is read as a mark wherever one could be, so that the number beside it is checked,
which costs at most a warning.

Only the underscores with a decimal digit right beside them are read, because only those can hide
a number from the check.

The entry is :func:`emphasis_underscores`; :func:`doubtful_underscores` is the fallback rule on its
own, for a text the exact reading cannot take.
"""

import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass
from itertools import accumulate, pairwise

from markdown_it import MarkdownIt
from markdown_it.common.utils import isMdAsciiPunct, isPunctChar, isWhiteSpace
from markdown_it.rules_inline import emphasis
from markdown_it.rules_inline.state_inline import Delimiter, StateInline
from markdown_it.token import Token
from markdown_it.utils import EnvType

from api.assistant.agent.list_numbering import neutralise_definitions, unsure_line

# The block structure of an answer, read as the chat panel reads it (see :mod:`list_numbering`).
_BLOCKS = MarkdownIt("commonmark").disable("inline")
# The keys under which the inline parse of a block gets the text it parses and collects the runs of
# underscores it tokenizes, in the copy of the block parse's environment that the parse gets: no
# state outlives a call.
_SOURCE = "inline_markup_source"
_RUNS = "inline_markup_runs"
# A line ends at ``\r\n``, ``\r`` or ``\n``, as for the panel and for the parser.
_NEWLINE = re.compile(r"\r\n|\r|\n")
_UNDERSCORES = re.compile(r"_+")
# A line that may hold a piece of a link reference definition, behind its quote, list and
# indentation marks: a label that opens, and either closes with a colon or goes on over the lines
# (``[x]: y``, ``[x``), or the end of a label that began above (``x]: y``). The panel hides a
# numeric ``[n]:`` line from the parsers (see :func:`neutralise_definitions`), which leaves every
# other definition to them, and they split the blocks around one differently (the lines of a
# definition that is not complete, a title on the next line, a lazy line under one in a quote).
_DEFINITION = re.compile(
    r"(?:[ \t]*(?:>|[-*+]|[0-9]+[.)]))*[ \t]*"
    r"(?:\[(?:\\.|[^\]\\])*(?:\]:|$)|(?:\\.|[^\[\]\\])*\]:)"
)
# How micromark reads the characters that its parser and markdown-it class differently: a character
# beyond the BMP is two code units that are neither punctuation nor a space (markdown-it takes the
# emoji for punctuation), and U+2028, U+2029 and U+FEFF are spaces to the ``\s`` of JavaScript.
# The map keeps the length of the text, so that no position moves. The two classifiers were
# compared for every code point of the BMP: no other difference but the characters that Python's
# Unicode tables do not have yet (see :func:`_unassigned`).
_OUTSIDE_BMP = re.compile("[\U00010000-\U0010ffff]")
_SPACES = str.maketrans({"\u2028": "\u2000", "\u2029": "\u2000", "\ufeff": "\u2000"})
# The longest text of a block that is parsed for its marks. markdown-it joins the text between its
# marks in a way that takes time in proportion to the square of the length of an unpaired
# stretch (a paragraph of a hundred thousand characters takes a second), so a longer block is read
# by the doubt rule, which takes time in proportion to its length.
_LARGEST_BLOCK = 20_000


def _as_micromark_reads(text: str) -> str:
    """Give the text the characters that micromark classes as they stand there.

    :param text: Any text.
    :return: The same text, as long, with each character outside the BMP a letter and U+2028,
        U+2029 and U+FEFF spaces of another kind than a blank or a tab.
    """
    return _OUTSIDE_BMP.sub("a", text).translate(_SPACES)


def _unassigned(char: str) -> bool:
    """Tell whether Python's Unicode tables have no character at a code point.

    Such a character may be punctuation in the newer tables of the browser, which micromark
    asks, so its class is not known here.

    :param char: A character of the text, as micromark reads it (see :func:`_as_micromark_reads`).
    :return: Whether the character is unassigned.
    """
    return unicodedata.category(char) == "Cn"


@dataclass(frozen=True)
class _Run:
    """A run of emphasis marks that the inline parse tokenized as delimiters.

    :ivar delimiters: The delimiter list the run was appended to; the text of a link or an image
        has a list of its own.
    :ivar first: The index in that list of the delimiter of the run's first character.
    :ivar length: How many characters the run has; each has a delimiter of its own.
    :ivar position: Where the run starts in the text that was parsed.
    :ivar underscores: Whether the marks are underscores, not stars. A star run is recorded too,
        because the pairing of stars takes the underscores between them out of the pairing.
    :ivar unsure: Whether the two parsers may pair the run differently, so that the block has no
        exact reading: the run can both open and close emphasis, which the rule of three of
        CommonMark then applies to (they add up the lengths differently once part of a run is
        used); the run stands in the description of an image, which is cut out of the text and
        parsed on its own, so its positions are those of the cut text; the run ends where the
        text of a link ends, which markdown-it takes for a space and micromark for the ``]``; or
        a character beside it is one Python's tables do not have.
    """

    delimiters: list[Delimiter]
    first: int
    length: int
    position: int
    underscores: bool
    unsure: bool


def _record_emphasis(state: StateInline, silent: bool) -> bool:
    """Tokenize a run of emphasis marks as markdown-it does, and record the run.

    The marks are paired after the whole block is tokenized, so the delimiters are read from their
    lists afterwards, not here. A silent call only skips over a token (to find the end of a link's
    text) and tokenizes nothing, as in the rule this wraps.

    :param state: The state of the inline parse.
    :param silent: Whether the call only skips over a token.
    :return: Whether the rule took a run of marks.
    """
    delimiters = state.delimiters
    first = len(delimiters)
    start = state.pos
    if not emphasis.tokenize(state, silent):
        return False
    end = state.pos
    first_delimiter = delimiters[first]
    neighbours = (
        state.src[start - 1] if start else " ",
        state.src[end] if end < len(state.src) else " ",
    )
    unsure = (
        (first_delimiter.open and first_delimiter.close)
        or state.src is not state.env[_SOURCE]
        or end == state.posMax < len(state.src)
        or any(_unassigned(char) for char in neighbours)
    )
    state.env[_RUNS].append(
        _Run(delimiters, first, end - start, start, state.src[start] == "_", unsure)
    )
    return True


# The inline parse of a block, which differs from markdown-it's in this one rule.
_INLINE = MarkdownIt("commonmark")
_INLINE.inline.ruler.at("emphasis", _record_emphasis)


def _touches_digit(text: str, start: int, stop: int) -> bool:
    """Tell whether a decimal digit, in any script, stands right before or after a stretch.

    :param text: The text.
    :param start: Where the stretch starts.
    :param stop: Where it ends.
    :return: Whether the character before it or the one after it is a decimal digit.
    """
    return (start > 0 and text[start - 1].isdecimal()) or (
        stop < len(text) and text[stop].isdecimal()
    )


def _flanking(before: str, after: str) -> tuple[bool, bool]:
    """Tell whether a run of underscores between two characters can open and can close emphasis.

    This is ``scanDelims`` of markdown-it for ``_``, which may not open or close inside a word: the
    run is left-flanking when no blank follows it and any punctuation after it has a blank or
    punctuation before it, and right-flanking the other way round. The characters are classed as
    micromark does (see :func:`_as_micromark_reads`).

    :param before: The character before the run; a space at the start of the text.
    :param after: The character after it; a space at the end of the text.
    :return: Whether the run can open and whether it can close.
    """
    before, after = _as_micromark_reads(before), _as_micromark_reads(after)
    before_punct = isMdAsciiPunct(ord(before)) or isPunctChar(before)
    after_punct = isMdAsciiPunct(ord(after)) or isPunctChar(after)
    before_space = isWhiteSpace(ord(before))
    after_space = isWhiteSpace(ord(after))
    left = not (after_space or (after_punct and not (before_space or before_punct)))
    right = not (before_space or (before_punct and not (after_space or after_punct)))
    return left and (not right or before_punct), right and (not left or after_punct)


def doubtful_underscores(text: str, start: int = 0, stop: int | None = None) -> tuple[int, ...]:
    """Find the underscores that could be emphasis marks, without reading how they pair.

    This is the reading for a stretch the exact one cannot take: where the two parsers may
    disagree on what a block is, and where a mark cannot be placed in the text with certainty. The
    panel hides a mark and shows the number beside it bare, so the safe mistake is to read an
    underscore as a mark: the number beside it is then checked. An underscore inside a word
    (``snake_case_2``) is never read so, as in CommonMark it cannot open or close emphasis.

    A run of underscores with a decimal digit after it is read as marks when it can open emphasis
    there, and one with a digit before it when it can close, by the flanking rules of CommonMark
    (see :func:`_flanking`); every character of such a run is read as a mark. So is one with a
    digit beside it and a character on its other side that Python's Unicode tables do not have, as
    the class of that character is not known.

    :param text: The answer, with the invisible characters already removed.
    :param start: Where the stretch starts in the text; the start of a line.
    :param stop: Where it ends; the start of a line, or None for the end of the text.
    :return: The positions in the text of those underscores, in order.
    """
    end = len(text) if stop is None else stop
    found: list[int] = []
    for run in _UNDERSCORES.finditer(text, start, end):
        before = text[run.start() - 1] if run.start() else " "
        after = text[run.end()] if run.end() < len(text) else " "
        can_open, can_close = _flanking(before, after)
        unknown = _unassigned(before) or _unassigned(after)
        if (after.isdecimal() and (can_open or unknown)) or (
            before.isdecimal() and (can_close or unknown)
        ):
            found.extend(range(run.start(), run.end()))
    return tuple(found)


@dataclass(frozen=True)
class _Lines:
    """The lines of an answer as the panel's parser reads them, and where each stands in the text.

    :ivar read: The lines the parser reads: the answer with the bracket of a ``[n]:`` line escaped.
    :ivar starts: Where each line starts in the answer.
    :ivar size: The length of the answer.
    :ivar escapes: For a line whose bracket was escaped, the column of the backslash added.
    :ivar before: For each line, the first line of the run of lines without a blank one that ends
        right above it (the line itself when the line above is blank or there is none).
    :ivar after: For each line, and one past the last, the first blank line from it on (one past
        the last line when there is none).
    """

    read: list[str]
    starts: list[int]
    size: int
    escapes: dict[int, int]
    before: list[int]
    after: list[int]

    @classmethod
    def of(cls, text: str, neutral: str) -> "_Lines":
        """Split the answer and the text the parser reads, which have the same lines.

        :param text: The answer.
        :param neutral: The text the parser reads (see :func:`neutralise_definitions`).
        :return: The lines.
        """
        read = _NEWLINE.split(neutral)
        written = _NEWLINE.split(text)
        starts = [0, *(found.end() for found in _NEWLINE.finditer(text))]
        # The one change to a line is a backslash put in at the first place the two differ.
        escapes = {
            number: next(
                (i for i, (a, b) in enumerate(zip(line, original, strict=False)) if a != b),
                len(original),
            )
            for number, (line, original) in enumerate(zip(read, written, strict=True))
            if line != original
        }
        # A line of spaces and tabs is blank; a line with any other space (a no-break space) is
        # not, which only makes a stretch wider.
        blank = [not line.strip(" \t") for line in read]
        before = [0] * len(read)
        for number in range(1, len(read)):
            before[number] = number if blank[number - 1] else before[number - 1]
        after = [len(read)] * (len(read) + 1)
        for number in range(len(read) - 1, -1, -1):
            after[number] = number if blank[number] else after[number + 1]
        return cls(read, starts, len(text), escapes, before, after)

    def offset(self, line: int, column: int) -> int:
        """Find where a character of a line the parser reads stands in the answer.

        :param line: The line.
        :param column: The column in the line the parser reads; never that of an added backslash.
        :return: The position in the answer.
        """
        escape = self.escapes.get(line)
        shift = 1 if escape is not None and column > escape else 0
        return self.starts[line] + column - shift

    def stretch(self, first: int, last: int) -> tuple[int, int]:
        """Find the part of the answer that a doubt covers, whole runs of lines.

        The parsers can disagree on where a block ends, so that a paragraph of micromark takes lines
        that markdown-it gives to another block (a line indented by four spaces under a nested
        quote is code for one and a lazy line of the quote's paragraph for the other). A paragraph
        never crosses a blank line, so the lines are widened to the blank lines around them. The
        run each line stands in is worked out once for all lines, so a call takes no time to speak
        of however long the run is.

        :param first: The first line of the doubt.
        :param last: The line after the last, which may be past the end of the answer.
        :return: The positions where the part starts and ends.
        """
        first = self.before[first]
        last = self.after[last] if last < len(self.after) else last
        return self.starts[first], self.starts[last] if last < len(self.starts) else self.size


def _columns(opening: Token, inline: Token, first: int, lines: list[str]) -> list[int] | None:
    """Find where each line of the text of a block stands in its line of the answer.

    The parser takes the text of a block from its lines without the marks of the quotes and items
    around it, the leading blanks of the first line and the trailing blanks of the last, and a
    heading without its ``#`` and a closing sequence of them; a tab at the start of a line may be
    given back as spaces. The rest is the same characters in the same order, so a line of the text,
    stripped, is found at the end of its line of the answer (before trailing blanks), and for an
    ATX heading right after its ``#`` and the blanks that follow.

    :param opening: The token that opens the block.
    :param inline: The inline token of the block, with its text.
    :param first: The line the block starts on.
    :param lines: The lines the parser reads.
    :return: For each line of the text, how far its columns are from those of the line it comes
        from; None when a line cannot be found with certainty, or when the block takes other
        lines than the text has.
    """
    pieces = inline.content.split("\n")
    atx = opening.type == "heading_open" and opening.markup.startswith("#")
    if (inline.map or (0, 0))[1] - first != len(pieces):
        return None
    shifts: list[int] = []
    for number, piece in enumerate(pieces):
        body = piece.strip()
        if not body:
            shifts.append(0)
            continue
        line = lines[first + number]
        if atx:
            # No quote or item mark holds a ``#``, so the first one opens the heading.
            hashes = line.find("#")
            rest = line[hashes + len(opening.markup) :]
            column = len(line) - len(rest.lstrip(" \t"))
            found = hashes >= 0 and line.startswith(body, column)
        else:
            trimmed = line.rstrip()
            column = len(trimmed) - len(body)
            found = column >= 0 and trimmed.endswith(body)
        if not found:
            return None
        shifts.append(column - (len(piece) - len(piece.lstrip())))
    return shifts


def _paired(content: str, env: EnvType) -> list[int] | None:
    """Find the underscores of the text of a block that are emphasis marks.

    A character of a run is a delimiter of its own, and it is a mark when it opens emphasis that
    closes (the parser has set where it ends), or is where one of those ends. So a run of three
    that closes one emphasis leaves two of its characters as text.

    The text is read with the characters classed as micromark classes them (see
    :func:`_as_micromark_reads`), and a block where a run of marks, stars included, is one the
    parsers may pair differently has no exact reading (see :class:`_Run`). Nor has one with a
    backtick and a bracket: a silent scan for the end of a link's text leaves markdown-it a
    note of where the backticks are, which later makes a code span there read as text
    (``_7[`_x`[`_``).

    :param content: The text of one block, as the parser has it.
    :param env: What the block parse collected, the link reference definitions among it.
    :return: The positions in the text of those underscores; None when the block has no exact
        reading.
    """
    if "`" in content and "[" in content:
        return None
    seen = _as_micromark_reads(content)
    runs: list[_Run] = []
    _INLINE.inline.parse(seen, _INLINE, {**env, _SOURCE: seen, _RUNS: runs}, [])
    if any(run.unsure for run in runs):
        return None
    closers: dict[int, set[int]] = {}
    found: list[int] = []
    for run in runs:
        if not run.underscores:
            continue
        if id(run.delimiters) not in closers:
            closers[id(run.delimiters)] = {d.end for d in run.delimiters if d.end >= 0}
        for offset in range(run.length):
            index = run.first + offset
            if run.delimiters[index].end >= 0 or index in closers[id(run.delimiters)]:
                found.append(run.position + offset)
    return found


def _block_marks(
    opening: Token, inline: Token, first: int, lines: _Lines, env: EnvType
) -> list[int] | None:
    """Find the emphasis marks of one block, by their positions in the answer.

    :param opening: The token that opens the block.
    :param inline: The inline token of the block.
    :param first: The line the block starts on.
    :param lines: The lines of the answer.
    :param env: What the block parse collected.
    :return: The positions of the underscores that are marks; None when the block has no exact
        reading, is too long to parse in time or a mark cannot be placed in the answer with
        certainty, and the block is read by :func:`doubtful_underscores`.
    """
    shifts = _columns(opening, inline, first, lines.read)
    if shifts is None or len(inline.content) > _LARGEST_BLOCK:
        return None
    starts = [0, *accumulate(len(piece) + 1 for piece in inline.content.split("\n"))]
    paired = _paired(inline.content, env)
    if paired is None:
        return None
    found: list[int] = []
    for position in paired:
        number = bisect_right(starts, position) - 1
        column = position - starts[number] + shifts[number]
        line = lines.read[first + number]
        if not 0 <= column < len(line) or line[column] != "_":
            return None
        found.append(lines.offset(first + number, column))
    return found


def _restrict(text: str, marks: set[int]) -> tuple[int, ...]:
    """Keep the marks that stand in a run of underscores with a decimal digit beside it.

    :param text: The answer.
    :param marks: The positions of underscores that are marks.
    :return: Those of them whose maximal run of underscores has a digit right before or after it,
        in order.
    """
    runs = [
        (found.start(), found.end())
        for found in _UNDERSCORES.finditer(text)
        if _touches_digit(text, found.start(), found.end())
    ]
    starts = [start for start, _ in runs]
    kept: list[int] = []
    for position in sorted(marks):
        number = bisect_right(starts, position) - 1
        if number >= 0 and position < runs[number][1]:
            kept.append(position)
    return tuple(kept)


def _merged(stretches: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Join the stretches that overlap or touch, so that no character is read twice.

    Widened stretches often are the same run of lines (every indented code block that a heading
    ends), and reading each one over again takes time in proportion to the square of the run.

    :param stretches: The parts of the answer to read, as positions where each starts and ends.
    :return: The same parts as ranges that do not overlap, in order.
    """
    joined: list[tuple[int, int]] = []
    for start, stop in sorted(stretches):
        if joined and start <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(stop, joined[-1][1]))
        else:
            joined.append((start, stop))
    return joined


def emphasis_underscores(text: str) -> tuple[int, ...]:
    """Find the underscores of an answer that the chat panel reads as emphasis marks.

    The panel hides these marks, so the number in ``__7000__`` is shown as a bare 7000. Only a
    run of underscores with a decimal digit right before or after it is looked at, as only such
    a run can hide a number from the check; one inside a word (``a_1``), escaped (``x\\_7\\_``),
    in code or with no mark to pair with (``_7000``) is no emphasis.

    The answer is read in two steps, as the panel reads it. The block parser says what each block
    is and holds, and the inline parse of each block that has such a run pairs its marks, with
    the link reference definitions of the answer, and with the text of a link or an image paired
    by itself. A position in a block is then traced back to the answer.

    The doubt rule (:func:`doubtful_underscores`) reads these places instead, where it is safe to
    read a mark that is not one:

    - from the first line the parsers may read differently on, which is where
      :mod:`list_numbering` stops reading numbering for the same reason, to the end of the answer;
    - an indented code block, which micromark reads as a paragraph in some shapes (a line indented
      by four spaces or a tab under a link reference definition);
    - a line that may hold a piece of a link reference definition, around which the parsers split
      the blocks differently (the panel hides the numeric ones only);
    - a block that has no exact reading (see :func:`_paired`), is too long to parse in time, or
      has a position that cannot be traced back with certainty.

    Each place is widened to the lines between the blank lines around it, because a paragraph of
    micromark can take lines that markdown-it gives to another block.

    The text is encoded first, so that a split surrogate pair (two lone surrogates in a Python
    string) raises :class:`UnicodeEncodeError` wherever it stands, as the parser raises on it in a
    link destination: the inline parse reaches only some of the blocks, and the answer is then
    unreadable in every shape.

    :param text: The answer, with the invisible characters already removed.
    :return: The positions in the answer of those underscores, in order.
    :raises ValueError: When the text holds a lone surrogate (:class:`UnicodeEncodeError`).
    """
    text.encode()
    neutral = neutralise_definitions(text)
    lines = _Lines.of(text, neutral)
    env: EnvType = {}
    tokens = _BLOCKS.parse(neutral, env)
    blocks = [
        (o, i, i.map[0], i.map[1]) for o, i in pairwise(tokens) if i.type == "inline" and i.map
    ]
    unsure = next((n for n, line in enumerate(lines.read) if unsure_line(line)), len(lines.read))
    stretches = [lines.stretch(unsure, len(lines.read))] if unsure < len(lines.read) else []
    stretches.extend(
        lines.stretch(*token.map) for token in tokens if token.type == "code_block" and token.map
    )
    stretches.extend(
        lines.stretch(number, number + 1)
        for number, line in enumerate(lines.read)
        if _DEFINITION.match(line)
    )
    marks: set[int] = set()
    for opening, inline, first, last in blocks:
        if last > unsure or not any(
            _touches_digit(inline.content, run.start(), run.end())
            for run in _UNDERSCORES.finditer(inline.content)
        ):
            continue
        found = _block_marks(opening, inline, first, lines, env)
        if found is None:
            stretches.append(lines.stretch(first, last))
        else:
            marks.update(found)
    for start, stop in _merged(stretches):
        marks.update(doubtful_underscores(text, start, stop))
    return _restrict(text, marks)

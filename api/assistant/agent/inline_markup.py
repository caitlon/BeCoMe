"""Read the inline markup of a paragraph of an assistant answer, as the chat panel's parser does.

The number check needs to know which characters of an answer are markup, for example whether a star
before a minus closes emphasis. That follows from one walk over a paragraph or a heading in the
order it is written, by CommonMark's rules: a backslash, a code span, a tag and an autolink take the
characters inside them, and a link takes its target. The walk pairs no emphasis; it gives the runs
that may.

The entry is :func:`read_paragraphs`. :func:`without_prefixes` prepares the text for
:func:`inline_markup`, which reads one paragraph.
"""

import re
from bisect import bisect_left
from collections.abc import Collection, Iterable, Iterator
from functools import lru_cache
from typing import Literal, NamedTuple

from api.assistant.agent.list_numbering import (
    InlineBlock,
    as_label,
    definition_labels,
    inline_ranges,
    line_ranges,
    without_numeric_definitions,
)

# The quote and list marks that start a block, and a quote mark that starts another line of it.
_BLOCK_PREFIX = re.compile(r"(?:[ \t]*(?:>|(?:[-+*]|[0-9]{1,9}[.)])[ \t]))+")
_QUOTE_MARK = re.compile(r"([ \t]*)>")
# What the walk stops at: a backslash and the punctuation it escapes, the backticks of a code span,
# the brackets of a link or an image, an angle bracket, or an emphasis run.
_TOKEN = re.compile(r"\\[!-/:-@\[-`{-~]|`+|!?\[|[<\]]|\*+|_+")
_TICKS = re.compile(r"`+")
# An autolink, whose brackets the panel does not show, or a tag, which it shows as written. The
# blanks are those of CommonMark, where a no-break space is none. An address holds no ``!``: the
# panel's parser takes none, though CommonMark allows it.
_DOMAIN = r"[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?"
_TAG = re.compile(
    rf"""<(?:([A-Za-z][A-Za-z0-9+.\-]{{1,31}}:[^\x00-\x20\x7f<>]*
      |[A-Za-z0-9_.\#$%&'*+/=?^`{{|}}~\-]+@{_DOMAIN}(?:\.{_DOMAIN})*)
    |[A-Za-z][A-Za-z0-9\-]*
      (?:[ \t\n]+[A-Za-z_:][A-Za-z0-9_.:\-]*
        (?:[ \t\n]*=[ \t\n]*(?:[^ \t\n"'=<>`][^ \t\n"'=<>`/]*+|'[^']*'|"[^"]*"))?)*[ \t\n]*/?
    |/[A-Za-z][A-Za-z0-9\-]*[ \t\n]*)>""",
    re.VERBOSE,
)
# The other raw HTML: how it opens, how many of the opening characters may belong to its end
# (``<!-->`` is a whole comment), and how it ends.
_RAW_HTML = (
    (re.compile(r"<!--"), 2, "-->"),
    (re.compile(r"<\?"), 0, "?>"),
    (re.compile(r"<!\[CDATA\["), 0, "]]>"),
    (re.compile(r"<![A-Za-z]"), 0, ">"),
)
# The target of a link: an address, in angle brackets or with parentheses nested in it, then a
# title. The blanks are possessive, so that a long run of them is read once. A title in parentheses
# may hold open ones, so it is bounded: many that never close would each be read to the end.
_PART = r"\\[^ \t\n]?+|[^ \t\n()\\]"
_NESTED = rf"\((?:{_PART})*+\)"
for _ in range(31):  # the panel's parser takes 32 levels
    _NESTED = rf"\((?:{_PART}|{_NESTED})*+\)"
_TARGET = re.compile(
    rf"""\([ \t\n]*+
    (?:(?:<(?:\\.|[^<>\n\\])*>|(?!<)(?:{_PART}|{_NESTED})+)
      (?:[ \t\n]++(?:"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*'
        |\((?:\\[\s\S]|[^)\\]){{0,4000}}+\)))?
    )?[ \t\n]*+\)""",
    re.VERBOSE,
)
# The most characters a label may hold, so that nested brackets are not all looked up.
_LABEL_LENGTH = 999
# The label that follows the text of a reference link.
_LABEL = re.compile(rf"\[((?:\\[\[\]\\]|[^\[\]]){{1,{_LABEL_LENGTH}}}+)\]")


class Markup(NamedTuple):
    """One piece of inline markup.

    :ivar kind: ``literal`` for an escaped character, a code span or raw HTML, which the panel shows
        without reading what is inside; ``autolink``; ``link`` or ``image``, given when it closes,
        so after the markup in its text; ``run`` for the stars or underscores that may be emphasis.
    :ivar start: Index of its first character.
    :ivar end: Index after its last character.
    :ivar text_end: Index of the ``]`` that ends the text of a link or an image, else 0.
    """

    kind: Literal["literal", "autolink", "link", "image", "run"]
    start: int
    end: int
    text_end: int = 0


class Paragraphs(NamedTuple):
    """The inline markup of a whole text.

    :ivar text: The text, with blanks for the quote and list marks before the lines of paragraphs,
        and a comma for the first bracket of a numeric definition, which the panel shows as text.
    :ivar markup: The markup of each paragraph and heading, in order.
    """

    text: str
    markup: tuple[tuple[Markup, ...], ...]


@lru_cache(maxsize=32)
def read_paragraphs(text: str, by_line: bool = False) -> Paragraphs:
    """Read the inline markup of every paragraph and heading of a text.

    :param text: The answer, with the invisible characters already removed.
    :param by_line: Whether to read each line on its own instead, code and HTML included, for a text
        in which the panel may see other paragraphs.
    :return: The markup, with the links that the labels of the text may make. A text that
        markdown-it cannot read (a lone surrogate) has none, unless it is read by line.
    """
    blocks = line_ranges(text) if by_line else inline_ranges(text)
    labels = definition_labels(text)
    unmarked = without_prefixes(without_numeric_definitions(text), blocks)
    return Paragraphs(
        unmarked,
        tuple(tuple(inline_markup(unmarked, each.start, each.end, labels)) for each in blocks),
    )


def without_prefixes(text: str, blocks: Iterable[InlineBlock]) -> str:
    """Put blanks in place of the quote and list marks before the lines of paragraphs.

    The panel's parser takes those marks away before it reads a paragraph, so a ``>`` that starts
    a line of a quote ends no tag, and a star after it stands at the start of its line. Only the
    first line of a block can hold list marks. A later one holds no more quote marks than there are
    quotes around the block, and one that is indented four columns or more past its place is text.

    :param text: The text.
    :param blocks: The paragraphs and headings.
    :return: A text of the same length.
    """
    chars = list(text)
    for start, stop, quotes in blocks:
        prefix = _BLOCK_PREFIX.match(text, start, stop)
        if prefix is None:
            continue
        chars[start : prefix.end()] = " " * (prefix.end() - start)
        # The columns that may stand before each quote mark: the blank that belongs to the mark on
        # its left, the list items it stands in, and three more.
        rooms = [min(place, 1) + columns + 3 for place, columns in enumerate(quotes)]
        while rooms and (start := text.find("\n", start, stop) + 1):
            at = start
            for room in rooms:
                mark = _QUOTE_MARK.match(text, at, stop)
                # A tab goes on to the next column of four, counted from the start of the line.
                if (
                    mark is None
                    or _width(text[start : mark.end(1)]) - _width(text[start:at]) > room
                ):
                    break
                at = mark.end()
            chars[start:at] = " " * (at - start)
    return "".join(chars)


def _width(text: str) -> int:
    """Count the columns that the start of a line takes."""
    return len(text.expandtabs(4))


def inline_markup(
    text: str, start: int, stop: int, labels: Collection[str] = ()
) -> Iterator[Markup]:
    """Read the inline markup of one paragraph or heading.

    :param text: The text, with blanks for its quote and list marks.
    :param start: Where the block starts.
    :param stop: Where it ends.
    :param labels: What the definitions of the text define (see :func:`definition_labels`).
    :return: Its markup, in order of where each piece ends.
    """
    return _Walk(text, start, stop, labels).pieces()


class _Walk:
    """A walk over one block, which knows where it stands and which brackets are open."""

    def __init__(self, text: str, start: int, stop: int, labels: Collection[str]) -> None:
        """Start before the first character of the block; the parameters are its caller's."""
        self._text = text
        self._position = start
        self._stop = stop
        self._labels = labels
        self._ticks: dict[int, list[int]] = {}
        for found in _TICKS.finditer(text, start, stop):
            self._ticks.setdefault(len(found[0]), []).append(found.start())
        self._brackets: list[int] = []  # Where a link or an image may have started.
        self._link_end = 0  # No bracket before the last link opens another one.
        self._missing: set[str] = set()  # The ends of raw HTML that the rest does not hold.

    def pieces(self) -> Iterator[Markup]:
        """Walk to the end of the block."""
        while token := _TOKEN.search(self._text, self._position, self._stop):
            at, self._position = token.span()
            mark = self._text[at]
            if mark in "*_":
                yield Markup("run", at, self._position)
            elif mark == "\\":
                yield Markup("literal", at, self._position)
            elif mark in "![":
                self._brackets.append(at)
            elif piece := self._enclosed(mark, at):
                self._position = piece.end
                yield piece

    def _enclosed(self, mark: str, at: int) -> Markup | None:
        """Read what a backtick or an angle bracket opens, or what a square bracket closes."""
        if mark == "`":
            return self._code_span(at)
        return self._raw(at) if mark == "<" else self._link(at)

    def _code_span(self, at: int) -> Markup | None:
        """Read a code span, which as many backticks close as open it."""
        size = self._position - at
        starts = self._ticks.get(size, [])
        later = bisect_left(starts, self._position)
        return Markup("literal", at, starts[later] + size) if later < len(starts) else None

    def _raw(self, at: int) -> Markup | None:
        """Read a tag, an autolink, or a comment and the like."""
        tag = _TAG.match(self._text, at, self._stop)
        if tag:
            return Markup("autolink" if tag[1] else "literal", at, tag.end())
        for opening, shared, closing in _RAW_HTML:
            opened = opening.match(self._text, at, self._stop)
            if opened and closing not in self._missing:
                end = self._text.find(closing, opened.end() - shared, self._stop)
                if end >= 0:
                    return Markup("literal", at, end + len(closing))
                self._missing.add(closing)
        return None

    def _link(self, at: int) -> Markup | None:
        """Read the link or the image that a closing bracket ends, with what follows it."""
        if not self._brackets:
            return None
        start = self._brackets.pop()
        is_image = self._text[start] == "!"
        if start < self._link_end and not is_image:
            return None  # A link holds no other link.
        end = self._target_end(start + 1 + is_image, at)
        if end is None:
            return None
        if not is_image:
            self._link_end = end
        return Markup("image" if is_image else "link", start, end, at)

    def _target_end(self, start: int, at: int) -> int | None:
        """Find where a link ends whose text lies between two brackets, or None when it is none.

        :param start: Where the text of the link starts.
        :param at: Index of its closing bracket.
        :return: The end of an inline target (``[x](u)``), of a defined label (``[x][r]``), of the
            empty label (``[r][]``) or of the text, when that is a defined label itself (``[r]``).
        """
        after = self._position
        if target := _TARGET.match(self._text, after, self._stop):
            return target.end()
        if not self._labels:
            return None
        label = _LABEL.match(self._text, after, self._stop)
        if label and as_label(label[1]) in self._labels:
            return label.end()
        if at - start > _LABEL_LENGTH or as_label(self._text[start:at]) not in self._labels:
            return None
        if not self._text.startswith("[", after, self._stop):
            return after
        return after + 2 if self._text.startswith("[]", after, self._stop) else None

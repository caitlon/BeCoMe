"""How an assistant answer numbers its lists and titles, as the chat panel is expected to show them.

The panel renders an answer with react-markdown (micromark, CommonMark) and numbers an ordered
list itself. The number check must not take such a number for a quantity. This module reads the
block structure of an answer with markdown-it, which follows CommonMark as micromark does, and
says which numbers at the start of a line are list numbering or the number of a title. It reads
with markdown-it alone: where micromark reads a line differently, a number can be read as
numbering that the panel shows as text.

Two rules bound what such a shape can hide. An item after the first is numbering only when its
number is 1, equals the number the panel shows there (the number of the list's first item plus
the item's index) or repeats the item before it; the first item is numbering only when its number
is 1 or goes on from the last list at the same place. So the only numbers the reader can skip
wrongly are numbers equal to their place in a list or a chain.

The one entry is :func:`break_ranges`.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from itertools import pairwise

from markdown_it import MarkdownIt
from markdown_it.token import Token

# The block structure of an answer, read as the chat panel reads it: CommonMark, as micromark
# (react-markdown) parses it, so that a number is list numbering exactly where the panel shows a
# list.
_MARKDOWN = MarkdownIt("commonmark")
_NEWLINE = re.compile(r"\r\n|\r|\n")
# What may stand in front of a list marker on its line (the indentation, the ``>`` of a block quote)
# and the two kinds of marker the CommonMark parser reads there: a bullet, and an ordered marker of
# one to nine digits. A marker ends at a space, a tab or the end of its line.
_BEFORE_MARKER = re.compile(r"[ \t>]*")
_BULLET_MARKER = re.compile(r"[-+*](?=[ \t]|\Z)")
_ORDERED_MARKER = re.compile(r"([0-9]{1,9})([.)])(?=[ \t]|\Z)")
_BLANKS_AFTER_MARKER = re.compile(r"[ \t]*")
_HEADING_PREFIX = re.compile(r"#{1,6}[ \t]*")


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
    """

    ordered: bool
    chain: tuple[int, int]
    start: int = 0
    items: int = 0
    previous: int = 0
    numbering: bool = False
    dated: bool = False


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
    list items around it, not the item it sits in; ``.`` and ``)`` lists share one. The last
    number of a list the panel shows is its first number plus its items less one.

    So a number is skipped only where it is 1, continues a chain, repeats the number before it, or
    is its place counted from the first number of its list, and that first number is itself checked
    unless it is 1 or continues a chain: a list that opens at 2024 has its 2024 checked, and the
    2025 and 2026 after it, which the panel shows as its second and third items, are skipped.

    A list whose first marker starts a dotted date (``1. 5. 2027``) is left whole for the date step
    and sets no count.

    :ivar items: The items that start on each line, left to right.
    """

    def __init__(self, tokens: list[Token], lines: list[str], date: re.Pattern[str]) -> None:
        self.tokens = tokens
        self.lines = lines
        self.date = date
        self.items: defaultdict[int, list[_ListItem]] = defaultdict(list)
        self.lists: list[_OpenList] = []
        self.shown: dict[tuple[int, int], int] = {}
        self.quotes = self.depth = 0

    def read(self) -> dict[int, list[_ListItem]]:
        """Read every token.

        :return: The items by line.
        """
        for token in self.tokens:
            self._token(token)
        return self.items

    def _token(self, token: Token) -> None:
        kind = token.type
        if kind == "blockquote_open":
            self.quotes += 1
        elif kind == "blockquote_close":
            self.quotes -= 1
        elif kind in ("ordered_list_open", "bullet_list_open"):
            ordered = kind == "ordered_list_open"
            self.lists.append(_OpenList(ordered, (self.quotes, self.depth)))
        elif kind in ("ordered_list_close", "bullet_list_close"):
            self._close_list()
        elif kind == "list_item_open":
            self._open_item(token)
        elif kind == "list_item_close":
            self.depth -= 1

    def _close_list(self) -> None:
        finished = self.lists.pop()
        if finished.numbering and not finished.dated:
            self.shown[finished.chain] = finished.start + finished.items - 1

    def _open_item(self, token: Token) -> None:
        self.depth += 1
        current = self.lists[-1]
        numbering = current.ordered and self._numbering(current, int(token.info))
        if token.map:
            line = token.map[0]
            item = _ListItem(current.ordered, token.markup, token.info, numbering)
            if current.ordered and current.items == 1:
                current.dated = self._starts_date(line, item)
            self.items[line].append(item)

    def _starts_date(self, line: int, item: _ListItem) -> bool:
        """Tell whether a dotted date starts at the marker of an item, walking its line."""
        text = self.lines[line]
        position = _skip(_BEFORE_MARKER, text, 0)
        start = position
        for previous in [*self.items.get(line, ()), item]:
            found = _match_item(text, position, previous)
            if found is None:
                return False
            start, position = found.start(), _skip(_BEFORE_MARKER, text, found.end())
        return bool(self.date.match(text, start))

    def _numbering(self, current: _OpenList, number: int) -> bool:
        """Tell whether the marker of an ordered item is numbering, and count the item."""
        if current.items == 0:
            current.start = number
            last = self.shown.get(current.chain)
            current.numbering = number == 1 or (last is not None and number in (last, last + 1))
            numbering = current.numbering
        else:
            numbering = number in (1, current.start + current.items, current.previous)
        current.previous = number
        current.items += 1
        return numbering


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


def _titles(tokens: list[Token]) -> dict[int, _TitleBlock]:
    """Find the blocks that could start with the number of a title, by the line each starts on.

    A title is the first line of a paragraph or a heading (ATX or setext) as the parser reads the
    block. A line that joins a paragraph (``1. a`` and ``2. b`` and then ``**3.** Million``) is no
    block start and stays text.

    :param tokens: The block tokens of the answer (see :func:`_ordered_markers`).
    :return: The blocks, with their text.
    """
    blocks: dict[int, _TitleBlock] = {}
    for token, inline in pairwise(tokens):
        if token.type not in ("paragraph_open", "heading_open") or not token.map:
            continue
        children = [c for c in inline.children or [] if c.type != "text" or c.content]
        blocks[token.map[0]] = _TitleBlock(inline.content, token.type == "heading_open", children)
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
            if depth == 0:
                return True
        elif child.type in ("softbreak", "hardbreak"):
            return False
    return True


def _title_number(block: _TitleBlock) -> tuple[int, str] | None:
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
    text starts on the next line, as after a hard break or a backslash at the end of the line), and
    a bare
    ``1. Title`` in a paragraph opens a list instead. The text after the number is read as the
    block holds it, with the marks of the emphasis that closes right after the number taken off,
    not as the parser trims the line, because the panel shows what stands there: a no-break space
    after ``1.`` makes it part of a word.

    :param block: The paragraph or heading.
    :return: How many characters of emphasis come before the number and the number as written;
        None for no title number.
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
    found = _ORDERED_MARKER.match(children[index].content)
    if not found:
        return None
    ends = found.end() == len(children[index].content)
    closing = _closing_marks(children, index + 1) if ends else 0
    tail = block.content[offset + len(found[0]) + closing :].split("\n", 1)[0]
    text = tail.rstrip().removesuffix("\\")
    if tail[:1] not in (" ", "\t") or all(char in "*_" or char.isspace() for char in text):
        return None
    return offset, found[1]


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
        self.last_title: int | None = None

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
        if self.date.match(line, start):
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
                if self.date.match(line, found.start()):
                    return None
            position = _skip(_BEFORE_MARKER, line, found.end())
        return position

    def _title(self, number: int, block: _TitleBlock, position: int) -> None:
        line = self.lines[number]
        position = _skip(_HEADING_PREFIX, line, position)
        if not line.startswith(block.content.split("\n", 1)[0], position):
            return
        read = _title_number(block)
        if read is None:
            return
        offset, digits = read
        value = int(digits)
        last = self.last_title
        counted = value == 1 or (last is not None and value in (last, last + 1))
        start = position + offset
        if counted and not self.date.match(line, start):
            self.last_title = value
        self._add(number, start, start + len(digits) + 1, counted)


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

    The parser says which lines start a list item and which start a paragraph or heading; the
    markers of a line are then found by walking it: the indentation and the ``>`` of block quotes,
    a bullet or an ordered marker for each item that starts on the line (``1. 2. x`` is two
    items), then the marks of a heading and the title's number. A marker the walk does not find as
    the parser reported it ends the walk of its line, so a doubt leaves a number checked. A title
    number is numbering by the rule of a list's first number, on a chain of its own that only a
    title that counted moves, so a number the check reports never makes the next one numbering,
    and neither does a number kept whole because a dotted date starts at it (``## 1. 2. 2027``).
    There is one title chain for the whole answer, whatever the titles sit in, and a list chain
    is keyed by the number of quotes and of items around a list, not by the item it sits in; both
    are design choices, bounded by the rules in :class:`_ListReader`. A number the parser reads as
    text is no marker: a line joined to the paragraph before it, ``(3)``, a full-width digit, a
    number in code or in an HTML block.

    :param text: The answer, with the invisible characters already removed.
    :param ordinal: The pattern of a Czech ordinal (see :func:`break_ranges`).
    :param date: The pattern of a dotted date (see :func:`break_ranges`).
    :return: The markers, in order and apart.
    """
    lines = _NEWLINE.split(text)
    starts = [0, *(found.end() for found in _NEWLINE.finditer(text))]
    tokens = _MARKDOWN.parse(text)
    items = _ListReader(tokens, lines, date).read()
    titles = _titles(tokens)
    reader = _MarkerReader(lines, starts, ordinal, date)
    for number in sorted(items.keys() | titles.keys()):
        reader.read_line(number, items.get(number, []), titles.get(number))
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

    This is the one entry of the module. The number check reads numbers in an answer that a chat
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

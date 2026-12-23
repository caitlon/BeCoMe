"""Find the character references of an assistant answer that the chat panel decodes.

The panel shows ``&#55;000`` as 7000 and ``&minus;5`` as a minus sign and a 5, but shows a
reference as it is written in code, in an HTML block, inside a tag or an autolink, and after a
backslash. This module says which references are decoded, and to what. markdown-it, which reads the
blocks here, and the panel's parser read a few odd shapes differently, so the caller may ask for
every reference as well, and check both readings.

The entries are :func:`find_references`, :func:`as_shown`, which writes a whole text with its
references decoded and without the characters that render as nothing, and
:class:`InvisibleReferenceFilter` with :func:`remove_invisible_references`, which take out of an
answer the references to those characters, piece by piece or in one go.
"""

import re
import unicodedata
from collections.abc import Iterator
from html.entities import html5
from typing import NamedTuple

from api.assistant.agent.inline_markup import read_paragraphs
from api.assistant.agent.list_numbering import literal_ranges
from api.utils.invisible import strip_invisible

# A reference as CommonMark defines it: it ends in a semicolon, and holds one to seven decimal
# digits, one to six hexadecimal ones, or a name.
_REFERENCE = re.compile(r"&(?:#([0-9]{1,7})|#[xX]([0-9a-fA-F]{1,6})|([A-Za-z0-9]{1,31}));")
# What a number that stands for no character is shown as.
_REPLACEMENT = "\ufffd"
_LAST_CODE_POINT = 0x10FFFF
# A line that opens a block of HTML for the panel and a paragraph for markdown-it, which wants a
# capital letter there. Where that block ends is not looked for.
_LOWER_DECLARATION = re.compile(r"^[ \t>*+\-0-9.)]*<![a-z]", re.MULTILINE)
# A reference to a number that is not finished.
_UNFINISHED_NUMBER = re.compile(r"&#(?:[0-9]{0,7}|[xX][0-9a-fA-F]{0,6})")
# What may follow "&" in a name whose characters strip_invisible changes, before its ";".
_NAME_PREFIXES = frozenset(
    name[:length]
    for name, characters in html5.items()
    if name.endswith(";") and strip_invisible(characters) != characters
    for length in range(len(name))
)
# The most characters an unfinished reference that may change something holds: "&" and the longest
# such name. One to a number is shorter.
_CONTEXT = 1 + max(map(len, _NAME_PREFIXES))


class Reference(NamedTuple):
    """A character reference that the panel decodes.

    :ivar start: Index of its ``&``.
    :ivar end: Index after its ``;``.
    :ivar shown: What it is shown as, one character or two.
    """

    start: int
    end: int
    shown: str


def find_references(text: str, *, every: bool = False) -> list[Reference]:
    """Find the references of a text that the panel decodes, in order.

    :param text: The answer, with the invisible characters already removed.
    :param every: Whether to give those too that are shown as they are written, and those to a
        character that changes the direction of text.
    :return: Each reference with what it is shown as. An unknown name is no reference.
    """
    found = [
        Reference(match.start(), match.end(), shown)
        for match in _REFERENCE.finditer(text)
        if (shown := _decoded(match)) and (every or not _turns_text(shown[0]))
    ]
    if every or not found:
        return found
    literal = bytearray(len(text))
    for start, end in _literal_ranges(text):
        literal[start:end] = b"\x01" * (end - start)
    return [each for each in found if not literal[each.start]]


def as_shown(text: str) -> str:
    """Write a text as the panel shows its characters.

    Every reference is decoded, one the panel shows as written too, and each only once, so
    ``&amp;#90;`` becomes ``&#90;``.

    :param text: Any text.
    :return: The text with its references decoded and without invisible characters.
    """
    # An invisible character can stand inside a reference, and a reference can decode to one.
    cleaned = strip_invisible(text)
    if "&" not in cleaned:
        return cleaned
    pieces: list[str] = []
    end = 0
    for reference in find_references(cleaned, every=True):
        pieces += (cleaned[end : reference.start], reference.shown)
        end = reference.end
    pieces.append(cleaned[end:])
    return strip_invisible("".join(pieces))


class InvisibleReferenceFilter:
    """Removes the references to invisible characters from an answer as its pieces arrive.

    A reference whose characters :func:`~api.utils.invisible.strip_invisible` leaves stays as it
    was written. One that it changes goes, wherever it stands, in code, in HTML or after a
    backslash too: it is replaced by nothing, by a space when the characters are whitespace, or by
    the visible characters when a name has some. Taking one out could complete another around it
    (``&#8&#8203;203;``), so where the text before it could still become a reference that changes
    something, it leaves a space. Text is held back only while it may still become such a
    reference. The pieces let out joined are exactly :func:`remove_invisible_references` of the
    whole text, however it was cut, in time that grows with its length.

    :param keeps_apart: Whether a removed reference leaves U+FFFD in place of nothing or a space.
        A wrapper tag and a citation may hold blanks but not that character, so the text on its
        two sides cannot read as one of those.
    """

    def __init__(self, *, keeps_apart: bool = False) -> None:
        """Start with no text read and none let out."""
        self._keeps_apart = keeps_apart
        self._held = ""  # The end of the text read that may still become a reference.
        self._tail = ""  # The last _CONTEXT characters let out.

    def feed(self, piece: str) -> str:
        """Take the next piece of the answer.

        :param piece: The text that arrived, without invisible characters.
        :return: The text that can now be shown, empty while it is held back.
        """
        text = self._held + piece
        cut = _unfinished_at(text)
        self._held = text[cut:]
        return self._clean(text[:cut])

    def finish(self) -> str:
        """Release what is still held back, once the whole answer has been fed.

        :return: The rest of the answer. An unfinished reference stays as written.
        """
        held, self._held = self._held, ""
        return self._clean(held)

    def _clean(self, text: str) -> str:
        """Replace the references of a text that change what is shown."""
        pieces: list[str] = []
        end = 0
        for match in _REFERENCE.finditer(text):
            decoded = _decoded(match)
            if decoded is None or (cleaned := strip_invisible(decoded)) == decoded:
                continue
            self._let(pieces, text[end : match.start()])
            if not cleaned.strip() and self._keeps_apart:
                cleaned = _REPLACEMENT
            # A space, never a line break, which would change the blocks of the markdown.
            elif cleaned.isspace() or (
                not cleaned and _unfinished_at(self._tail) < len(self._tail)
            ):
                cleaned = " "
            self._let(pieces, cleaned)
            end = match.end()
        self._let(pieces, text[end:])
        return "".join(pieces)

    def _let(self, pieces: list[str], text: str) -> None:
        """Add text to what is let out, keeping the end of it."""
        pieces.append(text)
        self._tail = (self._tail + text[-_CONTEXT:])[-_CONTEXT:]


def remove_invisible_references(text: str, *, keeps_apart: bool = False) -> str:
    """Remove the references to invisible characters from a whole text.

    :param text: The answer, with the invisible characters already removed.
    :param keeps_apart: Whether a removed reference leaves U+FFFD.
    :return: The text as :class:`InvisibleReferenceFilter` lets it out.
    """
    words = InvisibleReferenceFilter(keeps_apart=keeps_apart)
    return words.feed(text) + words.finish()


def _unfinished_at(text: str) -> int:
    """Find the end of a text that may still become a reference that changes something.

    :param text: Any text.
    :return: Where the ``&`` of that end is, or the length of the text when it has no such end.
    """
    start = text.rfind("&")
    if start >= 0 and (
        _UNFINISHED_NUMBER.fullmatch(text, start) or text[start + 1 :] in _NAME_PREFIXES
    ):
        return start
    return len(text)


def _turns_text(char: str) -> bool:
    """Tell whether a format character changes the direction of the text around it.

    Between two digits it may turn them around or leave them one number, so it is read both ways: as
    it is written, and decoded when every reference is asked for. The format characters that do not
    turn the text (a soft hyphen, a zero-width space) are boundary neutral.
    """
    return unicodedata.category(char) == "Cf" and unicodedata.bidirectional(char) != "BN"


def _decoded(match: re.Match[str]) -> str | None:
    """Decode a reference as micromark does.

    The null character, most controls, the surrogates, the noncharacters and the numbers past the
    last code point become U+FFFD. ``html.unescape`` shows some of them as another character or as
    nothing.

    :param match: A match of ``_REFERENCE``.
    :return: The characters, or None for a name HTML does not know.
    """
    decimal, hexadecimal, name = match.groups()
    if name is not None:
        return html5.get(f"{name};")
    code = int(decimal) if decimal is not None else int(hexadecimal, 16)
    unsafe = (
        code < 0x09
        or code == 0x0B
        or 0x0E <= code <= 0x1F
        or 0x7F <= code <= 0x9F
        or 0xD800 <= code <= 0xDFFF
        or 0xFDD0 <= code <= 0xFDEF
        or code & 0xFFFE == 0xFFFE
        or code > _LAST_CODE_POINT
    )
    return _REPLACEMENT if unsafe else chr(code)


def _literal_ranges(text: str) -> Iterator[tuple[int, int]]:
    """Find the ranges of a text in which the panel shows a reference as it is written.

    :param text: The answer. One the parser cannot read has none.
    :return: ``(start, end)`` ranges: all that follows a line that only the panel takes for HTML,
        the blocks of code and HTML, then for each paragraph and heading an escaped ``&``, the code
        spans, the tags and the autolinks.
    """
    try:
        blocks = literal_ranges(text)
        paragraphs = read_paragraphs(text).markup
    except ValueError:  # a lone surrogate
        return
    if lower := _LOWER_DECLARATION.search(text):
        yield lower.start(), len(text)
    yield from blocks
    for paragraph in paragraphs:
        for piece in paragraph:
            if piece.kind in ("literal", "autolink"):
                yield piece.start, piece.end

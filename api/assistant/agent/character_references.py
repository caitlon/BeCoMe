"""Find the character references of an assistant answer that the chat panel decodes.

The panel shows ``&#55;000`` as 7000 and ``&minus;5`` as a minus sign and a 5, but shows a
reference as it is written in code, in an HTML block, inside a tag or an autolink, and after a
backslash. This module says which references are decoded, and to what. markdown-it, which reads the
blocks here, and the panel's parser read a few odd shapes differently, so the caller may ask for
every reference as well, and check both readings.

The entry is :func:`find_references`.
"""

import re
import unicodedata
from collections.abc import Iterator
from html.entities import html5
from typing import NamedTuple

from api.assistant.agent.inline_markup import inline_markup, without_prefixes
from api.assistant.agent.list_numbering import inline_ranges, literal_ranges

# A reference as CommonMark defines it: it ends in a semicolon, and holds one to seven decimal
# digits, one to six hexadecimal ones, or a name.
_REFERENCE = re.compile(r"&(?:#([0-9]{1,7})|#[xX]([0-9a-fA-F]{1,6})|([A-Za-z0-9]{1,31}));")
# What a number that stands for no character is shown as.
_REPLACEMENT = "\ufffd"
_LAST_CODE_POINT = 0x10FFFF
# A line that opens a block of HTML for the panel and a paragraph for markdown-it, which wants a
# capital letter there. Where that block ends is not looked for.
_LOWER_DECLARATION = re.compile(r"^[ \t>*+\-0-9.)]*<![a-z]", re.MULTILINE)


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
        paragraphs = inline_ranges(text)
    except ValueError:  # a lone surrogate
        return
    if lower := _LOWER_DECLARATION.search(text):
        yield lower.start(), len(text)
    yield from blocks
    unmarked = without_prefixes(text, paragraphs)
    for paragraph in paragraphs:
        for piece in inline_markup(unmarked, *paragraph):
            if piece.kind in ("literal", "autolink"):
                yield piece.start, piece.end

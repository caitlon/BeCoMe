"""What one character reference (``&#55;``, ``&minus;``) is shown as by the chat panel.

A module of its own, so that both the reader of lists and the finder of references can use it. Where
the panel decodes a reference is for :mod:`api.assistant.agent.character_references` to say.
"""

import re
from html.entities import html5

# A reference as CommonMark defines it: it ends in a semicolon, and holds one to seven decimal
# digits, one to six hexadecimal ones, or a name.
REFERENCE = re.compile(r"&(?:#([0-9]{1,7})|#[xX]([0-9a-fA-F]{1,6})|([A-Za-z0-9]{1,31}));")
# What a number that stands for no character is shown as.
REPLACEMENT = "\ufffd"
_LAST_CODE_POINT = 0x10FFFF


def decode_reference(match: re.Match[str]) -> str | None:
    """Decode a reference as micromark does.

    The null character, most controls, the surrogates, the noncharacters and the numbers past the
    last code point become U+FFFD. ``html.unescape`` shows some of them as another character or as
    nothing.

    :param match: A match of ``REFERENCE``.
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
    return REPLACEMENT if unsafe else chr(code)

"""Sanitization of user text for input validation: invisible characters and HTML tags.

The result is plain text. Tags are stripped, but ``&``, ``<`` and ``>`` stay as typed instead
of becoming ``&amp;``, ``&lt;`` and ``&gt;``. No page, export or e-mail renders this text as
HTML: React renders it as text nodes, the PDF renderer escapes it, the assistant's context
cleaning removes angle brackets, and e-mails do not carry these fields. Escaping on the way in
both showed ``R&D`` as ``R&amp;D`` and let the stored value outgrow the field's length cap.
"""

import html
import re
from html.parser import HTMLParser
from typing import override

from api.utils.invisible import strip_invisible

# One pass can expose a tag that the first one hid (``<scr<b>ipt>`` becomes ``ipt>``,
# ``<<b>b>`` becomes ``<b>``). Every pass that changes the text shortens it, so the loop
# ends; the limit only bounds the work on input built to make it long.
_MAX_PASSES = 5

# `</` before anything but a letter or `>` opens no tag (`I </3 maths`). The HTML standard reads
# it as a comment that runs to the next `>`, which would take the words in between with it.
_NO_END_TAG = re.compile(r"<(?=/[^a-zA-Z>])")

# A browser starts a new line at these elements, so the start tag of one leaves a line break
# and the words on both sides of it stay apart.
_BLOCK_ELEMENTS = frozenset(
    {
        *("address", "article", "aside", "blockquote", "dd", "details", "dialog", "div", "dl"),
        *("dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4"),
        *("h5", "h6", "header", "hgroup", "hr", "li", "main", "nav", "ol", "p", "pre"),
        *("section", "table", "ul"),
    }
)


class _TagStripper(HTMLParser):
    """Collects the text of a document whose every ``&`` is escaped, without its markup."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._parts: list[str] = []
        self._seen_tag = False

    @override
    def set_cdata_mode(self, elem: str, *, escapable: bool = False) -> None:
        """Read the content of every element as markup, that of ``script`` and ``style`` too.

        Their own tags go, which makes what they hold markup. Read as plain text, each such
        element inside another would take a pass of its own.
        """

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Drop a start tag; a block element after another tag leaves a line break."""
        if self._seen_tag and tag in _BLOCK_ELEMENTS:
            self._parts.append("\n")
        self._seen_tag = True

    @override
    def handle_endtag(self, tag: str) -> None:
        """Drop an end tag."""
        self._seen_tag = True

    @override
    def handle_data(self, data: str) -> None:
        """Keep text."""
        self._parts.append(data)

    @override
    def handle_entityref(self, name: str) -> None:
        """Keep an entity as it is written."""
        self._parts.append(f"&{name};")

    def strip(self, escaped: str) -> str:
        """Return the text of ``escaped`` without tags, comments and declarations.

        An unfinished tag at the end is text: a ``<`` with no ``>`` after it opens no tag, so
        ``a <b``, ``a <b `` and ``a <b c="d`` come back whole. The parser stops there and leaves
        that end unread. When a ``>`` does follow, inside a quote that never closes, the end is
        dropped, because it may hold whole tags. So is an unclosed comment or declaration.

        :param escaped: Text whose every ``&`` is written ``&amp;``
        :return: The text that is left, still escaped
        """
        self.feed(escaped)
        rest = self.rawdata
        if ">" in rest or rest.startswith(("<!", "<?")):
            rest = ""
        return "".join(self._parts) + rest


def _strip_tags_once(text: str) -> str:
    """Strip the tags of one pass and return the characters the user typed around them.

    :param text: Plain text that may hold markup
    :return: The text without the markup this pass found
    """
    escaped = _NO_END_TAG.sub("&lt;", text.replace("&", "&amp;"))
    return html.unescape(_TagStripper().strip(escaped))


def sanitize_text(value: str) -> str:
    """Remove invisible characters and all HTML tags from text input, keeping plain text.

    The invisible characters go first (control characters, Unicode format characters such as
    bidirectional overrides, zero-width characters and the soft hyphen, variation selectors
    and the other default-ignorable code points, see
    :func:`~api.utils.invisible.strip_invisible`), so that none can hide inside a tag or
    survive it. ``\\n`` and ``\\t`` are kept, and ``\\r\\n`` and a lone ``\\r`` become ``\\n``.

    Tags are stripped with the parser of the standard library. Every ``&`` is escaped before it
    runs, so the only entities it sees are the ones written here, and unescaping gives back
    exactly the characters the user typed: an entity typed on purpose (``&lt;``) stays as the
    text ``&lt;`` and is not decoded. The cleaning repeats until the text stops changing,
    because stripping one tag can leave another behind. The result is therefore a fixed point,
    holds no invisible character and is never longer than the input.

    :param value: Raw text input
    :return: Sanitized plain text without invisible characters and with HTML tags stripped
    :raises ValueError: If the text does not settle within the pass limit
    """
    text = strip_invisible(value)
    for _ in range(_MAX_PASSES):
        cleaned = _strip_tags_once(text)
        if cleaned == text:
            return cleaned
        text = cleaned
    msg = "Text could not be sanitized"
    raise ValueError(msg)


def sanitize_text_or_none(value: str | None) -> str | None:
    """Sanitize text if not None.

    :param value: Optional raw text input
    :return: Sanitized text or None
    :raises ValueError: As :func:`sanitize_text`
    """
    if value is None:
        return None
    return sanitize_text(value)

"""Tests for the character references of an answer that the chat panel decodes."""

import pytest

from api.assistant.agent.character_references import Reference, find_references

_FFFD = "\ufffd"
# The code points at the edges of what micromark replaces by U+FFFD.
_REPLACED = [
    0x00, 0x08, 0x0B, 0x0E, 0x1F, 0x7F, 0x9F, 0xD800, 0xDFFF, 0xFDD0, 0xFDEF, 0xFFFE, 0x1FFFF,
    0x10FFFF, 0x110000,
]  # fmt: skip
_KEPT = [0x09, 0x0D, 0x20, 0x7E, 0xA0, 0xD7FF, 0xE000, 0xFDCF, 0xFDF0, 0xFFFD, 0x10FFFD]


def _shown(text: str) -> list[str]:
    """Return what each decoded reference of a text is shown as."""
    return [reference.shown for reference in find_references(text)]


@pytest.mark.parametrize(
    ("code", "shown"),
    [(code, _FFFD) for code in _REPLACED] + [(code, chr(code)) for code in _KEPT],
    ids=[hex(code) for code in _REPLACED + _KEPT],
)
def test_a_number_is_shown_as_the_panel_shows_it(code, shown):
    """
    GIVEN a code point at an edge of what the panel replaces
    WHEN it is written as a hexadecimal reference
    THEN it is shown as itself, or as U+FFFD
    """
    assert _shown(f"&#x{code:x};") == [shown]


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("&#0000055;", ["7"]),
        ("&#00000055;", []),
        ("&#x000037;", ["7"]),
        ("&#X37;", ["7"]),
        ("&#x0000037;", []),
        ("&CounterClockwiseContourIntegral;", ["\u2233"]),
        ("&bne;", ["=\u20e5"]),
        ("&foo;", []),
        ("&#55", []),
        ("&nbsp", []),
        ("&#;", []),
    ],
)
def test_a_reference_follows_the_limits_of_commonmark(text, shown):
    """
    GIVEN a text at the limits of the CommonMark reference syntax
    WHEN its references are found
    THEN only a whole one with a known name or few enough digits is decoded
    """
    assert _shown(text) == shown


def test_a_reference_covers_its_ampersand_and_semicolon():
    """
    GIVEN two references among other text
    WHEN they are found
    THEN each comes with its range, in order
    """
    assert find_references("a &amp; b &#55;") == [Reference(2, 7, "&"), Reference(10, 15, "7")]


@pytest.mark.parametrize(
    "text",
    [
        "`&#55;`",
        "```\n&#55;\n```",
        "x\n\n    &#55;",
        "<div>\n&#55;",
        "<https://a.b/&#55;>",
        '<b title="&#55;">',
        "\\&#55;",
        "1. ```\n   &#55;\n   ```",
    ],
)
def test_a_reference_shown_as_written_is_not_decoded(text):
    """
    GIVEN a reference in code, in HTML, in a tag, in an autolink or after a backslash
    WHEN the references are found
    THEN none is decoded
    """
    assert find_references(text) == []


@pytest.mark.parametrize(
    "text",
    [
        "2. ```\n   &#55;\n   ```",
        "[a]: http://b\n\n```\n&#55;\n```",
        "- <div>\n  &#55;",
        "`&#55;` \ud800",
    ],
    ids=["list-opening-at-2", "after-a-definition", "html-in-a-list-item", "lone-surrogate"],
)
def test_a_reference_in_a_doubtful_block_is_decoded(text):
    """
    GIVEN a reference in a block that the panel's parser may not read as markdown-it does, or in a
          text markdown-it cannot read
    WHEN the references are found
    THEN it is decoded, so that the number it may show is checked
    """
    assert _shown(text) == ["7"]

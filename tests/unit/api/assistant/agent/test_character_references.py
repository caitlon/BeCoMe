"""Tests for the character references of an answer that the chat panel decodes."""

import pytest

from api.assistant.agent.character_references import Reference, as_shown, find_references
from tests.shared.timing import assert_linear_time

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
        "x\n> <!a &#55;",
    ],
)
def test_a_reference_shown_as_written_is_not_decoded(text):
    """
    GIVEN a reference in code, in HTML, in a tag, in an autolink or after a backslash
    WHEN the references are found
    THEN none is decoded
    """
    assert find_references(text) == []


def test_a_label_takes_the_backtick_in_it():
    """
    GIVEN a reference between two labels that hold a backtick, with their definition
    WHEN the references are found
    THEN it is decoded, because the backticks open no code
    """
    assert _shown("[x][`]&#55;[x][`]\n\n[`]: u") == ["7"]


@pytest.mark.parametrize("code", [0x061C, 0x0600, 0x070F, 0x200E, 0x200F, 0x202E, 0x2066, 0x2069])
def test_a_character_that_turns_the_text_is_decoded_only_when_asked_for(code):
    """
    GIVEN a reference to a format character that changes the direction of the text around it
    WHEN the references are found
    THEN it is given only with every reference, while a soft hyphen and a zero-width space always are
    """
    assert _shown(f"&#x{code:x};") == []
    assert len(find_references(f"&#x{code:x};", every=True)) == 1
    assert _shown("&shy;&#x200B;") == ["\u00ad", "\u200b"]


def test_every_reference_is_given_when_asked_for():
    """
    GIVEN one reference in code and one in text
    WHEN every reference is asked for
    THEN the one in code is given too
    """
    text = "`&#55;` &#56;"

    assert [each.shown for each in find_references(text, every=True)] == ["7", "8"]
    assert _shown(text) == ["8"]


def test_a_text_the_parser_cannot_read_has_every_reference_decoded():
    """
    GIVEN a reference in code beside a lone surrogate, which markdown-it cannot read
    WHEN the references are found
    THEN it is decoded
    """
    assert _shown("`&#55;` \ud800") == ["7"]


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("plain text", "plain text"),
        ("a\u200bb", "ab"),
        ("&#90;denka", "Zdenka"),
        ("&#x5A;denka", "Zdenka"),
        ("Zdenka&nbsp;Vymyslena", "Zdenka\xa0Vymyslena"),
        ("a &lt; b &amp; `&#55;`", "a < b & `7`"),
        ("&foo; & &#55", "&foo; & &#55"),
        ("&amp;#90;denka", "&#90;denka"),
        ("&#9\u200b0;denka", "Zdenka"),
        ("V&#8203;ymyslena", "Vymyslena"),
        ("V&#x202E;ymyslena", "Vymyslena"),
    ],
)
def test_a_text_is_written_as_the_panel_shows_it(text, shown):
    """
    GIVEN a text with references, invisible characters or both
    WHEN it is written as it is shown
    THEN each reference is decoded once and no invisible character is left
    """
    assert as_shown(text) == shown


@pytest.mark.parametrize("unit", ["&#90;", "&", "&amp;"])
def test_writing_a_text_as_shown_takes_linear_time(unit):
    """
    GIVEN a text of many references, or of many ampersands that open none
    WHEN it grows sixteen times
    THEN the time per character stays about the same
    """
    assert_linear_time(lambda size: unit * size, 160_000, as_shown)

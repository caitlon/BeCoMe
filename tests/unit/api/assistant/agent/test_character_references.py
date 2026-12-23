"""Tests for the character references of an answer that the chat panel decodes."""

from html.entities import html5

import pytest

from api.assistant.agent.character_references import (
    InvisibleReferenceFilter,
    Reference,
    as_shown,
    find_references,
    remove_invisible_references,
)
from api.utils.invisible import strip_invisible
from tests.shared.timing import assert_linear_time
from tests.unit.api.assistant.agent.text_caches import clear_text_caches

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
        "<!a\n\n&#55;",
        "<!doctype &#55;\nhtml &#55;>",
        "- <!a\n\n  &#55;",
        "- <!A\n\n  &#55;",
        "- <!--\n\n  &#55;",
        "- <pre>\n\n  &#55;",
        "1. <?a\n\n   &#55;",
        "> - <!a\n>\n>   &#55;",
        "> x `&#55;\n    > <!b`",
        "> <!a>\n\t> &#55;",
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
        "<!doctype html>\n&#55;",
        "<!doctype\nhtml>\n&#55;",
        "```\n<!doctype html\n```\n&#55;",
        "> <!doctype html\n\n&#55;",
        "x\n\n    <!doctype html\n\n&#55;",
        "- <!-- a -->\n\n  &#55;",
        "- <!a>\n\n  &#55;",
        "- <div>\n\n  &#55;",
    ],
)
def test_a_reference_after_the_end_of_a_declaration_is_decoded(text):
    """
    GIVEN a reference on a line after a declaration in small letters that has ended: at its ``>``,
          with the quote it stands in, or in code, where it opens nothing
    WHEN the references are found
    THEN it is decoded
    """
    assert _shown(text) == ["7"]


def test_many_blocks_with_no_end_take_time_in_proportion_to_the_length():
    """
    GIVEN a list of many items, each with a block of HTML that does not end, and one reference
    WHEN the references are found at a sixteenth of the length and at the full one
    THEN the time per character stays about the same
    """

    def read(text):
        clear_text_caches()
        find_references(text)

    assert_linear_time(lambda n: "- <!--\n\n" * n + "&#55;", 10_000, read)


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


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("&#8238;91.41&#8236;", "91.41"),
        ("&#x202E;91.41&#x202C;", "91.41"),
        ("a&#8294;b&#8297;", "ab"),
        ("a&#x2066;b&#X2069;", "ab"),
        ("a&#8203;b", "ab"),
        ("a&#x200B;b", "ab"),
        ("a&ZeroWidthSpace;b", "ab"),
        ("a&#173;b", "ab"),
        ("a&#xAD;b", "ab"),
        ("a&shy;b", "ab"),
        ("a&lrm;b&rlm;c", "abc"),
        ("`x&#x200B;y`", "`xy`"),
        ("```\n&shy;\n```", "```\n\n```"),
        ('<b title="&shy;">', '<b title="">'),
        ("\\&#8203;x", "\\x"),
        ("a&#12;b", "a b"),
        ("a&#13;b", "a b"),
        ("a&#xD;b", "a b"),
        ("A &caps; B &vsubne;", "A \u2229 B \u228a"),
    ],
)
def test_a_reference_to_an_invisible_character_is_taken_out(text, expected):
    """
    GIVEN a reference to a character that renders as nothing, in text, in code, in HTML or after
          a backslash
    WHEN the references are removed
    THEN it goes, a whitespace control becomes a space and a name keeps its visible characters
    """
    assert remove_invisible_references(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "&#9;",
        "&#10;",
        "&NewLine;",
        "&Tab;",
        "&amp;",
        "&amp;#8203;",
        "&#133;",
        "&#0;",
        "&#55;",
        "&nbsp;",
        "&ThickSpace;",
        "&foo;",
        "&#8203",
        "&#00000008203;",
        "&#x000000AD;",
        "a & b",
    ],
)
def test_a_reference_that_shows_something_stays_as_written(text):
    """
    GIVEN a reference to a character that strip_invisible leaves, or a text that is no reference
    WHEN the references are removed
    THEN it stays as it was written
    """
    assert remove_invisible_references(text) == text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("&#8&#8203;203;", "&#8 203;"),
        ("&#x&shy;200B;", "&#x 200B;"),
        ("&#&#8203;8203;", "&# 8203;"),
        ("&&shy;#8203;", "& #8203;"),
        ("&NegativeVeryThinSpace&shy;;", "&NegativeVeryThinSpace ;"),
        ("&#8&#8203;&#8203;203;", "&#8 203;"),
        ("&#8&#8&#8203;203;203;", "&#8&#8 203;203;"),
        ("&#8&#12;203;", "&#8 203;"),
        ("&sh&ZeroWidthSpace;y;", "&sh y;"),
        ("&ampersand;&#8203;x", "&ampersand;x"),
        ("R&D &#8203;x", "R&D x"),
    ],
)
def test_taking_a_reference_out_leaves_no_reference_to_an_invisible_character(text, expected):
    """
    GIVEN a reference to an invisible character inside an unfinished one, nested ones too
    WHEN the references are removed
    THEN a space keeps the two halves apart where they could still make such a reference
    """
    assert remove_invisible_references(text) == expected
    assert remove_invisible_references(expected) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [("R&D&shy;s", "R&Ds"), ("AT&T&#8203;s", "AT&Ts"), ("&am&shy;p;", "&amp;")],
)
def test_no_space_stays_where_the_halves_could_only_show_something(text, expected):
    """
    GIVEN a reference to an invisible character after text that can make no reference to one
    WHEN the references are removed
    THEN its two sides join with nothing between them
    """
    assert remove_invisible_references(text) == expected


def test_a_filter_that_keeps_apart_leaves_a_replacement_character():
    """
    GIVEN a filter whose removed references keep the text around them apart
    WHEN it reads references to invisible characters, whitespace and visible ones
    THEN only the removed ones become U+FFFD, and a name keeps its visible characters
    """
    words = InvisibleReferenceFilter(keeps_apart=True)

    shown = words.feed("a&#8203;b&#12;c&amp;d&caps;e") + words.finish()

    assert shown == f"a{_FFFD}b{_FFFD}c&amp;d\u2229e"


@pytest.mark.parametrize("keeps_apart", [False, True])
def test_no_reference_left_shows_an_invisible_character(keeps_apart):
    """
    GIVEN each HTML name whose text holds an invisible character
    WHEN its reference is removed, alone and around a partial reference
    THEN no invisible character is left, and reading the text again changes nothing
    """
    for name, value in html5.items():
        if not name.endswith(";") or strip_invisible(value) == value:
            continue
        for text in (f"&{name}", f"a&#8&{name}203;", f"&{name[:2]}&shy;{name[2:]}&{name}"):
            shown = remove_invisible_references(text, keeps_apart=keeps_apart)
            assert not [r for r in find_references(shown, every=True) if _changes(r.shown)], text
            assert remove_invisible_references(shown, keeps_apart=keeps_apart) == shown, text


def _changes(characters: str) -> bool:
    """Tell whether strip_invisible changes characters."""
    return strip_invisible(characters) != characters


_ADVERSARIAL = [
    "&#8&#8203;203;",
    "&#8&#8&#8203;203;203;",
    "&am&shy;p;",
    "&sh&ZeroWidthSpace;y;",
    "R&D&shy;s &NegativeVeryThinSpace&shy;;",
    "x&#13;&#x202E;y&caps;z",
    "a&ZeroWidthSpace;b R&D &",
    "&#0000008203;&#x0000AD;&#8203",
]


@pytest.mark.parametrize("keeps_apart", [False, True])
@pytest.mark.parametrize("text", _ADVERSARIAL)
def test_the_pieces_of_a_cut_text_join_to_the_whole(text, keeps_apart):
    """
    GIVEN a text with partial references and references to invisible characters
    WHEN it is cut in two at every index, and into single characters
    THEN the pieces let out join to what the whole text gives
    """
    whole = remove_invisible_references(text, keeps_apart=keeps_apart)
    cuts = [[text[:index], text[index:]] for index in range(len(text) + 1)]
    for pieces in [*cuts, list(text)]:
        words = InvisibleReferenceFilter(keeps_apart=keeps_apart)
        shown = "".join(words.feed(piece) for piece in pieces) + words.finish()
        assert shown == whole, pieces


@pytest.mark.parametrize(
    ("pieces", "returned", "rest"),
    [
        (["a &", " b"], ["a ", "& b"], ""),
        (["R&D", " is"], ["R&D", " is"], ""),
        (["x &amp", "; y"], ["x &amp", "; y"], ""),
        (["x &amp; y"], ["x &amp; y"], ""),
        (["&nb", "sp;"], ["&nb", "sp;"], ""),
        (["x &#", "82", "03; y"], ["x ", "", " y"], ""),
        (["x &sh", "y; y"], ["x ", " y"], ""),
        (["x &#x2", " y"], ["x ", "&#x2 y"], ""),
        (["x &#12345678"], ["x &#12345678"], ""),
        (["x &z", "wj"], ["x ", ""], "&zwj"),
    ],
)
def test_text_is_held_back_only_while_it_may_still_change(pieces, returned, rest):
    """
    GIVEN an answer whose pieces end in ampersands and partial references
    WHEN they are fed in turn
    THEN each feed returns all that a later character cannot change
    """
    words = InvisibleReferenceFilter()

    assert [words.feed(piece) for piece in pieces] == returned
    assert words.finish() == rest


@pytest.mark.parametrize(
    ("unit", "size"),
    [
        ("&", 160_000),
        ("&#8", 80_000),
        ("&#8203;", 40_000),
        ("&#8&#8203;", 30_000),
        ("a" * 100 + "&shy;", 20_000),
    ],
    ids=["ampersands", "partial", "removed", "joining", "long-gaps"],
)
def test_removing_references_takes_linear_time(unit, size):
    """
    GIVEN a text of many ampersands, partial references or references to invisible characters
    WHEN it grows sixteen times
    THEN the time per character stays about the same
    """
    assert_linear_time(lambda n: unit * n, size, remove_invisible_references)


def _fed_one_by_one(text: str) -> str:
    """Feed a text one character at a time and return what comes out."""
    words = InvisibleReferenceFilter()
    return "".join([words.feed(char) for char in text]) + words.finish()


@pytest.mark.parametrize("unit", ["&", "&#8", "&#8203;", "&aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"])
def test_removing_references_piece_by_piece_takes_linear_time(unit):
    """
    GIVEN a text fed to the filter one character at a time
    WHEN it grows sixteen times
    THEN the time per character stays about the same
    """
    assert_linear_time(lambda n: unit * (n // len(unit)), 80_000, _fed_one_by_one)

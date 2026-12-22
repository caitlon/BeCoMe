"""Tests for the walk over the inline markup of a paragraph.

What the walk says is settled with micromark, the parser of the chat panel; the shapes that reach a
number are rendered in the panel too (``tests/shared/assistant_sign_shapes.json``).
"""

import pytest

from api.assistant.agent.inline_markup import inline_markup, read_paragraphs, without_prefixes
from tests.shared.timing import assert_linear_time


def _pieces(text, labels=()):
    """Return each piece of a one-paragraph text as its kind and its characters."""
    return [
        (piece.kind, text[piece.start : piece.end])
        for piece in inline_markup(text, 0, len(text), labels)
    ]


@pytest.mark.parametrize(
    ("text", "pieces"),
    [
        ("a *b* __c", [("run", "*"), ("run", "*"), ("run", "__")]),
        (r"\*a* \\*", [("literal", r"\*"), ("run", "*"), ("literal", r"\\"), ("run", "*")]),
        ("`*` ``a`*``", [("literal", "`*`"), ("literal", "``a`*``")]),
        ("`*a\nb` `*", [("literal", "`*a\nb`"), ("run", "*")]),
        ('<a b="*"> </a >', [("literal", '<a b="*">'), ("literal", "</a >")]),
        ("<br/>*", [("literal", "<br/>"), ("run", "*")]),
        ('<a\u00a0b="*">', [("run", "*")]),
        ("<a *>", [("run", "*")]),
        ("<a b=c/*>", [("run", "*")]),
        ("<a b=/*>", [("literal", "<a b=/*>")]),
        ("<http://a.b/\u00a0*>", [("autolink", "<http://a.b/\u00a0*>")]),
        ("<http://a.b/*> <a*b@c.cz>", [("autolink", "<http://a.b/*>"), ("autolink", "<a*b@c.cz>")]),
        ("<a@b.>*", [("run", "*")]),
        ("<!--*<!--> *", [("literal", "<!--*<!-->"), ("run", "*")]),
        ("<!-->*-->", [("literal", "<!-->"), ("run", "*")]),
        ("<!--->*", [("literal", "<!--->"), ("run", "*")]),
        ("<?*<?> * ?>", [("literal", "<?*<?>"), ("run", "*")]),
        ("<![CDATA[*<]]> *", [("literal", "<![CDATA[*<]]>"), ("run", "*")]),
        ('<!A <b x="*">*', [("literal", '<!A <b x="*">'), ("run", "*")]),
        ("<!-- * <? *", [("run", "*"), ("run", "*")]),
    ],
)  # fmt: skip
def test_the_markup_is_read_in_order(text, pieces):
    """
    GIVEN a paragraph with escapes, code spans, tags, raw HTML and emphasis runs
    WHEN its markup is read
    THEN each piece takes the characters inside it, and what opens nothing leaves them as text
    """
    assert _pieces(text) == pieces


@pytest.mark.parametrize(
    ("text", "pieces"),
    [
        ("[*a](b*)*", [("run", "*"), ("link", "[*a](b*)"), ("run", "*")]),
        ("![a](b)", [("image", "![a](b)")]),
        ("[![a](b)](c)", [("image", "![a](b)"), ("link", "[![a](b)](c)")]),
        ("[a [b](c) d](*)", [("link", "[b](c)"), ("run", "*")]),
        ("![ [a](b)](c)", [("link", "[a](b)"), ("image", "![ [a](b)](c)")]),
        ("a](*)", [("run", "*")]),
        ("[a]() [a](<b *> '*')", [("link", "[a]()"), ("link", "[a](<b *> '*')")]),
        ("[a](b((((*)))))", [("link", "[a](b((((*)))))")]),
        ('[a](b "`") `*`', [("link", '[a](b "`")'), ("literal", "`*`")]),
        ("[a](\u00a0*)", [("link", "[a](\u00a0*)")]),
        ("[a](b *)", [("run", "*")]),
        (r"[a](b\ *)", [("run", "*")]),
        ("[a](b\u00a0*)", [("link", "[a](b\u00a0*)")]),
    ],
)  # fmt: skip
def test_a_link_takes_its_target(text, pieces):
    """
    GIVEN brackets with and without what makes them a link or an image
    WHEN the markup is read
    THEN a link and an image are given when they close, with their target, and a link holds no other
    """
    assert _pieces(text) == pieces


@pytest.mark.parametrize(
    ("text", "pieces"),
    [
        ("[a][r]*", [("link", "[a][r]"), ("run", "*")]),
        ("![a][ R\t\n]", [("image", "![a][ R\t\n]")]),
        ("[r][]*", [("link", "[r][]"), ("run", "*")]),
        ("[r]*", [("link", "[r]"), ("run", "*")]),
        ("[r](a b)", [("link", "[r]")]),
        ("[r](a)", [("link", "[r](a)")]),
        ("[r][a]", []),
        ("[r][a", []),
        ("[a][r][r]", [("link", "[a][r]"), ("link", "[r]")]),
        ("[a [r] b][r]", [("link", "[r]"), ("link", "[r]")]),
        (r"[a][\]]", [("link", r"[a][\]]")]),
        (r"\[r]", [("literal", r"\[")]),
        ("[a][s]", []),
        ("![r]*", [("image", "![r]"), ("run", "*")]),
        ("[a][" + "r" * 1000 + "]", []),
    ],
)
def test_a_defined_label_makes_a_link(text, pieces):
    """
    GIVEN brackets, and definitions of the labels ``r`` and an escaped bracket
    WHEN the markup is read
    THEN a defined label ends a link after its text, or is the text itself, and one that another
         label follows is none
    """
    assert _pieces(text, {"R", r"\]", "R" * 1000}) == pieces


@pytest.mark.parametrize(
    ("text", "blanked"),
    [
        ("> a\n> > b\n>c", "  a\n  > b\n c"),
        ("- > a\n  > b\n c >", "    a\n    b\n c >"),
        ("2. *a\n> b", "   *a\n> b"),
        ("> a\n   > b\n    > c\n\t> d", "  a\n     b\n    > c\n\t> d"),
        ("- > a\n     > b\n      > c", "    a\n       b\n      > c"),
        ("> > a\n>    > b\n>      > c", "    a\n       b\n       > c"),
        (">> a\n>    > b\n>     > c", "   a\n       b\n      > c"),
        ("  > a\n     > b\n      > c", "    a\n       b\n      > c"),
        (">   > a\n>      > b", "      a\n         b"),
        ("a > b\n> c", "a > b\n> c"),
    ],
)
def test_the_marks_of_quotes_and_lists_become_blanks(text, blanked):
    """
    GIVEN a block whose lines start with quote and list marks
    WHEN they are replaced
    THEN the first line loses its marks, a later one as many quote marks as the first has, and the
         positions stay
    """
    assert without_prefixes(text, [(0, len(text))]) == blanked


@pytest.mark.parametrize(
    ("text", "kinds"),
    [
        ("[a][r]\n\n[r]: u", ["link"]),
        ("[a][r]\n\n[r]: javascript:u", ["link"]),
        ("> [a][R\n> s]\n\n[r s]: u", ["link"]),
        ("[a][\u00a0r]\n\n[r\u00a0]: u", []),
        ("[a][r]\n\n[r\u00a0]: u", []),
        ("[a][r\u2003]\n\n[r\u00a0]: u", []),
        ("[a][R\u00a0]\n\n[r\u00a0]: u", ["link"]),
        ("[a][r]\n\n[r]: u ((x)", ["link"]),
        ("[a][r]\n\n[r]:\nu 't'", ["link"]),
        ("[a][r]\n\n[r]: <a \\> b>", ["link"]),
        ("[a][r]\n\n[r]: u v", []),
        ("[a][r]\n\nx [r]: u", []),
        ("[a][r s]\n\n> [r\n> s]: u", ["link"]),
        ("[a][1]\n\n[1]: u", []),
        ("x [a\n[1]: b](u)", []),
        ("[a][r]", []),
    ],
)
def test_the_definitions_of_the_text_make_links(text, kinds):
    """
    GIVEN a text with a reference link, with a definition of its label or without one
    WHEN its first paragraph is read
    THEN the label makes a link where the text defines it, whatever the address is, and a numeric
         definition is text, as the panel escapes its bracket
    """
    assert [piece.kind for piece in read_paragraphs(text).markup[0]] == kinds


def test_only_the_block_is_read():
    """
    GIVEN a text whose code span closes after the block
    WHEN the block alone is read
    THEN the backtick opens nothing and the run is one
    """
    assert [piece.kind for piece in inline_markup("x\n`*\n\n`", 2, 5)] == ["run"]


@pytest.mark.parametrize(
    "piece",
    [
        "<!--", "<?", "<![CDATA[", "<!A ", "<a b='", "<a ", "[a](", "[", '[a](b "', "[a](   ",
        "`a``", "[a](u (", "[a](((", "[a][r]", "[r]", "[r][", "[a][b", "]", "[a]", "][",
    ],
)  # fmt: skip
def test_the_time_grows_with_the_length(piece):
    """
    GIVEN a long paragraph of markup that never closes, or of links by definition
    WHEN it is read at a sixteenth of the length and at the full one
    THEN the time per character stays about the same
    """
    assert_linear_time(
        lambda n: piece * n, 20_000, lambda text: list(inline_markup(text, 0, len(text), {"R"}))
    )


def test_the_time_grows_with_the_depth_of_brackets():
    """
    GIVEN brackets nested in each other, with a definition
    WHEN they are read at a sixteenth of the depth and at the full one
    THEN the time per bracket stays about the same
    """
    assert_linear_time(
        lambda n: "[" * n + "]" * n,
        20_000,
        lambda text: list(inline_markup(text, 0, len(text), {"R"})),
    )

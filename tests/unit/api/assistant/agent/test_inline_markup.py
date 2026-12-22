"""Tests for the walk over the inline markup of a paragraph.

What the walk says is settled with micromark, the parser of the chat panel; the shapes that reach a
number are rendered in the panel too (``tests/shared/assistant_sign_shapes.json``).
"""

from itertools import count

import pytest

from api.assistant.agent.inline_markup import inline_markup
from tests.shared.timing import assert_linear_time


def _pieces(text):
    """Return each piece of a one-paragraph text as its kind and its characters."""
    return [
        (piece.kind, text[piece.start : piece.end]) for piece in inline_markup(text, 0, len(text))
    ]


@pytest.mark.parametrize(
    ("text", "pieces"),
    [
        ("a *b* __c", [("run", "*"), ("run", "*"), ("run", "__")]),
        (r"\*a* \\*", [("literal", r"\*"), ("run", "*"), ("literal", r"\\"), ("run", "*")]),
        ("`*` ``a`*``", [("literal", "`*`"), ("literal", "``a`*``")]),
        ("`*a\nb` `*", [("literal", "`*a\nb`"), ("run", "*")]),
        ('<a b="*"> </a > <br/>', [("literal", '<a b="*">'), ("literal", "</a >"), ("literal", "<br/>")]),
        ('<a\u00a0b="*">', [("run", "*")]),
        ("<a *>", [("run", "*")]),
        ("<http://a.b/*> <a*b@c.cz>", [("autolink", "<http://a.b/*>"), ("autolink", "<a*b@c.cz>")]),
        ("<a@b.>*", [("run", "*")]),
        ("<!--*<!--> *", [("literal", "<!--*<!-->"), ("run", "*")]),
        ("<!-->*--> <!--->*", [("literal", "<!-->"), ("run", "*"), ("literal", "<!--->"), ("run", "*")]),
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
        ("a](*)", [("run", "*")]),
        ("[a]() [a](<b *> '*')", [("link", "[a]()"), ("link", "[a](<b *> '*')")]),
        ('[a](b(c(d))) [a](b "`") `*`', [("link", "[a](b(c(d)))"), ("link", '[a](b "`")'), ("literal", "`*`")]),
        ("[a](\u00a0*)", [("link", "[a](\u00a0*)")]),
        ("[a](b *)", [("run", "*")]),
    ],
)  # fmt: skip
def test_a_link_takes_its_target(text, pieces):
    """
    GIVEN brackets with and without what makes them a link or an image
    WHEN the markup is read
    THEN a link and an image are given when they close, with their target, and a link holds no other
    """
    assert _pieces(text) == pieces


def test_only_the_block_is_read():
    """
    GIVEN a text whose code span closes after the block
    WHEN the block alone is read
    THEN the backtick opens nothing and the run is one
    """
    assert [piece.kind for piece in inline_markup("x\n`*\n\n`", 2, 5)] == ["run"]


@pytest.mark.parametrize(
    "piece",
    ["<!--", "<?", "<![CDATA[", "<!A ", "<a b='", "[a](", "[", "`a``", '[a](b "', "[a](" + " " * 50, "<a "],
)  # fmt: skip
def test_the_time_grows_with_the_length(piece):
    """
    GIVEN a long paragraph of markup that never closes
    WHEN it is read at a quarter of the length and at the full one
    THEN the time per character stays about the same
    """
    calls = count()

    def read(text):
        return list(inline_markup(f"{text}{next(calls)}", 0, len(text)))

    assert_linear_time(lambda n: piece * n, 20_000, read)

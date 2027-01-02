"""Tests that sanitize_text stores plain text: tags stripped, ``&``, ``<`` and ``>`` kept."""

import re

import nh3
import pytest
from hypothesis import given, reject
from hypothesis import strategies as st

from api.utils.invisible import strip_invisible
from api.utils.sanitization import sanitize_text, sanitize_text_or_none

_FRAGMENTS = [
    "<b>",
    "</b>",
    "<!--",
    "-->",
    "<![CDATA[",
    "]]>",
    "&lt;",
    "&amp;",
    "&#60;",
    "&#x200b;",
    "\u200b",
    "\r\n",
    "<p>",
    "<script>",
    "</script>",
    "<title>",
    "<a b='",
    '<a b="c"',
    "<?",
    "<![",
]
_TEXT = st.lists(
    st.one_of(
        st.sampled_from(_FRAGMENTS),
        st.text(alphabet="<>&;#/!-ab1[] c='\"\u200b\r\n", max_size=6),
    ),
    max_size=12,
).map("".join)


# `</` before anything but a letter or `>` is kept as typed. A tokenizer reads a comment there.
_NO_END_TAG = re.compile(r"</(?=[^a-zA-Z>])")


def _holds_markup(text: str) -> bool:
    """Say whether an HTML tokenizer other than the sanitizer's finds markup in the text."""
    return nh3.is_html(_NO_END_TAG.sub("&lt;/", text))


def _sanitize_or_reject(text: str) -> str:
    """Sanitize generated text, rejecting the example when the pass limit refuses it.

    Tags nested five or more levels deep are refused by design (``TestPassLimit``). The
    strategy rarely builds them, but such an example says nothing about the properties
    below. Any other ValueError still fails the test.
    """
    try:
        return sanitize_text(text)
    except ValueError as exc:
        if "could not be sanitized" not in str(exc):
            raise
        reject()


class TestSpecialCharactersKept:
    """``&``, ``<`` and ``>`` stay as typed."""

    @pytest.mark.parametrize("text", ["R&D", "a<b", "5 < 6 > 4", "x>y", "AT&T", "<", ">", "&"])
    def test_characters_are_not_escaped(self, text):
        """
        GIVEN text with a bare ampersand or angle bracket and no tag
        WHEN sanitize_text is called
        THEN the text comes back unchanged
        """
        # WHEN
        result = sanitize_text(text)

        # THEN
        assert result == text

    @pytest.mark.parametrize("char", ["&", "<", ">"])
    def test_result_is_not_longer_than_input(self, char):
        """
        GIVEN 255 copies of a special character
        WHEN sanitize_text is called
        THEN all 255 come back
        """
        # WHEN
        result = sanitize_text(char * 255)

        # THEN
        assert result == char * 255


class TestTagsStillStripped:
    """Markup is removed, including markup that only appears after a first strip."""

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("<b>bold</b>", "bold"),
            ("<scr<b>ipt>x", "ipt>x"),
            ("<<b>b>", ""),
            ("<<b>script>alert(1)", "alert(1)"),
            ("a<!-- hidden -->b", "ab"),
            ("a<![CDATA[hidden]]>b", "ab"),
            ("<![CDATA[>a", "a"),
            ("a<![CDATA[x>b<i>c</i>", "abc"),
            ("R&D <i>team</i>", "R&D team"),
        ],
    )
    def test_tags_comments_and_cdata_removed(self, text, expected):
        """
        GIVEN text with tags, nested tags, a comment or a CDATA section
        WHEN sanitize_text is called
        THEN none of the markup is left
        """
        # WHEN
        result = sanitize_text(text)

        # THEN
        assert result == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("<script>a<b>b</script>c", "abc"),
            ("<style>a<b>b</style>c", "abc"),
            ("<title>a<b>b</title>c", "abc"),
            ("<textarea>a<b>b</textarea>c", "abc"),
            ("<iframe>a<b>b</iframe>c", "abc"),
            ("<plaintext>a<b>b", "ab"),
            ("<template>a</template>b", "ab"),
            ("<svg><title>a</title></svg>b", "ab"),
            ("<table>a<tr>b<td>c</table>d", "abcd"),
        ],
    )
    def test_text_inside_special_elements_is_kept_without_its_tags(self, text, expected):
        """
        GIVEN an element whose content HTML reads in a way of its own
        WHEN sanitize_text is called
        THEN its text stays and the tags inside it are gone
        """
        # WHEN
        result = sanitize_text(text)

        # THEN
        assert result == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("a<!-- b <i>c</i>", "a"),
            ("a<!doctype html", "a"),
            ("a<?php b", "a"),
            ("a<![CDATA[b", "a"),
            ("a<i title='<script>alert(1)</script>", "a"),
            ('a<i title="b > c', "a"),
            ('a<i title="<b>c</b>" d', "a"),
        ],
    )
    def test_unclosed_markup_that_may_hide_tags_is_dropped(self, text, expected):
        """
        GIVEN an unclosed comment or declaration, or an unfinished tag with a quoted ``>``
        WHEN sanitize_text is called
        THEN nothing after its start is left
        """
        # WHEN
        result = sanitize_text(text)

        # THEN
        assert result == expected

    def test_tags_after_a_stray_end_tag_opening_are_stripped(self):
        """
        GIVEN a tag after ``</`` that opens no end tag
        WHEN sanitize_text is called
        THEN the tag is stripped and the typed characters stay
        """
        # WHEN
        result = sanitize_text("I </3 <b>maths</b>")

        # THEN
        assert result == "I </3 maths"

    def test_block_elements_keep_words_apart(self):
        """
        GIVEN two paragraphs with nothing between them
        WHEN sanitize_text is called
        THEN a line break separates their texts
        """
        # WHEN
        result = sanitize_text("<p>one</p><p>two</p>")

        # THEN
        assert result == "one\ntwo"


class TestUnfinishedTagIsText:
    """An unfinished tag at the end is text, because a ``<`` with no ``>`` after it opens none."""

    @pytest.mark.parametrize(
        "text",
        [
            pytest.param("a <b", id="name"),
            pytest.param("a </b", id="end-tag-name"),
            pytest.param("a <b ", id="space"),
            pytest.param("a <b\n", id="line-break"),
            pytest.param("a <b/", id="slash"),
            pytest.param("a <b c", id="attribute"),
            pytest.param("a <b c=d", id="value"),
            pytest.param("a <b c='d", id="open-single-quote"),
            pytest.param('a <b c="d e', id="open-double-quote"),
            pytest.param("a <b c='<![CDATA[", id="cdata-in-an-open-quote"),
        ],
    )
    def test_unfinished_tag_comes_back_as_typed(self, text):
        """
        GIVEN text that ends in a tag with no closing ``>``
        WHEN sanitize_text is called
        THEN the text comes back unchanged
        """
        # WHEN
        result = sanitize_text(text)

        # THEN
        assert result == text

    def test_end_tag_opening_before_a_non_letter_comes_back_as_typed(self):
        """
        GIVEN ``</`` before a digit and a ``>`` later in the text
        WHEN sanitize_text is called
        THEN the text comes back unchanged
        """
        # GIVEN
        text = "I </3 maths, 5 > 4"

        # WHEN
        result = sanitize_text(text)

        # THEN
        assert result == text


class TestTypedEntitiesStayLiteral:
    """An entity the user typed is text, not a character to decode."""

    @pytest.mark.parametrize("text", ["R&amp;D", "&lt;b&gt;", "&#60;", "&#x200b;", "&amp;amp;"])
    def test_entities_are_kept_as_typed(self, text):
        """
        GIVEN text that spells an HTML entity
        WHEN sanitize_text is called
        THEN the entity stays as the same characters and is not decoded
        """
        # WHEN
        result = sanitize_text(text)

        # THEN
        assert result == text

    def test_entity_for_an_invisible_character_is_not_decoded(self):
        """
        GIVEN the entity for a zero-width space
        WHEN sanitize_text is called
        THEN no invisible character appears in the result
        """
        # WHEN
        result = sanitize_text("a&#x200b;b")

        # THEN
        assert strip_invisible(result) == result


class TestOtherBehaviourKept:
    """Invisible characters and line breaks are handled as before."""

    def test_line_breaks_normalised(self):
        """
        GIVEN text with a Windows line break and a lone carriage return
        WHEN sanitize_text is called
        THEN both become a newline
        """
        # WHEN
        result = sanitize_text("a\r\nb\rc")

        # THEN
        assert result == "a\nb\nc"

    def test_invisible_character_removed_next_to_a_special_character(self):
        """
        GIVEN a zero-width space between an ampersand and a letter
        WHEN sanitize_text is called
        THEN the space is removed and the ampersand stays
        """
        # WHEN
        result = sanitize_text("R&\u200bD")

        # THEN
        assert result == "R&D"

    @pytest.mark.parametrize("text", ["R&D", "<scr<b>ipt>x", "<<b>b>", "R&amp;D", "a<b"])
    def test_sanitizing_twice_changes_nothing(self, text):
        """
        GIVEN text that has been sanitized once
        WHEN it is sanitized again
        THEN it comes back unchanged
        """
        # GIVEN
        once = sanitize_text(text)

        # WHEN
        twice = sanitize_text(once)

        # THEN
        assert twice == once


class TestPassLimit:
    """Input that needs more cleaning passes than the limit is refused."""

    def test_tags_nested_four_deep_are_stripped(self):
        """
        GIVEN tags nested four levels deep
        WHEN sanitize_text is called
        THEN nothing is left
        """
        # WHEN
        result = sanitize_text("<" * 4 + "b>" * 4)

        # THEN
        assert result == ""

    def test_tags_nested_five_deep_are_refused(self):
        """
        GIVEN tags nested five levels deep
        WHEN sanitize_text is called
        THEN ValueError is raised with a neutral message
        """
        # WHEN / THEN
        with pytest.raises(ValueError, match="could not be sanitized"):
            sanitize_text("<" * 5 + "b>" * 5)

    def test_elements_with_plain_content_nested_five_deep_are_stripped(self):
        """
        GIVEN five nested elements whose content HTML reads as plain text
        WHEN sanitize_text is called
        THEN their tags go in one pass and the text is not refused
        """
        # WHEN
        result = sanitize_text("<script><style><title><textarea><script>a")

        # THEN
        assert result == "a"


class TestNoneVariant:
    """sanitize_text_or_none passes None through."""

    def test_none_stays_none(self):
        """
        GIVEN None
        WHEN sanitize_text_or_none is called
        THEN None is returned
        """
        # WHEN / THEN
        assert sanitize_text_or_none(None) is None


class TestSanitizedTextProperties:
    """Properties that hold for any input."""

    @given(_TEXT)
    def test_independent_tokenizer_finds_no_markup_in_the_result(self, text):
        """
        GIVEN any text
        WHEN it is sanitized
        THEN another HTML tokenizer finds no markup in the result, and the result never grew
        """
        # WHEN
        result = _sanitize_or_reject(text)

        # THEN
        assert not _holds_markup(result)
        assert len(result) <= len(text)

    @given(_TEXT)
    def test_result_is_a_fixed_point_without_invisible_characters(self, text):
        """
        GIVEN any text
        WHEN it is sanitized
        THEN sanitizing the result, stripped of outer spaces or not, changes nothing and no
            invisible character is left
        """
        # WHEN
        result = _sanitize_or_reject(text)

        # THEN
        assert sanitize_text(result) == result
        assert sanitize_text(result.strip()) == result.strip()
        assert strip_invisible(result) == result

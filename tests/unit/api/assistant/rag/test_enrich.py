"""Unit tests for per-chunk context enrichment (fakes only, no network)."""

import hashlib

import pytest
from langchain_core.documents import Document

from api.assistant.rag.enrich import chunk_key, enrich


def _chunk(
    text: str,
    heading_path: str = "",
    title: str = "Method",
) -> Document:
    """A chunk with the metadata keys enrich() reads."""
    return Document(
        page_content=text,
        metadata={
            "source": "docs/method-description.md",
            "layer": "public",
            "title": title,
            "lang": "en",
            "url": None,
            "sha256": "abc",
            "heading_path": heading_path,
            "wave": 1,
        },
    )


class TestNoneMode:
    """mode="none" is a pass-through: no context added."""

    def test_returns_chunks_unchanged(self):
        """
        GIVEN one chunk
        WHEN enrich() runs with mode="none"
        THEN the returned Document has the exact same text and metadata, plus
             chunk_text recording that same text
        """
        # GIVEN
        chunk = _chunk("The compromise is the midpoint of the mean and the median.")

        # WHEN
        enriched = enrich([chunk], mode="none")

        # THEN
        assert enriched[0].page_content == chunk.page_content
        assert enriched[0].metadata == {**chunk.metadata, "chunk_text": chunk.page_content}


class TestHeadingPathMode:
    """mode="heading_path" prepends the chunk's own heading trail to its text."""

    def test_prepends_the_heading_path(self):
        """
        GIVEN a chunk with a non-empty heading_path
        WHEN enrich() runs with mode="heading_path"
        THEN the heading path appears before the chunk's own text, separated by a
             blank line, and chunk_text still holds the chunk's original text
        """
        # GIVEN
        chunk = _chunk(
            "It is the midpoint of the mean and the median.",
            heading_path="Method > Best compromise",
        )

        # WHEN
        enriched = enrich([chunk], mode="heading_path")

        # THEN
        assert enriched[0].page_content == (
            "Method > Best compromise\n\nIt is the midpoint of the mean and the median."
        )
        assert enriched[0].metadata["chunk_text"] == chunk.page_content

    def test_leaves_a_headingless_chunk_unchanged(self):
        """
        GIVEN a chunk with an empty heading_path (a header-less document, e.g. a PDF)
        WHEN enrich() runs with mode="heading_path"
        THEN there is nothing to prepend, so the text is unchanged, and chunk_text
             still records that same text
        """
        # GIVEN
        chunk = _chunk("Plain text with no heading structure.", heading_path="")

        # WHEN
        enriched = enrich([chunk], mode="heading_path")

        # THEN
        assert enriched[0].page_content == "Plain text with no heading structure."
        assert enriched[0].metadata["chunk_text"] == chunk.page_content


class TestCaptionsMode:
    """mode="captions" prepends a per-chunk caption, keyed by chunk_key(), and the title."""

    def test_prepends_the_title_and_caption_when_the_caption_is_found(self):
        """
        GIVEN a chunk whose title is set and whose own text has a matching caption
        WHEN enrich() runs with mode="captions"
        THEN the title and caption appear before the chunk's own text, chunk_text
             holds the chunk's own text, and the rest of the metadata is unchanged
        """
        # GIVEN
        chunk = _chunk("Chunk body", title="Doc")
        captions = {chunk_key(chunk.page_content): "What it covers."}

        # WHEN
        enriched = enrich([chunk], mode="captions", captions=captions)

        # THEN
        assert enriched[0].page_content == "Doc. What it covers.\n\nChunk body"
        assert enriched[0].metadata == {**chunk.metadata, "chunk_text": "Chunk body"}

    def test_prepends_the_title_alone_when_no_caption_matches(self):
        """
        GIVEN a chunk whose title is set but whose chunk_key has no entry in captions
        WHEN enrich() runs with mode="captions"
        THEN only the title is prepended, still followed by a blank line
        """
        # GIVEN
        chunk = _chunk("Chunk body", title="Doc")

        # WHEN
        enriched = enrich([chunk], mode="captions", captions={})

        # THEN
        assert enriched[0].page_content == "Doc.\n\nChunk body"

    def test_prepends_the_caption_alone_when_there_is_no_title(self):
        """
        GIVEN a chunk with no title but whose own text has a matching caption
        WHEN enrich() runs with mode="captions"
        THEN only the caption is prepended, still followed by a blank line
        """
        # GIVEN
        chunk = _chunk("Chunk body", title="")
        captions = {chunk_key(chunk.page_content): "What it covers."}

        # WHEN
        enriched = enrich([chunk], mode="captions", captions=captions)

        # THEN
        assert enriched[0].page_content == "What it covers.\n\nChunk body"

    def test_leaves_the_chunk_unchanged_with_no_title_and_no_caption(self):
        """
        GIVEN a chunk with neither a title nor a matching caption
        WHEN enrich() runs with mode="captions"
        THEN there is nothing to prepend, so the text is unchanged
        """
        # GIVEN
        chunk = _chunk("Chunk body", title="")

        # WHEN
        enriched = enrich([chunk], mode="captions", captions={})

        # THEN
        assert enriched[0].page_content == "Chunk body"

    def test_requires_a_captions_mapping(self):
        """
        GIVEN mode="captions" but no captions mapping
        WHEN enrich() is called
        THEN it raises ValueError naming the missing mapping rather than failing
             deep inside the lookup
        """
        # GIVEN / WHEN / THEN
        with pytest.raises(ValueError, match="'captions'"):
            enrich([_chunk("text")], mode="captions")

    def test_chunk_key_is_the_sha256_hex_digest_of_the_chunks_own_text(self):
        """
        GIVEN the text "x"
        WHEN chunk_key() is called
        THEN it returns the sha256 hex digest of that text's UTF-8 bytes
        """
        # GIVEN / WHEN / THEN
        assert chunk_key("x") == hashlib.sha256(b"x").hexdigest()


class TestUnknownMode:
    """An unrecognized mode string fails loudly instead of building without context."""

    def test_rejects_an_unknown_mode(self):
        """
        GIVEN a mode string that is not "none", "heading_path" or "captions"
        WHEN enrich() is called
        THEN it raises ValueError naming the unknown mode
        """
        # GIVEN / WHEN / THEN
        with pytest.raises(ValueError, match="unknown context mode"):
            enrich([_chunk("text")], mode="not_a_real_mode")

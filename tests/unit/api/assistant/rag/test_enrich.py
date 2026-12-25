"""Unit tests for per-chunk context enrichment (fakes only, no network)."""

import hashlib

from langchain_core.documents import Document

from api.assistant.rag.enrich import chunk_key, enrich


def _chunk(text: str, title: str = "Method") -> Document:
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
            "heading_path": "",
            "wave": 1,
        },
    )


class TestEnrich:
    """enrich() prepends the title and a per-chunk caption, keyed by chunk_key()."""

    def test_prepends_the_title_and_caption_when_the_caption_is_found(self):
        """
        GIVEN a chunk whose title is set and whose own text has a matching caption
        WHEN enrich() runs
        THEN the title and caption appear before the chunk's own text, chunk_text
             holds the chunk's own text, and the rest of the metadata is unchanged
        """
        # GIVEN
        chunk = _chunk("Chunk body", title="Doc")
        captions = {chunk_key(chunk.page_content): "What it covers."}

        # WHEN
        enriched = enrich([chunk], captions)

        # THEN
        assert enriched[0].page_content == "Doc. What it covers.\n\nChunk body"
        assert enriched[0].metadata == {**chunk.metadata, "chunk_text": "Chunk body"}

    def test_prepends_the_title_alone_when_no_caption_matches(self):
        """
        GIVEN a chunk whose title is set but whose chunk_key has no entry in captions
        WHEN enrich() runs
        THEN only the title is prepended, still followed by a blank line
        """
        # GIVEN
        chunk = _chunk("Chunk body", title="Doc")

        # WHEN
        enriched = enrich([chunk], {})

        # THEN
        assert enriched[0].page_content == "Doc.\n\nChunk body"
        assert enriched[0].metadata["chunk_text"] == "Chunk body"

    def test_prepends_the_caption_alone_when_there_is_no_title(self):
        """
        GIVEN a chunk with no title but whose own text has a matching caption
        WHEN enrich() runs
        THEN only the caption is prepended, still followed by a blank line
        """
        # GIVEN
        chunk = _chunk("Chunk body", title="")
        captions = {chunk_key(chunk.page_content): "What it covers."}

        # WHEN
        enriched = enrich([chunk], captions)

        # THEN
        assert enriched[0].page_content == "What it covers.\n\nChunk body"

    def test_leaves_the_chunk_unchanged_with_no_title_and_no_caption(self):
        """
        GIVEN a chunk with neither a title nor a matching caption
        WHEN enrich() runs
        THEN there is nothing to prepend, so the text is unchanged
        """
        # GIVEN
        chunk = _chunk("Chunk body", title="")

        # WHEN
        enriched = enrich([chunk], {})

        # THEN
        assert enriched[0].page_content == "Chunk body"
        assert enriched[0].metadata["chunk_text"] == "Chunk body"

    def test_chunk_key_is_the_sha256_hex_digest_of_the_chunks_own_text(self):
        """
        GIVEN the text "x"
        WHEN chunk_key() is called
        THEN it returns the sha256 hex digest of that text's UTF-8 bytes
        """
        # GIVEN / WHEN / THEN
        assert chunk_key("x") == hashlib.sha256(b"x").hexdigest()

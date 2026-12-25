"""Add per-chunk context before embedding: the retrieval lab's context factor.

enrich() returns NEW Documents; the chunk's own metadata (including provenance) is
carried over unchanged except for one addition. Every enriched Document also carries
metadata["chunk_text"], the chunk's own text before enrichment, for every mode
including "none", so a later citation or a source-grounding check can tell the
chunk's own text apart from any model-written text fused into page_content.

Mode "captions" does not generate anything locally: its captions are written outside
this stack, kept in a file in the private corpus repository, and keyed by chunk_key()
on the chunk's own text as split (before enrichment). A chunk whose key has no entry
in that mapping still gets its title prepended on its own.
"""

import hashlib
from collections.abc import Mapping
from typing import Literal

from langchain_core.documents import Document

ContextMode = Literal["none", "heading_path", "captions"]


def chunk_key(text: str) -> str:
    """The key a chunk's caption is stored under: the sha256 hex digest of its own text.

    Two chunks with identical text share a key, and so share a caption.
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _prepend_caption(chunk: Document, captions: Mapping[str, str]) -> Document:
    """Prepend the chunk's own title and its looked-up caption to its text.

    The caption comes from outside this module (see the module docstring); a chunk
    whose chunk_key has no entry in captions falls back to the title on its own.

    :param chunk: The chunk to enrich.
    :param captions: chunk_key(chunk's own text) -> caption.
    :return: A new Document; text is unchanged when there is neither a title nor a
        matching caption.
    """
    title = chunk.metadata.get("title", "")
    caption = captions.get(chunk_key(chunk.page_content), "")
    context = " ".join(part for part in (f"{title}." if title else "", caption) if part)
    text = f"{context}\n\n{chunk.page_content}" if context else chunk.page_content
    return Document(
        page_content=text, metadata={**chunk.metadata, "chunk_text": chunk.page_content}
    )


def _prepend_heading_path(chunk: Document) -> Document:
    """Prepend the chunk's own heading_path metadata to its text.

    :param chunk: The chunk to enrich.
    :return: A new Document; text is unchanged when heading_path is empty.
    """
    heading_path = chunk.metadata.get("heading_path", "")
    text = f"{heading_path}\n\n{chunk.page_content}" if heading_path else chunk.page_content
    return Document(
        page_content=text, metadata={**chunk.metadata, "chunk_text": chunk.page_content}
    )


def enrich(
    chunks: list[Document],
    mode: ContextMode,
    captions: Mapping[str, str] | None = None,
) -> list[Document]:
    """Prepend context to each chunk's text before it is embedded and stored.

    :param chunks: Chunks to enrich (chunkers.split()'s output).
    :param mode: Which context to add.
    :param captions: Required for "captions": chunk_key(chunk's own text) -> caption,
        written outside this module (see the module docstring). Ignored by every
        other mode.
    :return: New Documents with the same metadata and mode-appropriate content.
    :raises ValueError: If mode is "captions" and captions is None, or mode is not one of
        "none", "heading_path", "captions".
    """
    if mode == "none":
        return [
            Document(
                page_content=c.page_content, metadata={**c.metadata, "chunk_text": c.page_content}
            )
            for c in chunks
        ]
    if mode == "heading_path":
        return [_prepend_heading_path(chunk) for chunk in chunks]
    if mode == "captions":
        if captions is None:
            raise ValueError("context mode 'captions' requires a captions mapping")
        return [_prepend_caption(chunk, captions) for chunk in chunks]
    raise ValueError(f"unknown context mode {mode!r}")

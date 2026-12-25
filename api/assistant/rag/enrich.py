"""Put each chunk's context in front of its text before it is embedded and stored.

The context is the document's title and a caption that says what the chunk is about.
Captions are not generated here: they are written outside this stack, kept in a file in the
private corpus repository, and keyed by chunk_key() on the chunk's own text as split. A
chunk whose key has no entry in that mapping still gets its title on its own.

Every enriched Document carries metadata["chunk_text"], the chunk's own text, so a later
citation or a source-grounding check can tell it apart from the title and caption fused into
page_content.
"""

import hashlib
from collections.abc import Mapping

from langchain_core.documents import Document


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


def enrich(chunks: list[Document], captions: Mapping[str, str]) -> list[Document]:
    """Prepend each chunk's title and caption to its text before it is embedded and stored.

    :param chunks: Chunks to enrich (chunkers.split()'s output).
    :param captions: chunk_key(chunk's own text) -> caption (see the module docstring).
    :return: New Documents with the context in their text, the same metadata, and their own
        text in metadata["chunk_text"].
    """
    return [_prepend_caption(chunk, captions) for chunk in chunks]

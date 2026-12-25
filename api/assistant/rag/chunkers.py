"""Split loaded Documents into retrieval-sized chunks.

A document is cut at its markdown headings, and a section longer than the configured size
is cut further.
"""

import re
from dataclasses import dataclass

from langchain_core.documents import Document
from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

from api.assistant.errors import SetupError

_HEADERS_TO_SPLIT_ON = [("#", "h1"), ("##", "h2"), ("###", "h3")]

#: White space other than the line break. MarkdownHeaderTextSplitter drops every character
#: that is not printable, a no-break space or a tab among them, which would glue the words
#: around it together, so each becomes a plain space first.
_SPACE = re.compile(r"[^\S\n]")


@dataclass(frozen=True)
class ChunkerConfig:
    """How large a chunk may be, and how much adjacent ones share.

    :param size: Target chunk size in characters.
    :param overlap_pct: Overlap between adjacent chunks, as a percentage of size.
    """

    size: int = 500
    overlap_pct: int = 10


def _check_sizes(config: ChunkerConfig) -> None:
    """Refuse a size or an overlap that gives no chunks or that a splitter would refuse.

    :param config: size and overlap_pct.
    :raises SetupError: If the size is under 1 or the overlap is not from 0 to 100 percent.
    """
    if config.size < 1 or not 0 <= config.overlap_pct <= 100:
        raise SetupError(
            f"no chunk of {config.size} characters with an overlap of {config.overlap_pct} "
            "percent: the size must be at least 1 and the overlap 0 to 100"
        )


def _heading_path(metadata: dict[str, str]) -> str:
    """Join MarkdownHeaderTextSplitter's h1/h2/h3 metadata into one heading_path string.

    :param metadata: A split section's metadata (only the header levels it fell
        under are present; a header-less document yields an empty dict).
    :return: E.g. "Method > Best compromise", or "" for a header-less section.
    """
    return " > ".join(metadata[key] for key in ("h1", "h2", "h3") if key in metadata)


def split(docs: list[Document], config: ChunkerConfig) -> list[Document]:
    """Split by heading structure, then bound every resulting section's size.

    :param docs: Loaded Documents (loaders.py), each with the eight base metadata keys.
    :param config: size and overlap_pct, which bound the second pass.
    :return: Retrieval-sized chunks. Each chunk's heading_path is the loader's own
        heading_path (loaders.py; "" for markdown, a JSON key path for i18n) and this
        section's "#"-derived path, joined with " > " and skipping whichever side is
        empty - a markdown document keeps just its section path, an i18n document
        with no "#" lines keeps just its loader path, and a document with both gets
        the loader path first.
    :raises SetupError: For a size or an overlap out of range.
    """
    _check_sizes(config)
    header_splitter = MarkdownHeaderTextSplitter(
        headers_to_split_on=_HEADERS_TO_SPLIT_ON, strip_headers=True
    )
    size_splitter = RecursiveCharacterTextSplitter(
        chunk_size=config.size, chunk_overlap=int(config.size * config.overlap_pct / 100)
    )
    chunks = []
    for doc in docs:
        for section in header_splitter.split_text(_SPACE.sub(" ", doc.page_content)):
            heading_path = " > ".join(
                part
                for part in (doc.metadata["heading_path"], _heading_path(section.metadata))
                if part
            )
            base_metadata = {**doc.metadata, "heading_path": heading_path}
            for piece in size_splitter.split_text(section.page_content):
                chunks.append(Document(page_content=piece, metadata=dict(base_metadata)))
    return chunks

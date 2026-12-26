"""Unit tests for chunking loaded Documents (fakes only, no network)."""

import dataclasses
import json

import pytest
from langchain_core.documents import Document

from api.assistant.rag.chunkers import ChunkerConfig, split
from api.assistant.rag.corpus import CorpusSource
from api.assistant.rag.loaders import load_source


def _doc(text: str, heading_path: str = "") -> Document:
    """A Document with the eight base metadata keys loaders.py always sets.

    :param text: The document's page content.
    :param heading_path: The loader-set heading_path - "" (markdown's default) unless
        given, e.g. an i18n JSON key path.
    """
    return Document(
        page_content=text,
        metadata={
            "source": "docs/method-description.md",
            "layer": "public",
            "title": "Method",
            "lang": "en",
            "url": None,
            "sha256": "abc123",
            "heading_path": heading_path,
            "wave": 1,
        },
    )


class TestChunkerConfig:
    """ChunkerConfig is the frozen dataclass the contract fixes."""

    def test_is_frozen(self):
        """
        GIVEN a constructed ChunkerConfig
        WHEN a field is assigned after construction
        THEN it raises, since chunker configs are immutable
        """
        config = ChunkerConfig()
        with pytest.raises(dataclasses.FrozenInstanceError):
            config.size = 999

    def test_defaults(self):
        """
        GIVEN a ChunkerConfig built with no arguments
        WHEN its fields are read
        THEN size is 500 and overlap_pct is 10, the contracted defaults
        """
        config = ChunkerConfig()
        assert config.size == 500
        assert config.overlap_pct == 10


class TestSplit:
    """split() cuts at markdown headings, then bounds the size of every section."""

    def test_splits_by_heading_and_keeps_the_heading_out_of_the_body_text(self):
        """
        GIVEN one document with two H2 sections under one H1
        WHEN split() runs with a generous size
        THEN each section is its own chunk, heading_path joins h1>h2, the heading
             line itself is not in the chunk body, and provenance metadata survives
        """
        # GIVEN
        text = (
            "# Method\n\n"
            "## Best compromise\n\n"
            "It is the midpoint of the mean and the median.\n\n"
            "## Maximum error\n\n"
            "It measures how far the mean and median sit apart.\n"
        )
        config = ChunkerConfig(size=500, overlap_pct=10)

        # WHEN
        chunks = split([_doc(text)], config)

        # THEN
        by_heading = {c.metadata["heading_path"]: c.page_content for c in chunks}
        assert (
            by_heading["Method > Best compromise"]
            == "It is the midpoint of the mean and the median."
        )
        assert by_heading["Method > Maximum error"] == (
            "It measures how far the mean and median sit apart."
        )
        assert "# Method" not in by_heading["Method > Best compromise"]
        assert all(c.metadata["source"] == "docs/method-description.md" for c in chunks)
        assert all(c.metadata["sha256"] == "abc123" for c in chunks)

    def test_bounds_an_oversized_section_into_several_same_heading_chunks(self):
        """
        GIVEN one section whose body exceeds config.size
        WHEN split() runs with a small size and no overlap
        THEN it becomes several chunks, each within size, all under the same heading
        """
        # GIVEN
        text = (
            "## Best compromise\n\n"
            "It is the midpoint of the mean and the median, computed component by "
            "component across lower bound, peak, and upper bound.\n"
        )
        config = ChunkerConfig(size=60, overlap_pct=0)

        # WHEN
        chunks = split([_doc(text)], config)

        # THEN: exact pieces, verified directly against this langchain-text-splitters
        # version (2026-09-14) rather than assumed - the splitter's break points are
        # an implementation detail this test pins down, not a value to guess at.
        assert [c.page_content for c in chunks] == [
            "It is the midpoint of the mean and the median, computed",
            "component by component across lower bound, peak, and upper",
            "bound.",
        ]
        assert all(c.metadata["heading_path"] == "Best compromise" for c in chunks)
        assert all(len(c.page_content) <= 60 for c in chunks)

    def test_overlap_repeats_the_tail_of_the_previous_piece(self):
        """
        GIVEN one section of one-word tokens, longer than config.size
        WHEN split() runs with size=20 and overlap_pct=40 (up to 8 characters)
        THEN each piece after the first starts with the words the previous one ended on
        """
        # GIVEN
        text = "## Letters\n\naaa bbb ccc ddd eee fff ggg hhh iii\n"
        config = ChunkerConfig(size=20, overlap_pct=40)

        # WHEN
        chunks = split([_doc(text)], config)

        # THEN
        assert [c.page_content for c in chunks] == [
            "aaa bbb ccc ddd eee",
            "ddd eee fff ggg hhh",
            "ggg hhh iii",
        ]

    @pytest.mark.parametrize(
        "space",
        ["\u00a0", "\u202f", "\u2009", "\t"],
        ids=["no-break", "narrow no-break", "thin", "tab"],
    )
    def test_keeps_a_space_that_is_not_the_plain_one(self, space):
        """
        GIVEN a heading and a sentence whose words are divided by another kind of space
        WHEN split() runs
        THEN the words are divided by a plain space and not glued
        """
        # GIVEN
        text = f"## V{space}praxi\n\nPopsan\u00fd v{space}sekci.\n"

        # WHEN
        [chunk] = split([_doc(text)], ChunkerConfig())

        # THEN
        assert chunk.page_content == "Popsan\u00fd v sekci."
        assert chunk.metadata["heading_path"] == "V praxi"

    def test_prefers_paragraph_boundaries_over_mid_word_cuts(self):
        """
        GIVEN two short paragraphs that together exceed size
        WHEN split() runs
        THEN the cut falls on the paragraph boundary, not mid-word
        """
        # GIVEN
        text = "First short paragraph here.\n\nSecond short paragraph there."
        config = ChunkerConfig(size=40, overlap_pct=0)

        # WHEN
        chunks = split([_doc(text)], config)

        # THEN
        assert [c.page_content for c in chunks] == [
            "First short paragraph here.",
            "Second short paragraph there.",
        ]
        assert all(c.metadata["source"] == "docs/method-description.md" for c in chunks)

    def test_a_document_with_no_headings_becomes_one_heading_path_of_empty_string(self):
        """
        GIVEN a document with no "#"-prefixed lines (a PDF's or LaTeX's plain text)
        WHEN split() runs
        THEN it still produces a chunk, with heading_path "" rather than raising
        """
        # GIVEN
        text = "Plain text extracted from a PDF. No markdown headings appear in it."
        config = ChunkerConfig(size=500, overlap_pct=10)

        # WHEN
        chunks = split([_doc(text)], config)

        # THEN
        assert len(chunks) == 1
        assert chunks[0].metadata["heading_path"] == ""
        assert chunks[0].page_content == text

    def test_keeps_the_loaders_heading_path_when_the_text_has_no_markdown_headings(self):
        """
        GIVEN an i18n-style Document whose loader set heading_path to a JSON key path,
             with no "#"-prefixed lines in its text
        WHEN split() runs
        THEN the chunk keeps that heading_path, rather than losing it to the
             splitter's own (empty) header metadata
        """
        # GIVEN
        text = "Title: Creating A Project\nStep1: Sign up."
        doc = _doc(text, heading_path="gettingStarted > createProject")
        config = ChunkerConfig(size=500, overlap_pct=10)

        # WHEN
        chunks = split([doc], config)

        # THEN
        assert len(chunks) == 1
        assert chunks[0].metadata["heading_path"] == "gettingStarted > createProject"

    def test_joins_the_loaders_heading_path_with_the_splitters_own(self):
        """
        GIVEN a Document whose loader set a heading_path AND whose text has its own
             "#"-prefixed heading
        WHEN split() runs
        THEN the chunk's heading_path is the loader's path and the splitter's path
             joined with " > ", loader path first
        """
        # GIVEN
        text = "## Best compromise\n\nIt is the midpoint of the mean and the median.\n"
        doc = _doc(text, heading_path="gettingStarted")
        config = ChunkerConfig(size=500, overlap_pct=10)

        # WHEN
        chunks = split([doc], config)

        # THEN
        assert len(chunks) == 1
        assert chunks[0].metadata["heading_path"] == "gettingStarted > Best compromise"


class TestLoaderChunkerIntegration:
    """End-to-end: loaders.load_source's heading_path must survive split()."""

    def test_i18n_json_chunks_keep_their_sections_key_path_as_heading_path(self, tmp_path):
        """
        GIVEN a small nested i18n JSON file loaded through loaders.load_source
        WHEN its Documents are split
        THEN every chunk's heading_path is non-empty and equals its own section's
             key path - i18n text has no "#" lines to derive one from otherwise
        """
        # GIVEN
        data = {
            "gettingStarted": {
                "title": "Getting Started",
                "createProject": {
                    "title": "Creating a Project",
                    "step1": "Sign up.",
                },
            },
        }
        json_path = tmp_path / "frontend" / "src" / "i18n" / "locales" / "en" / "docs.json"
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(json.dumps(data), encoding="utf-8")
        source = CorpusSource(
            path=json_path,
            layer="public",
            kind="i18n_json",
            title="Documentation",
            lang="en",
            url=None,
            wave=1,
        )
        documents = load_source(source)
        config = ChunkerConfig(size=500, overlap_pct=10)

        # WHEN
        chunks = split(documents, config)

        # THEN
        assert len(chunks) == len(documents)
        for document, chunk in zip(documents, chunks, strict=True):
            assert chunk.metadata["heading_path"] != ""
            assert chunk.metadata["heading_path"] == document.metadata["heading_path"]

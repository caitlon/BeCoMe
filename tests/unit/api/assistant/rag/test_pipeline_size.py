"""Unit tests for build_collection's size refusals: no passages at all, and far fewer than
the live collection holds.

Every call that would embed or reach the database is a stand-in that fails the test, so no
test opens a database or reaches a network.
"""

import json
import re
from types import SimpleNamespace

import pytest

from api.assistant.errors import SetupError
from api.assistant.rag import pipeline
from api.assistant.rag.chunkers import ChunkerConfig
from api.assistant.rag.enrich import chunk_key
from api.assistant.rag.pipeline import CollectionSpec, _refuse_shrunken_build, build_collection
from api.assistant.rag.store import collection_chunk_count
from api.config import Settings
from tests.shared.git_repo import track_files

_SENTENCE = "BeCoMe combines the arithmetic mean and the median."


@pytest.fixture(autouse=True)
def _isolated_from_dotenv(tmp_path, monkeypatch):
    """Run each test where no .env exists, so Settings never sees a developer's real corpus."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ASSISTANT_PRIVATE_CORPUS_MANIFEST", raising=False)
    monkeypatch.delenv("ASSISTANT_PRIVATE_CORPUS_DIRS", raising=False)
    monkeypatch.delenv("ASSISTANT_CAPTIONS_FILE", raising=False)


def _must_not_run(*args, **kwargs):
    """Fail the test: a refused build embeds and writes nothing."""
    pytest.fail("a refused build must not embed or reach the database")


@pytest.fixture
def no_writes(monkeypatch) -> None:
    """Make the embedding calls, the engine, the staging table and the publish step fail.

    :param monkeypatch: pytest's monkeypatch.
    """
    embeddings = SimpleNamespace(embed_query=_must_not_run)
    monkeypatch.setattr(pipeline, "make_embeddings", lambda settings: embeddings)
    for name in ("make_engine", "create_collection", "open_store", "_publish_collection"):
        monkeypatch.setattr(pipeline, name, _must_not_run)


def _spec(**overrides) -> CollectionSpec:
    """Build the spec every test here uses.

    :param overrides: Fields of CollectionSpec to replace.
    :return: A collection of the default chunk size.
    """
    fields = {
        "name": "docs_test_size",
        "chunker": ChunkerConfig(size=500, overlap_pct=10),
        "wave": 1,
    }
    return CollectionSpec(**{**fields, **overrides})


def _one_page_settings(tmp_path, **overrides) -> Settings:
    """Write a one-chunk public page with its caption and return settings for a build.

    :param tmp_path: The repository root of the test.
    :param overrides: Fields of Settings to add.
    :return: Settings with no database URL and no embedding server.
    """
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "index.md").write_text(f"# BeCoMe\n\n{_SENTENCE}\n", encoding="utf-8")
    captions_file = tmp_path / "captions.json"
    captions_file.write_text(json.dumps({chunk_key(_SENTENCE): "A caption."}), encoding="utf-8")
    track_files(tmp_path)
    return Settings(
        secret_key="test-secret-key",  # pragma: allowlist secret
        assistant_captions_file=str(captions_file),
        **overrides,
    )


class TestRefuseShrunkenBuild:
    """_refuse_shrunken_build compares a build's size with the live collection's."""

    @pytest.mark.parametrize(
        ("chunk_count", "live_count", "allow_shrink"),
        [
            pytest.param(90, 100, False, id="nine-tenths"),
            pytest.param(101, 100, False, id="more-than-before"),
            pytest.param(5, None, False, id="no-live-collection"),
            pytest.param(5, 0, False, id="empty-live-collection"),
            pytest.param(1, 100, True, id="shrink-allowed"),
        ],
    )
    def test_lets_the_build_through(self, chunk_count, live_count, allow_shrink):
        """
        GIVEN a build that is not far smaller than the live collection, or an allowed shrink
        WHEN _refuse_shrunken_build checks it
        THEN nothing is raised
        """
        # WHEN / THEN
        _refuse_shrunken_build(_spec(allow_shrink=allow_shrink), chunk_count, live_count)

    def test_refuses_a_build_under_nine_tenths_of_the_live_one(self):
        """
        GIVEN a build of 89 chunks against a live collection of 100
        WHEN _refuse_shrunken_build checks it
        THEN it raises SetupError with both counts, the name, what to check, that nothing
             was written and how to let a wanted shrink through
        """
        # WHEN
        with pytest.raises(SetupError) as caught:
            _refuse_shrunken_build(_spec(), 89, 100)

        # THEN
        message = str(caught.value)
        for expected in (
            "89 chunks",
            "100",
            "'docs_test_size'",
            "ASSISTANT_PRIVATE_CORPUS_MANIFEST",
            "--wave",
            "nothing was written",
            "--allow-shrink",
        ):
            assert expected in message


class TestBuildCollectionRefusesAnEmptyBuild:
    """A corpus that gives no chunks stops the build before any embedding or database call."""

    @pytest.mark.asyncio
    async def test_names_the_wave_and_the_public_source(self, tmp_path, monkeypatch, no_writes):
        """
        GIVEN a public page and no local manifest
        WHEN build_collection runs at wave 0, which no source belongs to
        THEN it raises SetupError naming the wave, the repository root and that no local
             manifest is set, without reading the registry, embedding or writing
        """
        # GIVEN
        settings = _one_page_settings(tmp_path)
        monkeypatch.setattr(pipeline, "collection_chunk_count", _must_not_run)

        # WHEN
        with pytest.raises(SetupError) as caught:
            await build_collection(_spec(wave=0), settings, repo_root=tmp_path)

        # THEN
        message = str(caught.value)
        for expected in (
            "wave 0",
            str(tmp_path),
            "no local manifest is set",
            "nothing was written",
            "live collection is unchanged",
        ):
            assert expected in message

    @pytest.mark.asyncio
    async def test_names_the_configured_local_manifest(self, tmp_path, monkeypatch, no_writes):
        """
        GIVEN a public page and a configured local manifest
        WHEN build_collection runs at wave 0
        THEN the SetupError names that manifest
        """
        # GIVEN
        manifest = tmp_path / "manifest.json"
        manifest.write_text("[]", encoding="utf-8")
        settings = _one_page_settings(tmp_path, assistant_private_corpus_manifest=str(manifest))
        monkeypatch.setattr(pipeline, "collection_chunk_count", _must_not_run)

        # WHEN / THEN
        with pytest.raises(SetupError, match=re.escape(f"local manifest {manifest}")):
            await build_collection(_spec(wave=0), settings, repo_root=tmp_path)


class TestBuildCollectionRefusesAShrunkenBuild:
    """A build far smaller than the live collection stops before any embedding or write."""

    @pytest.mark.asyncio
    async def test_reads_the_live_count_and_stops(self, tmp_path, monkeypatch, no_writes):
        """
        GIVEN a one-chunk corpus and a registry that holds 100 chunks for the name
        WHEN build_collection runs
        THEN it asks for that name's count in the configured database and raises before
             embedding or writing
        """
        # GIVEN
        url = "postgresql+psycopg://user@127.0.0.1:1/corpus"
        settings = _one_page_settings(tmp_path, assistant_vector_db_url=url)
        asked: list[tuple[str, str]] = []

        def _live_count(vector_db_url: str, name: str) -> int:
            asked.append((vector_db_url, name))
            return 100

        monkeypatch.setattr(pipeline, "collection_chunk_count", _live_count)

        # WHEN
        with pytest.raises(SetupError, match="--allow-shrink"):
            await build_collection(_spec(), settings, repo_root=tmp_path)

        # THEN
        assert asked == [(url, "docs_test_size")]


class TestCollectionChunkCount:
    """The registry read needs a database URL of its own."""

    def test_refuses_an_empty_url_before_connecting(self, monkeypatch):
        """
        GIVEN no ASSISTANT_VECTOR_DB_URL, which psycopg would read as the machine's default
              server
        WHEN collection_chunk_count is called with the empty string
        THEN it raises SetupError naming the variable, without connecting
        """

        # GIVEN
        def _fail_if_called(*args, **kwargs):
            pytest.fail("an empty URL must not reach psycopg")

        monkeypatch.setattr("api.assistant.rag.store.psycopg.connect", _fail_if_called)

        # WHEN / THEN
        with pytest.raises(SetupError, match="ASSISTANT_VECTOR_DB_URL is not set"):
            collection_chunk_count("", "docs_default")

"""Integration tests for pipeline.py, and for store.py's reads of the registry it writes.

They run against real PostgreSQL+pgvector and a fake embedding HTTP server (fakes the
model server, not the database)."""

import json
import subprocess
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import psycopg
import pytest
from openai import BadRequestError

from api.assistant.errors import SetupError
from api.assistant.rag.chunkers import ChunkerConfig
from api.assistant.rag.enrich import chunk_key
from api.assistant.rag.pipeline import CollectionSpec, build_collection
from api.assistant.rag.retrieval import DocsRetriever, RetrievalConfig
from api.assistant.rag.store import (
    collection_chunk_count,
    collection_versions,
    make_engine,
    open_store,
)
from api.config import Settings
from tests.shared.assistant_fakes import verbatim_query_model
from tests.shared.git_repo import track_files
from tests.shared.pgvector import needs_pgvector

pytestmark = needs_pgvector


@pytest.fixture(autouse=True)
def _isolated_from_dotenv(tmp_path, monkeypatch):
    """Run each test where no .env exists, so Settings never sees a developer's real corpus."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ASSISTANT_PRIVATE_CORPUS_MANIFEST", raising=False)
    monkeypatch.delenv("ASSISTANT_PRIVATE_CORPUS_DIRS", raising=False)
    monkeypatch.delenv("ASSISTANT_CAPTIONS_FILE", raising=False)


class _FakeEmbeddingHandler(BaseHTTPRequestHandler):
    """Answers any POST like a hosted /embeddings endpoint: one fixed 8-d vector per input."""

    def do_POST(self) -> None:
        length = int(self.headers["Content-Length"])
        body = json.loads(self.rfile.read(length))
        inputs = body.get("input", [""])
        if isinstance(inputs, str):
            inputs = [inputs]
        payload = {
            "data": [{"embedding": [0.1] * 8, "index": i} for i in range(len(inputs))],
            "model": body.get("model", "fake"),
            "usage": {"prompt_tokens": 0, "total_tokens": 0},
        }
        response = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, format_str, *args):
        pass  # keep pytest output free of one line per fake HTTP request


@pytest.fixture
def fake_embedding_server():
    """Start a local HTTP server answering like a hosted embeddings endpoint."""
    server = HTTPServer(("127.0.0.1", 0), _FakeEmbeddingHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1"
    finally:
        server.shutdown()
        thread.join()


def _make_failing_after_first_handler() -> type[BaseHTTPRequestHandler]:
    """Build a handler class that answers its first POST like _FakeEmbeddingHandler and
    returns HTTP 400 to every later one.

    A fresh class per call, closing over its own counter: http.server creates one
    handler instance per request, so counting on self would never see past request 1,
    and two servers built from this factory must not share a counter.

    :return: A BaseHTTPRequestHandler subclass for HTTPServer.
    """
    request_count = {"n": 0}

    class _FailingAfterFirstHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            request_count["n"] += 1
            if request_count["n"] == 1:
                _FakeEmbeddingHandler.do_POST(self)
                return
            body = json.dumps(
                {"error": {"message": "simulated failure", "type": "invalid_request_error"}}
            ).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format_str, *args):
            pass  # keep pytest output free of one line per fake HTTP request

    return _FailingAfterFirstHandler


@pytest.fixture
def failing_embedding_server():
    """Start a fake embedding server that answers the dimension probe, then 400s.

    build_collection's first request (embed_query's dimension probe) succeeds; every
    request after that - the document batch - gets HTTP 400, which the openai client
    does not retry, so a build against this server fails fast on the batch embed call.
    """
    server = HTTPServer(("127.0.0.1", 0), _make_failing_after_first_handler())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1"
    finally:
        server.shutdown()
        thread.join()


def _connection_url(postgresql) -> str:
    """Build a postgresql+psycopg:// URL from pytest-postgresql's connection info."""
    info = postgresql.info
    return f"postgresql+psycopg://{info.user}:@{info.host}:{info.port}/{info.dbname}"


class TestBuildCollection:
    """build_collection loads, chunks, embeds, and stores the whole corpus."""

    @pytest.mark.asyncio
    async def test_builds_a_searchable_collection_from_a_tiny_corpus(
        self, tmp_path, postgresql, fake_embedding_server
    ):
        """
        GIVEN a one-file corpus, a fresh PostgreSQL database, and a fake embedding server
        WHEN build_collection runs
        THEN it reports the chunk count, and the collection is searchable afterward
        """
        # GIVEN
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "index.md").write_text(
            "# BeCoMe\n\nBeCoMe combines the arithmetic mean and the median.\n",
            encoding="utf-8",
        )
        track_files(tmp_path)
        settings = Settings(
            secret_key="test-secret-key",
            assistant_vector_db_url=_connection_url(postgresql),
            assistant_embedding_base_url=fake_embedding_server,
            assistant_embedding_model="fake-embedding-model",
            assistant_captions_file=_captions_file(
                tmp_path, "BeCoMe combines the arithmetic mean and the median."
            ),
        )
        spec = CollectionSpec(
            name="docs_test_pipeline",
            chunker=ChunkerConfig(size=500, overlap_pct=10),
            wave=1,
        )

        # WHEN
        chunk_count = (await build_collection(spec, settings, repo_root=tmp_path)).chunk_count

        # THEN: query the collection back through a fresh embeddings client pointed
        # at the same fake server - it always returns the same fixed vector
        # regardless of content, so this checks storage and wiring, not relevance.
        assert chunk_count == 1
        from api.assistant.rag.models import make_embeddings

        engine = make_engine(_connection_url(postgresql))
        try:
            query_embeddings = make_embeddings(settings)
            store = open_store(engine, table="docs_test_pipeline", embeddings=query_embeddings)
            results = await store.asimilarity_search_with_score("mean and median", k=1)
            assert len(results) == 1
            assert results[0][0].page_content == (
                "BeCoMe. A caption.\n\nBeCoMe combines the arithmetic mean and the median."
            )
        finally:
            await engine.close()


class TestBuildCollectionWithCaptions:
    """A build reads the caption file and logs how many chunks got none."""

    @pytest.mark.asyncio
    async def test_builds_a_collection_with_file_read_captions(
        self, tmp_path, postgresql, fake_embedding_server, caplog
    ):
        """
        GIVEN a two-chunk corpus and a captions file covering all chunks but one
        WHEN build_collection runs
        THEN the captioned chunk's stored text starts with its title and caption, and
             a warning names how many chunks had no matching caption
        """
        # GIVEN
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "index.md").write_text(
            "# BeCoMe\n\n"
            "## First\n\n"
            "BeCoMe combines the arithmetic mean and the median.\n\n"
            "## Second\n\n"
            "The best compromise minimizes the total distance to every opinion.\n",
            encoding="utf-8",
        )
        track_files(tmp_path)
        captions_file = tmp_path / "captions.json"
        captions_file.write_text(
            json.dumps(
                {
                    chunk_key(
                        "BeCoMe combines the arithmetic mean and the median."
                    ): "Introduces the aggregation method."
                }
            ),
            encoding="utf-8",
        )
        settings = Settings(
            secret_key="test-secret-key",
            assistant_vector_db_url=_connection_url(postgresql),
            assistant_embedding_base_url=fake_embedding_server,
            assistant_embedding_model="fake-embedding-model",
            assistant_captions_file=str(captions_file),
        )
        spec = CollectionSpec(
            name="docs_test_captions",
            chunker=ChunkerConfig(size=500, overlap_pct=10),
            wave=1,
        )

        # WHEN
        chunk_count = (await build_collection(spec, settings, repo_root=tmp_path)).chunk_count

        # THEN: the captioned chunk's stored text carries its title and caption
        assert chunk_count == 2
        from api.assistant.rag.models import make_embeddings

        engine = make_engine(_connection_url(postgresql))
        try:
            query_embeddings = make_embeddings(settings)
            store = open_store(engine, table="docs_test_captions", embeddings=query_embeddings)
            results = await store.asimilarity_search_with_score("mean and median", k=1)
            assert len(results) == 1
            assert results[0][0].page_content.startswith(
                "BeCoMe. Introduces the aggregation method.\n\n"
            )
        finally:
            await engine.close()

        # AND: the one chunk with no matching caption was logged, by count only
        missing_records = [
            record
            for record in caplog.records
            if getattr(record, "event", None) == "assistant_captions_missing"
        ]
        assert len(missing_records) == 1
        assert missing_records[0].missing == 1
        assert missing_records[0].total == 2

    @pytest.mark.asyncio
    async def test_the_retriever_returns_the_chunks_own_text_without_the_caption(
        self, tmp_path, postgresql, fake_embedding_server
    ):
        """
        GIVEN a captioned collection built from a one-chunk corpus
        WHEN DocsRetriever searches it
        THEN chunk_text is the chunk's own text alone, while text is still the full
             indexed text that starts with the title and caption
        """
        # GIVEN
        own_text = "BeCoMe combines the arithmetic mean and the median."
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "index.md").write_text(f"# BeCoMe\n\n{own_text}\n", encoding="utf-8")
        track_files(tmp_path)
        captions_file = tmp_path / "captions.json"
        captions_file.write_text(
            json.dumps({chunk_key(own_text): "Introduces the aggregation method."}),
            encoding="utf-8",
        )
        settings = Settings(
            secret_key="test-secret-key",
            assistant_vector_db_url=_connection_url(postgresql),
            assistant_embedding_base_url=fake_embedding_server,
            assistant_embedding_model="fake-embedding-model",
            assistant_captions_file=str(captions_file),
        )
        spec = CollectionSpec(
            name="docs_test_captions_retrieval",
            chunker=ChunkerConfig(size=500, overlap_pct=10),
            wave=1,
        )
        await build_collection(spec, settings, repo_root=tmp_path)
        from api.assistant.rag.models import make_embeddings

        engine = make_engine(_connection_url(postgresql))
        try:
            store = open_store(
                engine, table="docs_test_captions_retrieval", embeddings=make_embeddings(settings)
            )
            retriever = DocsRetriever(
                store=store, config=RetrievalConfig(k=1), llm=verbatim_query_model()
            )

            # WHEN
            retrieved = await retriever.search("mean and median")
        finally:
            await engine.close()

        # THEN
        assert len(retrieved) == 1
        assert retrieved[0].chunk_text == own_text
        assert retrieved[0].text.startswith("BeCoMe. Introduces the aggregation method.\n\n")


def _captions_file(folder: Path, *chunk_texts: str) -> str:
    """Write a captions file that captions each of the given chunks "A caption.".

    :param folder: Where the file goes.
    :param chunk_texts: The own texts of the captioned chunks.
    :return: The file's path, for Settings.assistant_captions_file.
    """
    path = folder / "captions.json"
    path.write_text(
        json.dumps({chunk_key(text): "A caption." for text in chunk_texts}), encoding="utf-8"
    )
    return str(path)


def _write_sections(repo_root: Path, *sentences: str) -> None:
    """Write the one public page, a section for each sentence, and make repo_root a checkout.

    :param repo_root: The repository root of the test.
    :param sentences: The own texts of the page's chunks.
    """
    (repo_root / "docs").mkdir(exist_ok=True)
    sections = "".join(
        f"## Part {number}\n\n{sentence}\n\n" for number, sentence in enumerate(sentences, 1)
    )
    (repo_root / "docs" / "index.md").write_text(f"# BeCoMe\n\n{sections}", encoding="utf-8")
    track_files(repo_root)


def _build_settings(postgresql, fake_embedding_server, captions_file: str) -> Settings:
    """Settings for a build of the public layer alone.

    :param postgresql: The pytest-postgresql fixture.
    :param fake_embedding_server: fake_embedding_server's base URL.
    :param captions_file: The captions file's path.
    :return: Settings pointed at that database and that fake embedding server.
    """
    return Settings(
        secret_key="test-secret-key",
        assistant_vector_db_url=_connection_url(postgresql),
        assistant_embedding_base_url=fake_embedding_server,
        assistant_embedding_model="fake-embedding-model",
        assistant_captions_file=captions_file,
    )


def _stored_texts(postgresql, name: str) -> tuple[list[str], bool]:
    """Read one collection's stored texts and whether its staging table exists.

    Commits afterwards: a read left in an open transaction holds a lock that a later
    build's DROP TABLE would wait on.

    :param postgresql: The pytest-postgresql fixture.
    :param name: The collection's table name.
    :return: The stored texts in order of text, and True when the staging table exists.
    """
    with postgresql.cursor() as cursor:
        cursor.execute(
            psycopg.sql.SQL("SELECT content FROM {} ORDER BY content").format(
                psycopg.sql.Identifier(name)
            )
        )
        texts = [row[0] for row in cursor.fetchall()]
        cursor.execute("SELECT to_regclass(%s)", (f"public.{name}_staging",))
        staging_exists = cursor.fetchone()[0] is not None
    postgresql.commit()
    return texts, staging_exists


def _plain_dsn(url: str) -> str:
    """Strip the "+psycopg" SQLAlchemy driver suffix for a plain psycopg connection."""
    return url.replace("postgresql+psycopg://", "postgresql://")


async def _registry_rows(postgresql, name: str) -> list[tuple]:
    """Read one collection's registry rows back through a plain psycopg connection."""
    dsn = _plain_dsn(_connection_url(postgresql))
    async with await psycopg.AsyncConnection.connect(dsn) as conn, conn.cursor() as cursor:
        await cursor.execute(
            "SELECT chunker_strategy, context_mode, wave, embedding_model, chunk_count, "
            "app_version, corpus_version FROM assistant_collections WHERE name = %s",
            (name,),
        )
        return await cursor.fetchall()


async def _registry_snapshot(postgresql, name: str) -> tuple | None:
    """Read (chunk_count, corpus_hash, created_at) for one collection's registry row.

    :param postgresql: The pytest-postgresql fixture.
    :param name: The collection name (assistant_collections.name).
    :return: That row, or None if there is no registry row for name.
    """
    dsn = _plain_dsn(_connection_url(postgresql))
    async with await psycopg.AsyncConnection.connect(dsn) as conn, conn.cursor() as cursor:
        await cursor.execute(
            "SELECT chunk_count, corpus_hash, created_at FROM assistant_collections "
            "WHERE name = %s",
            (name,),
        )
        return await cursor.fetchone()


@pytest.fixture
def tagged_corpus(tmp_path):
    """A local corpus that is its own git repository, tagged wave-1.

    Also lays down a one-file docs/ tree next to it, matching a real checkout's shape,
    for the two tests (TestCollectionRegistry and TestFetchCollectionRow) that need a
    local layer with a real, deterministic corpus_version.

    :return: The corpus directory (tmp_path/supplementary/assistant/corpus).
    """
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "index.md").write_text("# BeCoMe\n\nOne sentence.\n", encoding="utf-8")
    track_files(tmp_path)
    corpus = tmp_path / "supplementary" / "assistant" / "corpus"
    (corpus / "wave-1").mkdir(parents=True)
    (corpus / "wave-1" / "note.txt").write_text("BeCoMe in one line.", encoding="utf-8")
    (corpus / "manifest.json").write_text(
        json.dumps([{"path": "wave-1/note.txt", "title": "Note", "lang": "en", "wave": 1}]),
        encoding="utf-8",
    )
    for args in (("init",), ("add", "-A"), ("commit", "-m", "wave 1"), ("tag", "wave-1")):
        subprocess.run(  # noqa: S603 - fixed git argv plus a pytest tmp_path
            [  # noqa: S607 - fixed argv, no shell
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "-C",
                str(corpus),
                *args,
            ],
            check=True,
            capture_output=True,
        )
    return corpus


def _tagged_corpus_settings(postgresql, fake_embedding_server, corpus) -> Settings:
    """Settings for a build against tagged_corpus's local corpus.

    :param postgresql: The pytest-postgresql fixture.
    :param fake_embedding_server: fake_embedding_server's base URL.
    :param corpus: tagged_corpus's return value.
    :return: Settings pointed at that database, that fake embedding server, and that
        corpus's manifest.
    """
    return Settings(
        secret_key="test-secret-key",
        assistant_vector_db_url=_connection_url(postgresql),
        assistant_embedding_base_url=fake_embedding_server,
        assistant_embedding_model="fake-embedding-model",
        assistant_private_corpus_dirs=[str(corpus)],
        assistant_private_corpus_manifest=str(corpus / "manifest.json"),
        assistant_captions_file=_captions_file(corpus.parent, "One sentence."),
    )


class TestCollectionRegistry:
    """build_collection records every build in the assistant_collections table."""

    @pytest.mark.asyncio
    async def test_records_and_updates_one_row_per_collection_name(
        self, tmp_path, postgresql, fake_embedding_server
    ):
        """
        GIVEN a tiny corpus outside any git repository and a fresh database
        WHEN build_collection runs twice for the same collection name
        THEN assistant_collections holds exactly one row, updated the second time, with
            both versions empty
        """
        # GIVEN
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "index.md").write_text("# BeCoMe\n\nOne sentence.\n", encoding="utf-8")
        track_files(tmp_path)
        settings = Settings(
            secret_key="test-secret-key",
            assistant_vector_db_url=_connection_url(postgresql),
            assistant_embedding_base_url=fake_embedding_server,
            assistant_embedding_model="fake-embedding-model",
            assistant_captions_file=_captions_file(tmp_path, "One sentence."),
        )
        spec = CollectionSpec(
            name="docs_test_registry",
            chunker=ChunkerConfig(size=500, overlap_pct=10),
            wave=1,
        )

        # WHEN
        await build_collection(spec, settings, repo_root=tmp_path)
        await build_collection(spec, settings, repo_root=tmp_path)

        # THEN
        rows = await _registry_rows(postgresql, spec.name)
        assert len(rows) == 1
        strategy, context_mode, wave, embedding_model, chunk_count, app_version, corpus_version = (
            rows[0]
        )
        assert strategy == "markdown_headers"
        assert context_mode == "captions"
        assert wave == 1
        assert embedding_model == "fake-embedding-model"
        assert chunk_count == 1
        assert app_version is None
        assert corpus_version is None

    @pytest.mark.asyncio
    async def test_records_the_version_of_a_git_backed_local_corpus(
        self, tmp_path, postgresql, fake_embedding_server, tagged_corpus
    ):
        """
        GIVEN a local corpus that is its own git repository, tagged wave-1
        WHEN build_collection runs with that corpus's manifest
        THEN the registry row carries corpus_version "wave-1"
        """
        # GIVEN
        settings = _tagged_corpus_settings(postgresql, fake_embedding_server, tagged_corpus)
        spec = CollectionSpec(
            name="docs_test_registry_versions",
            chunker=ChunkerConfig(size=500, overlap_pct=10),
            wave=1,
        )

        # WHEN
        await build_collection(spec, settings, repo_root=tmp_path)

        # THEN
        rows = await _registry_rows(postgresql, spec.name)
        assert rows[0][-1] == "wave-1"


class TestRebuild:
    """A second build with the same name replaces the collection instead of appending."""

    @pytest.mark.asyncio
    async def test_a_second_build_replaces_the_first(
        self, tmp_path, postgresql, fake_embedding_server
    ):
        """
        GIVEN a one-file corpus and a fresh database
        WHEN build_collection runs twice with the same spec
        THEN the table holds exactly chunk_count rows, and no staging table is left
             behind
        """
        # GIVEN
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "index.md").write_text(
            "# BeCoMe\n\nOne alpha sentence.\n", encoding="utf-8"
        )
        track_files(tmp_path)
        settings = Settings(
            secret_key="test-secret-key",
            assistant_vector_db_url=_connection_url(postgresql),
            assistant_embedding_base_url=fake_embedding_server,
            assistant_embedding_model="fake-embedding-model",
            assistant_captions_file=_captions_file(tmp_path, "One alpha sentence."),
        )
        spec = CollectionSpec(
            name="docs_test_rebuild",
            chunker=ChunkerConfig(size=500, overlap_pct=10),
            wave=1,
        )

        # WHEN
        await build_collection(spec, settings, repo_root=tmp_path)
        chunk_count = (await build_collection(spec, settings, repo_root=tmp_path)).chunk_count

        # THEN
        assert chunk_count == 1
        with postgresql.cursor() as cursor:
            cursor.execute(
                psycopg.sql.SQL("SELECT count(*) FROM {}").format(psycopg.sql.Identifier(spec.name))
            )
            assert cursor.fetchone()[0] == chunk_count
            cursor.execute("SELECT to_regclass(%s)", (f"public.{spec.name}_staging",))
            assert cursor.fetchone()[0] is None
        # postgresql.cursor() does not autocommit (psycopg3 default): leaving this
        # open would hold a lock "idle in transaction" past the end of the test.
        postgresql.commit()

    @pytest.mark.asyncio
    async def test_a_failed_build_keeps_the_previous_collection(
        self, tmp_path, postgresql, fake_embedding_server, failing_embedding_server
    ):
        """
        GIVEN a first successful build of a corpus whose one sentence contains "alpha"
        WHEN the corpus changes to a sentence with "beta" and a second build runs
             against a fake embedding server that 400s every request after the
             dimension probe
        THEN build_collection raises, the table still holds exactly the "alpha" row,
             and the registry row (chunk_count, corpus_hash, created_at) is unchanged
        AND WHEN a third build runs against the normal fake server
        THEN the table holds exactly the "beta" row and no staging table remains
        """
        # GIVEN
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "index.md").write_text(
            "# BeCoMe\n\nOne alpha sentence.\n", encoding="utf-8"
        )
        track_files(tmp_path)
        vector_db_url = _connection_url(postgresql)
        captions_file = _captions_file(tmp_path, "One alpha sentence.", "One beta sentence.")
        settings = Settings(
            secret_key="test-secret-key",
            assistant_vector_db_url=vector_db_url,
            assistant_embedding_base_url=fake_embedding_server,
            assistant_embedding_model="fake-embedding-model",
            assistant_captions_file=captions_file,
        )
        spec = CollectionSpec(
            name="docs_test_rebuild_failure",
            chunker=ChunkerConfig(size=500, overlap_pct=10),
            wave=1,
        )
        await build_collection(spec, settings, repo_root=tmp_path)
        before = await _registry_snapshot(postgresql, spec.name)

        # WHEN: the corpus changes and the second build hits a server that 400s
        # every request after the dimension probe
        (tmp_path / "docs" / "index.md").write_text(
            "# BeCoMe\n\nOne beta sentence.\n", encoding="utf-8"
        )
        failing_settings = Settings(
            secret_key="test-secret-key",
            assistant_vector_db_url=vector_db_url,
            assistant_embedding_base_url=failing_embedding_server,
            assistant_embedding_model="fake-embedding-model",
            assistant_captions_file=captions_file,
        )

        # THEN
        with pytest.raises(BadRequestError):
            await build_collection(spec, failing_settings, repo_root=tmp_path)
        with postgresql.cursor() as cursor:
            cursor.execute(
                psycopg.sql.SQL("SELECT content FROM {}").format(psycopg.sql.Identifier(spec.name))
            )
            rows = cursor.fetchall()
            cursor.execute("SELECT to_regclass(%s)", (f"public.{spec.name}_staging",))
            staging_exists = cursor.fetchone()[0]
        # Closing the cursor does not end the connection's transaction (psycopg3
        # defaults to autocommit=False): left open, the read above's lock on
        # spec.name would block the third build's DROP TABLE further down, forever.
        postgresql.commit()
        assert len(rows) == 1
        assert rows[0][0] == "BeCoMe. A caption.\n\nOne alpha sentence."
        # The failed build never reaches the swap, so the staging table it wrote
        # is left behind until the next successful build replaces it.
        assert staging_exists is not None
        assert await _registry_snapshot(postgresql, spec.name) == before

        # AND WHEN
        chunk_count = (await build_collection(spec, settings, repo_root=tmp_path)).chunk_count

        # THEN
        assert chunk_count == 1
        with postgresql.cursor() as cursor:
            cursor.execute(
                psycopg.sql.SQL("SELECT content FROM {}").format(psycopg.sql.Identifier(spec.name))
            )
            rows = cursor.fetchall()
            assert len(rows) == 1
            assert rows[0][0] == "BeCoMe. A caption.\n\nOne beta sentence."
            cursor.execute("SELECT to_regclass(%s)", (f"public.{spec.name}_staging",))
            assert cursor.fetchone()[0] is None
        postgresql.commit()

    @pytest.mark.asyncio
    async def test_a_build_with_no_passages_keeps_the_previous_collection(
        self, tmp_path, postgresql, fake_embedding_server
    ):
        """
        GIVEN a successful first build
        WHEN a second build runs at wave 0, which no source belongs to
        THEN it raises, the table and the registry row are unchanged, and no staging table
             was created
        """
        # GIVEN
        _write_sections(tmp_path, "One alpha sentence.")
        settings = _build_settings(
            postgresql, fake_embedding_server, _captions_file(tmp_path, "One alpha sentence.")
        )
        spec = CollectionSpec(
            name="docs_test_empty_build",
            chunker=ChunkerConfig(size=500, overlap_pct=10),
            wave=1,
        )
        await build_collection(spec, settings, repo_root=tmp_path)
        before = await _registry_snapshot(postgresql, spec.name)

        # WHEN
        with pytest.raises(SetupError, match="wave 0"):
            await build_collection(replace(spec, wave=0), settings, repo_root=tmp_path)

        # THEN
        assert _stored_texts(postgresql, spec.name) == (
            ["BeCoMe. A caption.\n\nOne alpha sentence."],
            False,
        )
        assert await _registry_snapshot(postgresql, spec.name) == before

    @pytest.mark.asyncio
    async def test_a_far_smaller_build_needs_allow_shrink(
        self, tmp_path, postgresql, fake_embedding_server
    ):
        """
        GIVEN a successful build of a page with three sections
        WHEN the page shrinks to one section and a second build runs
        THEN it raises and the table and the registry row are unchanged
        AND WHEN the same build runs with allow_shrink
        THEN it replaces the collection and the registry holds the new count
        """
        # GIVEN
        sentences = ("One alpha sentence.", "One beta sentence.", "One gamma sentence.")
        _write_sections(tmp_path, *sentences)
        settings = _build_settings(
            postgresql, fake_embedding_server, _captions_file(tmp_path, *sentences)
        )
        spec = CollectionSpec(
            name="docs_test_shrunken_build",
            chunker=ChunkerConfig(size=500, overlap_pct=10),
            wave=1,
        )
        await build_collection(spec, settings, repo_root=tmp_path)
        texts_before = _stored_texts(postgresql, spec.name)
        before = await _registry_snapshot(postgresql, spec.name)
        assert before[0] == 3
        _write_sections(tmp_path, "One alpha sentence.")

        # WHEN
        with pytest.raises(SetupError, match="--allow-shrink"):
            await build_collection(spec, settings, repo_root=tmp_path)

        # THEN
        assert _stored_texts(postgresql, spec.name) == texts_before
        assert await _registry_snapshot(postgresql, spec.name) == before

        # AND WHEN
        report = await build_collection(
            replace(spec, allow_shrink=True), settings, repo_root=tmp_path
        )

        # THEN
        assert report.chunk_count == 1
        assert _stored_texts(postgresql, spec.name) == (
            ["BeCoMe. A caption.\n\nOne alpha sentence."],
            False,
        )
        assert (await _registry_snapshot(postgresql, spec.name))[0] == 1


class TestCollectionVersions:
    """store.py's collection_versions reads back what pipeline.py records.

    An integration test, not a unit test: it runs both sides of the same table against a
    real database, so a future rename of assistant_collections.app_version or
    .corpus_version in pipeline.py's CREATE TABLE/INSERT fails here (UndefinedColumn)
    instead of only surfacing when someone runs the eval script against a real collection.
    """

    @pytest.mark.asyncio
    async def test_reads_back_the_versions_build_collection_recorded(
        self, tmp_path, postgresql, fake_embedding_server, tagged_corpus
    ):
        """
        GIVEN a local corpus that is its own git repository, tagged wave-1, indexed by
            build_collection
        WHEN collection_versions reads that collection's registry row
        THEN it returns the same app_version and corpus_version the registry holds
        """
        # GIVEN
        settings = _tagged_corpus_settings(postgresql, fake_embedding_server, tagged_corpus)
        vector_db_url = settings.assistant_vector_db_url
        spec = CollectionSpec(
            name="docs_test_collection_versions",
            chunker=ChunkerConfig(size=500, overlap_pct=10),
            wave=1,
        )
        await build_collection(spec, settings, repo_root=tmp_path)

        # WHEN
        row = collection_versions(vector_db_url, spec.name)

        # THEN: matches what the registry actually holds, cross-checked independently
        assert row == (None, "wave-1")
        registry_rows = await _registry_rows(postgresql, spec.name)
        assert row == registry_rows[0][-2:]

    def test_returns_none_for_an_unknown_collection_name(self, postgresql):
        """
        GIVEN a fresh database with no assistant_collections row for a given name
        WHEN collection_versions looks it up
        THEN it returns None rather than raising
        """
        # WHEN
        row = collection_versions(_connection_url(postgresql), "does_not_exist")

        # THEN
        assert row is None


class TestCollectionChunkCount:
    """store.py's collection_chunk_count reads the size pipeline.py records."""

    def test_returns_none_without_a_registry_table(self, postgresql):
        """
        GIVEN a fresh database, where no build has created the registry table
        WHEN collection_chunk_count looks a collection up
        THEN it returns None rather than raising
        """
        # WHEN
        count = collection_chunk_count(_connection_url(postgresql), "docs_default")

        # THEN
        assert count is None

    @pytest.mark.asyncio
    async def test_reads_the_recorded_count_and_none_for_an_unknown_name(
        self, tmp_path, postgresql, fake_embedding_server
    ):
        """
        GIVEN a collection of two chunks indexed by build_collection
        WHEN collection_chunk_count looks up that name and one that has no registry row
        THEN it returns 2 for the first and None for the second
        """
        # GIVEN
        sentences = ("One alpha sentence.", "One beta sentence.")
        _write_sections(tmp_path, *sentences)
        settings = _build_settings(
            postgresql, fake_embedding_server, _captions_file(tmp_path, *sentences)
        )
        spec = CollectionSpec(
            name="docs_test_chunk_count",
            chunker=ChunkerConfig(size=500, overlap_pct=10),
            wave=1,
        )
        await build_collection(spec, settings, repo_root=tmp_path)
        vector_db_url = settings.assistant_vector_db_url

        # WHEN
        recorded = collection_chunk_count(vector_db_url, spec.name)
        unknown = collection_chunk_count(vector_db_url, "does_not_exist")

        # THEN
        assert recorded == 2
        assert unknown is None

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

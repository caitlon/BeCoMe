"""Build one named collection end to end: manifest -> load -> chunk -> screen -> embed -> store.

Used only by scripts/assistant/ingest.py; the running API server never calls this.
"""

import hashlib
import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import psycopg
from langchain_core.documents import Document

from api.assistant.errors import SetupError
from api.assistant.rag.chunkers import ChunkerConfig, split
from api.assistant.rag.corpus import build_manifest, read_json_file
from api.assistant.rag.enrich import chunk_key, enrich
from api.assistant.rag.loaders import load_source
from api.assistant.rag.models import make_embeddings
from api.assistant.rag.screening import FlaggedChunk, screen_chunks
from api.assistant.rag.store import (
    collection_chunk_count,
    create_collection,
    libpq_dsn,
    make_engine,
    open_store,
    staging_table,
    swap_in_staging,
)
from api.config import Settings

logger = logging.getLogger(__name__)

# Loaded databases hold these registry columns as NOT NULL, and the build creates the table only
# when it is missing.
_CHUNKER_STRATEGY = "markdown_headers"
_CONTEXT_MODE = "captions"

# Losing the private layer loses about half the passages and losing one long chapter over a
# tenth, while edits between two loads move the count by a few.
_SMALLEST_REBUILD_SHARE = 0.9


@dataclass(frozen=True)
class CollectionSpec:
    """Which chunk sizes and corpus wave one named collection represents.

    :param name: The collection's table name in the assistant's vector database.
    :param chunker: Chunk size and overlap for this collection.
    :param wave: Highest corpus wave to include (see corpus.py::build_manifest).
    :param accepted_flagged: `screening_key`s of chunks outside the public layer the owner read, judged
        harmless and let through screening.py's stop.
    :param allow_shrink: Let the build replace a live collection with one that has far fewer
        chunks.
    """

    name: str
    chunker: ChunkerConfig
    wave: int
    accepted_flagged: frozenset[str] = frozenset()
    allow_shrink: bool = False


@dataclass(frozen=True)
class BuildReport:
    """What one build wrote, and which of its chunks looked like planted instructions.

    :param chunk_count: Number of chunks written to the collection.
    :param flagged: The chunks screening.py flagged that the build went on with: every
        public-layer one and the ones outside it the owner accepted by key. They are written
        like any other; the report only tells the owner where to look.
    """

    chunk_count: int
    flagged: list[FlaggedChunk]


class FlaggedChunksError(Exception):
    """The build stopped because chunks outside the public layer look like planted instructions.

    The message carries counts only, never chunk text.

    :param flagged: Every chunk screening.py flagged, in corpus order.
    :param blocking: The ones outside the public layer whose key the owner has not accepted.
    """

    def __init__(self, flagged: list[FlaggedChunk], blocking: list[FlaggedChunk]) -> None:
        """Keep both lists and describe the stop by their sizes.

        :param flagged: Every flagged chunk.
        :param blocking: The flagged chunks outside the public layer that are not accepted.
        """
        super().__init__(
            f"{len(blocking)} of {len(flagged)} flagged chunks outside the public layer "
            "were not accepted; nothing was written"
        )
        self.flagged = flagged
        self.blocking = blocking


def _corpus_hash(chunks: list[Document]) -> str:
    """Hash a chunk set for change detection: same content in, same hash out.

    :param chunks: The chunks about to be written to a collection.
    :return: One hex digest over every chunk's own sha256 (loaders.py), sorted so the
        result does not depend on load order.
    """
    combined = "".join(sorted(chunk.metadata["sha256"] for chunk in chunks))
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()


def _refuse_shrunken_build(spec: CollectionSpec, chunk_count: int, live_count: int | None) -> None:
    """Stop a build that would replace the live collection with a far smaller one.

    :param spec: The collection being built.
    :param chunk_count: How many chunks this build has.
    :param live_count: The live collection's chunk_count in the registry, or None when the
        registry has no row for it.
    :return: None.
    :raises SetupError: If there is a live count, spec.allow_shrink is off and chunk_count
        is under _SMALLEST_REBUILD_SHARE of it.
    """
    if (
        live_count is not None
        and not spec.allow_shrink
        and chunk_count < _SMALLEST_REBUILD_SHARE * live_count
    ):
        raise SetupError(
            f"this build has {chunk_count} chunks and the live collection {spec.name!r} has "
            f"{live_count}, so nothing was written and the live collection is unchanged; check "
            "ASSISTANT_PRIVATE_CORPUS_MANIFEST and --wave, or rerun with --allow-shrink if the "
            "shrink is wanted"
        )


def git_version(repo_dir: Path) -> str | None:
    """Name the commit a git repository is checked out at, for the build registry.

    :param repo_dir: The repository's root: the BeCoMe checkout, or the private corpus
        repository that holds the local manifest.
    :return: `git describe --tags --always --dirty` output such as "wave-1",
        "wave-1-2-g1a2b3c4" or "1a2b3c4-dirty"; None when git is not installed or
        repo_dir is not itself a repository root. Without that check, a plain folder
        inside the BeCoMe checkout would report BeCoMe's commit as the corpus version.
    """
    git = shutil.which("git")
    if git is None or not (repo_dir / ".git").exists():
        return None
    # S603 is safe here: git's own resolved path and fixed flags, no shell.
    result = subprocess.run(  # noqa: S603
        [git, "-C", str(repo_dir), "describe", "--tags", "--always", "--dirty"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else None


async def _publish_collection(
    vector_db_url: str,
    spec: CollectionSpec,
    embedding_model: str,
    corpus_hash: str,
    chunk_count: int,
    app_version: str | None,
    corpus_version: str | None,
) -> None:
    """Swap the freshly built staging table live and upsert its registry row.

    Both happen in this one connection's transaction, committed together at the end:
    swap_in_staging's DDL and the registry upsert either both take effect or neither
    does, so a reader never finds a table the assistant_collections registry does not
    describe. Creates the registry table on first use. Never touched by Alembic: it
    lives in the assistant's own database, entirely separate from the application's.

    :param vector_db_url: Settings.assistant_vector_db_url.
    :param spec: The collection's chunker and wave; spec.name is the collection
        going live, staging_table(spec.name) its already-built staging table.
    :param embedding_model: Which embedding model produced these vectors.
    :param corpus_hash: _corpus_hash() of the chunks just written.
    :param chunk_count: How many chunks this build wrote.
    :param app_version: git_version() of the BeCoMe checkout, or None.
    :param corpus_version: git_version() of the private corpus repository, or None
        when there is no local layer or it is not a repository.
    """
    async with await psycopg.AsyncConnection.connect(libpq_dsn(vector_db_url)) as conn:
        await swap_in_staging(conn, spec.name)
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS assistant_collections (
                name TEXT PRIMARY KEY,
                chunker_strategy TEXT NOT NULL,
                chunk_size INTEGER NOT NULL,
                overlap_pct INTEGER NOT NULL,
                context_mode TEXT NOT NULL,
                wave INTEGER NOT NULL,
                embedding_model TEXT NOT NULL,
                corpus_hash TEXT NOT NULL,
                chunk_count INTEGER NOT NULL,
                app_version TEXT,
                corpus_version TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        await conn.execute(
            """
            INSERT INTO assistant_collections
                (name, chunker_strategy, chunk_size, overlap_pct, context_mode, wave,
                 embedding_model, corpus_hash, chunk_count, app_version, corpus_version)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (name) DO UPDATE SET
                chunker_strategy = EXCLUDED.chunker_strategy,
                chunk_size = EXCLUDED.chunk_size,
                overlap_pct = EXCLUDED.overlap_pct,
                context_mode = EXCLUDED.context_mode,
                wave = EXCLUDED.wave,
                embedding_model = EXCLUDED.embedding_model,
                corpus_hash = EXCLUDED.corpus_hash,
                chunk_count = EXCLUDED.chunk_count,
                app_version = EXCLUDED.app_version,
                corpus_version = EXCLUDED.corpus_version,
                created_at = now()
            """,
            (
                spec.name,
                _CHUNKER_STRATEGY,
                spec.chunker.size,
                spec.chunker.overlap_pct,
                _CONTEXT_MODE,
                spec.wave,
                embedding_model,
                corpus_hash,
                chunk_count,
                app_version,
                corpus_version,
            ),
        )
        await conn.commit()


def load_captions(settings: Settings, repo_root: Path) -> dict[str, str]:
    """Load the chunk_key -> caption mapping a build puts in front of its chunks.

    The file is written outside this stack (see enrich.py's module docstring) and
    kept in the private corpus repository, next to the local manifest.

    :param settings: Application settings; assistant_captions_file names the file.
    :param repo_root: Repository root; a relative assistant_captions_file resolves
        from here, the same way assistant_private_corpus_manifest does - an
        absolute path wins the join.
    :return: chunk_key(chunk's own text) -> caption, as read from that file.
    :raises MissingFileError: If assistant_captions_file is set but does not resolve
        to an existing file.
    :raises SetupError: If assistant_captions_file is not set, or the file's content
        is not a JSON object mapping strings to strings.
    """
    if not settings.assistant_captions_file:
        raise SetupError(
            "no captions file configured: set ASSISTANT_CAPTIONS_FILE to build a collection"
        )
    path = repo_root / settings.assistant_captions_file
    data = read_json_file("captions file", path)
    if not isinstance(data, dict) or not all(isinstance(value, str) for value in data.values()):
        raise SetupError(f"{path}: captions file must be a JSON object of strings to strings")
    return data


def load_corpus(settings: Settings, repo_root: Path, wave: int) -> list[Document]:
    """Load every Document the corpus manifest names, at the given wave.

    The manifest and per-source loaders are exactly what build_collection() itself
    used to run inline; scripts/assistant/captions.py's `missing` command calls this
    directly so it chunks the identical corpus a real ingest run would, without
    needing a chat model, an embedding server, or a database.

    :param settings: Application settings (private corpus locations).
    :param repo_root: Repository root, passed through to build_manifest.
    :param wave: Highest corpus wave to include (see corpus.py::build_manifest).
    :return: Every Document the manifest's sources load to, public layer first.
    :raises FileNotFoundError: If assistant_private_corpus_manifest is set but does
        not resolve to an existing file (corpus.py::build_manifest).
    :raises ValueError: If a local manifest entry resolves outside every root in
        assistant_private_corpus_dirs, or names an unsupported file suffix
        (corpus.py::build_manifest).
    """
    private_dirs = [Path(entry) for entry in settings.assistant_private_corpus_dirs]
    local_manifest = (
        Path(settings.assistant_private_corpus_manifest)
        if settings.assistant_private_corpus_manifest
        else None
    )
    sources = build_manifest(
        repo_root=repo_root,
        private_dirs=private_dirs,
        wave=wave,
        local_manifest=local_manifest,
    )
    return [doc for source in sources for doc in load_source(source)]


async def build_collection(
    spec: CollectionSpec, settings: Settings, repo_root: Path
) -> BuildReport:
    """Build one named collection: load the corpus, chunk it, embed it, store it.

    Rerunning it with an existing spec.name replaces that collection instead of
    appending to it: the build writes every chunk into a staging table and only then
    swaps it live (_publish_collection), so a build that fails before the swap leaves
    the previous collection and its registry row exactly as they were, and the next
    build for that name drops the leftover staging table when it creates a fresh one.

    :param spec: Which chunker and wave this collection represents.
    :param settings: Application settings (vector DB URL, embedding model, private
        corpus locations).
    :param repo_root: Repository root, passed through to build_manifest.
    :return: The number of chunks written to the collection and the chunks screening.py
        flagged as looking like planted instructions. A flagged public-layer chunk, or a
        non-public one whose key is in spec.accepted_flagged, is still written and only
        reported.
    :raises SetupError: If the corpus gives no chunks at spec.wave, raised right after
        chunking, or if it gives far fewer than the live collection holds and
        spec.allow_shrink is off (_refuse_shrunken_build), raised before enrichment. Either
        way no embedding call is made and nothing is written.
    :raises FlaggedChunksError: If screening.py flags a chunk outside the public layer (the
        private layer, or no layer label) whose key is not in spec.accepted_flagged. Raised
        right after screening, before enrichment, the staging table and any database write,
        so the live collection stays as it was.
    :raises FileNotFoundError: If the configured captions file does not exist.
    :raises ValueError: If load_captions() rejects the configured file, or if spec.name
        is too long to stage a rebuild (see staging_table) - both checked before the
        corpus is loaded or embedded, so a misconfigured build fails immediately rather
        than after that work - or if every chunk misses a caption once the corpus has
        been chunked.
    """
    captions = load_captions(settings, repo_root)
    staging = staging_table(spec.name)
    local_manifest = (
        Path(settings.assistant_private_corpus_manifest)
        if settings.assistant_private_corpus_manifest
        else None
    )
    # Read before loading, so the registry names exactly the versions this build read.
    # An absolute manifest path wins the join, the same way corpus.py resolves it.
    app_version = git_version(repo_root)
    corpus_version = git_version((repo_root / local_manifest).parent) if local_manifest else None
    documents = load_corpus(settings, repo_root, spec.wave)
    embeddings = make_embeddings(settings)
    chunks = split(documents, spec.chunker)
    if not chunks:
        local = f"local manifest {local_manifest}" if local_manifest else "no local manifest is set"
        raise SetupError(
            f"the corpus gives no passages at wave {spec.wave} (public source: {repo_root}; "
            f"{local}); nothing was written and the live collection is unchanged"
        )
    flagged = screen_chunks(chunks)
    if flagged:
        logger.warning(
            "chunks that look like planted instructions",
            extra={
                "event": "assistant_ingest_flagged_chunks",
                "count": len(flagged),
                "collection": spec.name,
            },
        )
    blocking = [
        item for item in flagged if item.layer != "public" and item.key not in spec.accepted_flagged
    ]
    if blocking:
        raise FlaggedChunksError(flagged, blocking)
    total = len(chunks)
    missing = sum(1 for chunk in chunks if chunk_key(chunk.page_content) not in captions)
    if missing == total:
        raise SetupError(
            f"{missing} of {total} chunks have no matching caption; the captions "
            "file probably belongs to another corpus revision or chunker"
        )
    if missing:
        logger.warning(
            "some chunks have no matching caption",
            extra={
                "event": "assistant_captions_missing",
                "missing": missing,
                "total": total,
            },
        )
    _refuse_shrunken_build(
        spec, total, collection_chunk_count(settings.assistant_vector_db_url, spec.name)
    )
    chunks = enrich(chunks, captions)

    vector_size = len(embeddings.embed_query("dimension probe"))
    engine = make_engine(settings.assistant_vector_db_url)
    try:
        await create_collection(engine, table=staging, vector_size=vector_size)
        store = open_store(engine, table=staging, embeddings=embeddings)
        await store.aadd_documents(chunks)
    finally:
        await engine.close()
    await _publish_collection(
        settings.assistant_vector_db_url,
        spec,
        embedding_model=settings.assistant_embedding_model,
        corpus_hash=_corpus_hash(chunks),
        chunk_count=len(chunks),
        app_version=app_version,
        corpus_version=corpus_version,
    )
    return BuildReport(chunk_count=len(chunks), flagged=flagged)

"""pgvector-backed storage: collection creation, rebuild swap, store access.

Talks to the assistant's own vector database (docker-compose profile "assistant",
Settings.assistant_vector_db_url), never the application's own Postgres.
"""

import re
from typing import Any, LiteralString

import psycopg
from langchain_core.embeddings import Embeddings
from langchain_postgres import PGEngine, PGVectorStore
from psycopg import sql
from psycopg.errors import UndefinedTable

from api.assistant.errors import SetupError
from api.db.error_text import keeps_its_message
from api.observability.error_hooks import loop_exception_handler

# PostgreSQL's own identifier limit is 63 bytes. langchain-postgres 0.0.19 escapes
# table_name in create_collection's own CREATE TABLE call (PGEngine.ainit_vectorstore_table
# doubles an embedded double quote), but open_store's later PGVectorStore/AsyncPGVectorStore
# interpolates table_name straight into its insert, search and delete SQL with no escaping
# at all - a name containing a double quote breaks out of the quoted identifier there. Both
# functions are restricted to this plain shape instead, so neither has to rely on the
# library escaping it correctly. fullmatch (not match) so a trailing newline cannot slip a
# name past the $ anchor - re.match(r"...$", "docs_default\n") matches "docs_default" and
# would wrongly accept it; fullmatch requires the whole string to fit the pattern.
_COLLECTION_NAME_PATTERN = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def _validate_collection_name(name: str) -> None:
    """Refuse a collection name that is not a plain, safe SQL identifier.

    :param name: The proposed collection/table name.
    :return: None.
    :raises SetupError: If name does not match _COLLECTION_NAME_PATTERN: lowercase
        letters, digits and underscores, not starting with a digit, at most 63
        characters. Never includes the database URL - only the name and the rule.
    """
    if not _COLLECTION_NAME_PATTERN.fullmatch(name):
        raise SetupError(
            f"collection name {name!r} is not a plain identifier: it must match "
            f"{_COLLECTION_NAME_PATTERN.pattern!r} (lowercase letters, digits and "
            "underscores, not starting with a digit, at most 63 characters)"
        )


@keeps_its_message
class CollectionUnavailableError(RuntimeError):
    """The collection's table cannot be opened: it is missing, unreadable or of the wrong shape.

    Raised by :func:`open_store` in place of the library's bare ``ValueError``, which says
    nothing about why, so the chat route can answer "unavailable" and not fail with a 500.
    """


# Railway drops idle connections without a word, so the pool checks a connection before
# handing it out, recycles it after five minutes and keeps TCP keepalives on; the values
# are api/db/engine.py's. pool_size and max_overflow stay at SQLAlchemy's defaults: the
# corpus is its own server, outside the application database's connection budget. The
# statement caps below are for the request path only; ingestion passes none, because its
# bulk load and index build run far past 30 seconds.
_IDLE_IN_TRANSACTION_TIMEOUT_MS = 60000


def _require_url(url: str) -> None:
    """Refuse an unset vector database URL.

    :param url: SQLAlchemy connection URL (Settings.assistant_vector_db_url).
    :return: None.
    :raises SetupError: If url is empty; the setting has no default, so an unset
        ASSISTANT_VECTOR_DB_URL arrives here as the empty string.
    """
    if not url:
        raise SetupError(
            "ASSISTANT_VECTOR_DB_URL is not set; the assistant's vector database has no "
            "default URL (see env/.env.example)"
        )


def make_engine(url: str, *, statement_timeout_ms: int | None = None) -> PGEngine:
    """Build the connection pool to the assistant's own vector database.

    :param url: SQLAlchemy connection URL (Settings.assistant_vector_db_url).
    :param statement_timeout_ms: When set, cap every statement at this many milliseconds
        and end a transaction left idle for a minute. The request path sets it; ingestion
        leaves it unset.
    :return: A PGEngine wrapping an async connection pool.
    :raises SetupError: If url is empty (see _require_url).
    """
    _require_url(url)
    connect_args: dict[str, object] = {
        "connect_timeout": 10,
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 5,
    }
    if statement_timeout_ms is not None:
        connect_args["options"] = (
            f"-c statement_timeout={statement_timeout_ms} "
            f"-c idle_in_transaction_session_timeout={_IDLE_IN_TRANSACTION_TIMEOUT_MS}"
        )
    engine = PGEngine.from_connection_string(
        url=url,
        pool_pre_ping=True,
        pool_recycle=300,
        pool_timeout=10,
        connect_args=connect_args,
    )
    # _loop is the library's shared background loop, with no public accessor; every query runs
    # there, so it logs a failure by type instead of asyncio's default, which prints the repr.
    engine._loop.set_exception_handler(loop_exception_handler)  # type: ignore[union-attr]
    return engine


def libpq_dsn(url: str) -> str:
    """Turn a SQLAlchemy connection URL into one psycopg takes.

    :param url: SQLAlchemy connection URL (Settings.assistant_vector_db_url).
    :return: The URL without the driver name in its scheme.
    """
    return url.replace("postgresql+psycopg://", "postgresql://")


def _read_registry_row(url: str, query: LiteralString, name: str) -> tuple[Any, ...] | None:
    """Read one collection's row of the assistant_collections registry.

    Opens a connection of its own, not one of the langchain PGEngine pool:
    assistant_collections is a plain table the ingest pipeline manages directly, outside
    langchain-postgres.

    :param url: SQLAlchemy connection URL (Settings.assistant_vector_db_url).
    :param query: A select from assistant_collections with the name as its one parameter.
    :param name: The collection's table name (assistant_collections.name).
    :return: The row, or None when the registry table has never been created or holds no
        row for that name.
    :raises SetupError: If url is empty (see _require_url).
    :raises psycopg.Error: If the database cannot be reached or the query fails for another
        reason.
    """
    _require_url(url)
    with psycopg.connect(libpq_dsn(url), connect_timeout=5) as conn:
        try:
            return conn.execute(query, (name,)).fetchone()
        except UndefinedTable:
            return None


def collection_versions(url: str, name: str) -> tuple[str | None, str | None] | None:
    """Read one collection's app and corpus version from the assistant_collections registry.

    :param url: SQLAlchemy connection URL (Settings.assistant_vector_db_url).
    :param name: The collection's table name (assistant_collections.name).
    :return: (app_version, corpus_version) for that collection, or None when there is no
        registry row for it: the registry table has never been created, or this collection
        was never recorded.
    :raises SetupError: If url is empty (see _require_url).
    :raises psycopg.Error: If the database cannot be reached or the query fails for another
        reason.
    """
    row = _read_registry_row(
        url,
        "SELECT app_version, corpus_version FROM assistant_collections WHERE name = %s",
        name,
    )
    return (row[0], row[1]) if row is not None else None


def collection_chunk_count(url: str, name: str) -> int | None:
    """Read how many chunks one collection's last build wrote, from the registry.

    :param url: SQLAlchemy connection URL (Settings.assistant_vector_db_url).
    :param name: The collection's table name (assistant_collections.name).
    :return: The chunk_count of that collection, or None when there is no registry row for
        it (see collection_versions).
    :raises SetupError: If url is empty (see _require_url).
    :raises psycopg.Error: If the database cannot be reached or the query fails for another
        reason.
    """
    row = _read_registry_row(
        url, "SELECT chunk_count FROM assistant_collections WHERE name = %s", name
    )
    return row[0] if row is not None else None


_STAGING_SUFFIX = "_staging"


def staging_table(table: str) -> str:
    """Name the table a rebuild of a collection is written into before it goes live.

    :param table: The collection's table name.
    :return: table followed by "_staging".
    :raises SetupError: If table is not a plain identifier (see _validate_collection_name),
        or is longer than 55 characters, so that its staging name would pass PostgreSQL's
        63-character identifier limit.
    """
    _validate_collection_name(table)
    staging = f"{table}{_STAGING_SUFFIX}"
    if len(staging) > 63:
        raise SetupError(
            f"collection name {table!r} is too long to rebuild: its staging table "
            f"{staging!r} would pass PostgreSQL's 63-character identifier limit, so keep "
            f"collection names to {63 - len(_STAGING_SUFFIX)} characters"
        )
    return staging


async def create_collection(engine: PGEngine, table: str, vector_size: int) -> None:
    """Create the collection's table empty, dropping any table of the same name first.

    :param engine: The assistant database's connection pool.
    :param table: Table name to create.
    :param vector_size: Embedding dimensionality, decided by the embedding model.
    :return: None.
    :raises ValueError: If table is not a plain identifier; see _validate_collection_name.
    """
    _validate_collection_name(table)
    await engine.ainit_vectorstore_table(
        table_name=table,
        vector_size=vector_size,
        overwrite_existing=True,
    )


# How long the swap waits for readers to release the live table. A search holds its lock for
# well under a second; a longer hold is a stuck session, and waiting on it would hang the
# build with no output.
_SWAP_LOCK_TIMEOUT = "10s"


async def swap_in_staging(conn: psycopg.AsyncConnection[Any], table: str) -> None:
    """Replace a collection's live table with its staging table, in the caller's transaction.

    Both statements are DDL, which PostgreSQL runs transactionally: until the caller
    commits, readers keep seeing the old table, and a rollback leaves it in place. The
    staging table's primary-key index keeps its name; PostgreSQL picks a free name for
    the next staging table's own index, so repeated rebuilds never collide on it.

    :param conn: An open connection to the assistant's database; the caller commits.
    :param table: The collection's table name; staging_table(table) must exist.
    :return: None.
    :raises ValueError: If table cannot be staged; see staging_table.
    :raises psycopg.errors.UndefinedTable: If the staging table does not exist.
    :raises psycopg.errors.LockNotAvailable: If another session holds the live table
        longer than _SWAP_LOCK_TIMEOUT; the caller's transaction is then aborted and
        the live table is untouched.
    """
    staging = staging_table(table)
    await conn.execute("SELECT set_config('lock_timeout', %s, true)", (_SWAP_LOCK_TIMEOUT,))
    # A table name cannot be a query parameter, so sql.Identifier quotes it instead, on
    # top of the plain-identifier check above. Rendered to a string before execute(),
    # where a static scanner rule for SQLAlchemy misreads sql.SQL().format() as injection.
    drop_live = sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)).as_string(conn)
    rename_staging = (
        sql.SQL("ALTER TABLE {} RENAME TO {}")
        .format(sql.Identifier(staging), sql.Identifier(table))
        .as_string(conn)
    )
    await conn.execute(drop_live)
    await conn.execute(rename_staging)


def open_store(engine: PGEngine, table: str, embeddings: Embeddings) -> PGVectorStore:
    """Open an existing collection table as a PGVectorStore.

    :param engine: The assistant database's connection pool.
    :param table: The collection's table name, already created via create_collection.
    :param embeddings: The embeddings client used to embed queries and documents.
    :return: A PGVectorStore bound to that table.
    :raises ValueError: If table is not a plain identifier; see _validate_collection_name.
    :raises CollectionUnavailableError: If the table does not exist, the connected role
        cannot read its columns, or a column has the wrong type (the schema drifted); the
        library reports all three as a bare ValueError.
    """
    _validate_collection_name(table)
    try:
        return PGVectorStore.create_sync(
            engine=engine, embedding_service=embeddings, table_name=table
        )
    except ValueError as exc:
        raise CollectionUnavailableError(f"collection {table!r} cannot be opened") from exc

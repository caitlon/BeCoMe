"""What the tests against a real PostgreSQL with pgvector share.

Whether that PostgreSQL has pgvector is told without starting it.
"""

import shutil
import subprocess
from pathlib import Path
from typing import Any

import psycopg
import pytest

# The server the PostgreSQL fixtures start, so that the answer below is about that server.
PG_CTL = shutil.which("pg_ctl")


def pgvector_is_missing(pg_ctl: str | None) -> bool:
    """Return True when the PostgreSQL of ``pg_ctl`` is known to have no pgvector.

    The ``pg_config`` next to ``pg_ctl`` names the folder where that PostgreSQL keeps its
    extensions, and an installed pgvector has its ``vector.control`` there. An installation that
    cannot be read counts as one with pgvector: the tests then run and fail with an error, which
    is seen, while a skip for the wrong reason is not.

    :param pg_ctl: the path of the program that starts the server, or None without PostgreSQL
    :return: True only when the extension folder was found and pgvector is not in it
    """
    if pg_ctl is None:
        return False
    pg_config = Path(pg_ctl).resolve().with_name("pg_config")
    try:
        answer = subprocess.run(  # noqa: S603 - fixed argv, no shell; the program beside pg_ctl
            [pg_config, "--sharedir"], capture_output=True, text=True, check=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return False
    shared = Path(answer.stdout.strip())
    extensions = shared / "extension"
    return (
        shared.is_absolute()
        and extensions.is_dir()
        and not (extensions / "vector.control").is_file()
    )


def connection_url(postgresql: psycopg.Connection[tuple[Any, ...]]) -> str:
    """Return the address of a test's own database, as SQLAlchemy and ``make_engine`` take it.

    :param postgresql: The connection the ``postgresql`` fixture gives.
    :return: A ``postgresql+psycopg://`` URL.
    """
    info = postgresql.info
    return f"postgresql+psycopg://{info.user}:@{info.host}:{info.port}/{info.dbname}"


# Marks a module whose tests need a real PostgreSQL with pgvector. A mark is evaluated before the
# fixtures of a test, so a machine that skips starts no server.
needs_pgvector = [
    pytest.mark.skipif(
        PG_CTL is None, reason="PostgreSQL not installed (pg_ctl not found in PATH)"
    ),
    pytest.mark.skipif(
        pgvector_is_missing(PG_CTL),
        reason="pgvector is not installed next to this PostgreSQL (see api/assistant/README.md)",
    ),
]

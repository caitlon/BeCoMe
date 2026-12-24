"""Builds the SQLite engine that the integration tests read and write through."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Engine, event
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

import api.db.models  # noqa: F401 - registers the tables that create_all makes


@contextmanager
def sqlite_engine(url: str = "sqlite://", **options: Any) -> Iterator[Engine]:
    """Build an engine with the tables of the models, and dispose of it at the end.

    SQLite ignores foreign keys unless each connection asks for them. Without the pragma the
    ``ondelete`` rules declared on the models do nothing here: a broken CASCADE or a missing
    RESTRICT stays green on this tier and fails only on PostgreSQL. The listener is registered
    before the tables are created, so the first connection enforces the keys too.

    :param url: Database URL; in memory by default, on the one connection of a ``StaticPool``.
    :param options: Further arguments of ``create_engine``, such as another ``poolclass``.
    :return: Context manager that yields the engine.
    """
    engine = create_engine(
        url, connect_args={"check_same_thread": False}, **{"poolclass": StaticPool, **options}
    )

    @event.listens_for(engine, "connect")
    def _enforce_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    try:
        SQLModel.metadata.create_all(engine)
        yield engine
    finally:
        engine.dispose()


@contextmanager
def foreign_keys_off(session: Session) -> Iterator[None]:
    """Let a test store a row that points at nothing, and enforce the keys again afterwards.

    SQLite ignores the pragma inside a transaction, so the rows are committed first.

    :param session: Session on an engine of :func:`sqlite_engine`, with no transaction open.
    :return: Context manager.
    """
    session.connection().exec_driver_sql("PRAGMA foreign_keys=OFF")
    yield
    session.commit()
    session.connection().exec_driver_sql("PRAGMA foreign_keys=ON")

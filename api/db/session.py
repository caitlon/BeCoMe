"""Database session management for FastAPI dependency injection.

This module provides session factory for dependency injection,
following the Dependency Inversion Principle (DIP).
"""

from collections.abc import Generator
from typing import Annotated

from fastapi import Depends
from sqlmodel import Session

from api.db.engine import get_engine


def get_session() -> Generator[Session]:
    """Yield a database session for request handling.

    Uses lazy-loaded engine from engine module.

    :yields: SQLModel Session instance
    """
    with Session(get_engine()) as session:
        yield session


# The session of a request. Scope "function" closes it when the route function has returned
# and the answer is built, before the answer is sent: the default scope would keep its pool
# connection for as long as the client takes to read. Every dependency must use this alias,
# because the scope is part of the dependency cache key and one request shares one session.
DbSession = Annotated[Session, Depends(get_session, scope="function")]

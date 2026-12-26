"""The connection guard records a worker-thread call that keeps its connection, and only that one."""

import functools
from collections.abc import Iterator
from contextlib import nullcontext

import anyio
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session
from starlette.concurrency import run_in_threadpool

from tests.guards import connection_guard
from tests.shared.database import sqlite_engine

connection_guard.install()


@pytest.fixture
def session() -> Iterator[Session]:
    """A session on an in-memory database, with nothing recorded before the test."""
    with sqlite_engine() as engine, Session(engine) as session:
        connection_guard.take_violations()
        yield session


def _work(session: Session, *, gives_back: bool, fails: bool) -> None:
    try:
        session.connection()
        if fails:
            raise RuntimeError("no answer")
    finally:
        if gives_back:
            session.close()


@pytest.mark.parametrize("fails", [False, True], ids=["returns", "raises"])
@pytest.mark.parametrize("gives_back", [False, True], ids=["keeps", "gives back"])
def test_a_call_that_keeps_its_connection_is_recorded(
    session: Session, gives_back: bool, fails: bool
):
    """The record names the function and holds no argument of the call."""
    # GIVEN
    work = functools.partial(_work, session, gives_back=gives_back, fails=fails)

    # WHEN
    with pytest.raises(RuntimeError, match="no answer") if fails else nullcontext():
        anyio.run(run_in_threadpool, work)

    # THEN
    assert connection_guard.take_violations() == ([] if gives_back else [f"{__name__}._work"])


def test_a_sync_endpoint_is_recorded_by_its_own_name(session: Session):
    """FastAPI runs an endpoint through a runner of its own, which the record looks past."""
    # GIVEN
    app = FastAPI()

    @app.get("/kept")
    def kept_by_a_route() -> None:
        _work(session, gives_back=False, fails=False)

    # WHEN
    response = TestClient(app).get("/kept")

    # THEN
    assert response.status_code == 200
    assert connection_guard.take_violations() == [
        f"{__name__}.test_a_sync_endpoint_is_recorded_by_its_own_name.<locals>.kept_by_a_route"
    ]

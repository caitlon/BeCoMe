"""The guard that fails a test whose request asked a store on the event loop."""

import ast
import asyncio
from collections.abc import Callable, Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

import api as api_package
from api.middleware.rate_limit import limiter
from api.services.user_cache import InMemoryUserCache
from api.store_threads import run_in_store_thread
from tests.guards import store_guard

store_guard.install()


@pytest.fixture(autouse=True)
def _nothing_left_over() -> Iterator[None]:
    store_guard.take_violations()
    yield
    store_guard.take_violations()


def _ask() -> None:
    InMemoryUserCache().get(uuid4())


async def _on_the_loop(_request: Request) -> None:
    _ask()


def _in_a_worker_thread(_request: Request) -> None:
    _ask()


async def _in_a_store_thread(_request: Request) -> None:
    await run_in_store_thread(_ask)


async def _counted_on_the_loop(request: Request) -> None:
    limiter._check_request_limit(request, _counted_on_the_loop, False)


@pytest.mark.parametrize(
    ("endpoint", "named"),
    [
        (_on_the_loop, ["InMemoryUserCache.get"]),
        (_in_a_worker_thread, []),
        (_in_a_store_thread, []),
        (_counted_on_the_loop, ["FallbackLimiter._check_request_limit"]),
    ],
    ids=["on the loop", "worker thread", "store thread", "limiter count"],
)
def test_a_store_asked_on_the_loop_by_a_request_is_named(
    endpoint: Callable[..., object], named: list[str]
):
    """
    GIVEN a route that asks a store
    WHEN a request calls it
    THEN the call is named when it was made on the event loop, and only then
    """
    app = FastAPI()
    app.get("/ask")(endpoint)

    status = TestClient(app).get("/ask").status_code

    assert status == 200
    assert store_guard.take_violations() == named


def test_async_code_of_a_test_serves_no_request():
    """A store asked from a coroutine of the test is not counted."""

    async def ask() -> None:
        _ask()

    asyncio.run(ask())

    assert store_guard.take_violations() == []


def test_every_store_class_is_watched():
    """The two variants of a store are named ``InMemory...`` and ``Redis...`` in this code."""
    # GIVEN
    api = Path(api_package.__file__).parent

    # WHEN
    stores = {
        node.name
        for module in api.rglob("*.py")
        for node in ast.parse(module.read_text(encoding="utf-8")).body
        if isinstance(node, ast.ClassDef) and node.name.startswith(("InMemory", "Redis"))
    }

    # THEN
    assert stores == {cls.__name__ for cls in store_guard.WATCHED_CLASSES}


@pytest.mark.parametrize("cls", store_guard.WATCHED_CLASSES, ids=lambda cls: cls.__name__)
def test_every_public_method_of_a_store_is_watched(cls: type):
    """A method that a store gains is watched without being listed."""
    names = store_guard.public_methods(cls)

    assert names
    assert all(hasattr(getattr(cls, name), store_guard.WATCHED_MARK) for name in names)

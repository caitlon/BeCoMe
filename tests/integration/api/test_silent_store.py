"""A store that does not answer delays only the requests that ask it.

The Redis clients a request reaches are synchronous. The stand-ins here block the thread that
calls them, as a silent Redis does, and the tests ask what is answered meanwhile. The limit of an
async route is counted off the event loop too, once, and in its old place among the refusals.
"""

import asyncio
import inspect
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import dns.asyncresolver
import pytest
from anyio import to_thread
from fastapi import Request
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy.pool import QueuePool

from api.auth.email_throttle import (
    EmailSendThrottle,
    get_reset_email_throttle,
    get_verification_email_throttle,
)
from api.auth.revocation_store import InMemoryRevocationStore, get_revocation_store
from api.dependencies import get_email_address_policy, get_email_service
from api.middleware.rate_limit import limiter
from api.services.email_policy import DomainVerdictCache, EmailAddressPolicy
from tests.integration.api.auth.conftest import FakeEmailSender
from tests.integration.api.conftest import (
    auth_header,
    build_test_app,
    create_project,
    register,
    register_and_login,
    register_verified,
)
from tests.shared.database import sqlite_engine
from tests.shared.helpers import DEFAULT_TEST_PASSWORD
from tests.unit.api.route_table import api_routes

# How long a stand-in waits before it gives up, so a failing test ends too.
_TIMEOUT = 5.0
_AT_ONCE = 3
_ADDRESS = "silent@example.com"
_OPINION = {"position": "Expert", "lower_bound": 40.0, "peak": 60.0, "upper_bound": 80.0}


@pytest.fixture
def client(tmp_path) -> Iterator[TestClient]:
    """A client of the app on a database that requests can use at the same time."""
    database = sqlite_engine(f"sqlite:///{tmp_path / 'silent.db'}", poolclass=QueuePool)
    with database as engine, TestClient(build_test_app(engine)) as test_client:
        yield test_client


class _Silence:
    """A store that gives no answer until the test lets go.

    :ivar released: Per call that has stopped waiting: whether the test let it go, rather than
        its own wait running out.
    """

    def __init__(self) -> None:
        self.entered = threading.Semaphore(0)
        self.release = threading.Event()
        self.released: list[bool] = []

    def then(self, answer: object = None) -> Callable[..., object]:
        """Build a call that waits for the store and then gives ``answer``."""

        def call(*_args: object) -> object:
            self.entered.release()
            self.released.append(self.release.wait(_TIMEOUT))
            return answer

        return call


def _others_are_answered_while(
    client: TestClient, silence: _Silence, waiting: list[Callable[[], Response]]
) -> list[int]:
    """Send requests that wait for a store, then two that need none, on one worker thread.

    :return: The answers of the requests that waited.
    """

    def leave_one_worker_thread() -> None:
        to_thread.current_default_thread_limiter().total_tokens = 1

    client.portal.call(leave_one_worker_thread)
    with ThreadPoolExecutor(len(waiting)) as threads:
        try:
            futures = [threads.submit(send) for send in waiting]
            for _ in waiting:
                assert silence.entered.acquire(timeout=_TIMEOUT), "the store was not reached"
            health = client.get("/api/v1/health")
            photo = client.get(f"/api/v1/users/{uuid4()}/photo")
            still_waiting = not any(future.done() for future in futures)
        finally:
            silence.release.set()
        answers = [future.result().status_code for future in futures]
    assert still_waiting
    assert (health.status_code, photo.status_code) == (200, 404)
    assert silence.released == [True] * len(waiting)
    return answers


@pytest.mark.parametrize("path", ["auth/me", "users/me/export"], ids=["cached user", "fresh user"])
def test_others_are_answered_while_a_token_check_waits(client, path):
    """
    GIVEN a revocation store that does not answer, and more requests than worker threads
    WHEN /health and a request without a token are sent
    THEN both are answered while the token checks wait
    """
    token = register_and_login(client, _ADDRESS)
    silence = _Silence()
    store = MagicMock(wraps=InMemoryRevocationStore())
    store.is_jti_revoked.side_effect = silence.then(False)
    client.app.dependency_overrides[get_revocation_store] = lambda: store

    def send() -> Response:
        return client.get(f"/api/v1/{path}", headers=auth_header(token))

    assert _others_are_answered_while(client, silence, [send] * _AT_ONCE) == [200] * _AT_ONCE


# The fields each route takes beside the address; it refuses any other.
_FIELDS = {
    "register": {"password": DEFAULT_TEST_PASSWORD, "first_name": "Test", "last_name": "User"},
    "resend-verification": {"password": DEFAULT_TEST_PASSWORD},
    "forgot-password": {},
}


def _post(client: TestClient, path: str, email: str) -> Response:
    return client.post(f"/api/v1/auth/{path}", json={"email": email} | _FIELDS[path])


def _mail_requests(client, prepare, path) -> list[Callable[[], Response]]:
    """Prepare that many addresses and return the request of each."""
    client.app.dependency_overrides[get_email_service] = lambda: FakeEmailSender()
    addresses = [f"{number}@example.com" for number in range(_AT_ONCE)]
    for address in addresses:
        if prepare is not None:
            prepare(client, address)
    return [lambda email=email: _post(client, path, email) for email in addresses]


def _silent_limit(monkeypatch, silence: _Silence, path: str) -> None:
    """Switch the limiter on with a store that does not answer the count of one path."""
    wait = silence.then()

    def count(request: Request, *_args: object, **_kwargs: object) -> None:
        request.state.view_rate_limit = None
        if request.url.path == path:
            wait()

    monkeypatch.setattr(limiter, "enabled", True)
    monkeypatch.setattr(limiter, "_check_request_limit", count)


# Per case: what an address holds before, the route, and which of its limits gets no answer.
_WAITING = {
    "sign-up, mail": (None, "register", "mail"),
    "sign-up of a pending address, mail": (register, "register", "mail"),
    "sign-up of a taken address, mail": (register_verified, "register", "mail"),
    "resend, mail": (register, "resend-verification", "mail"),
    "forgot password, mail": (register_verified, "forgot-password", "mail"),
    "sign-up, route": (None, "register", "route"),
    "resend, route": (register, "resend-verification", "route"),
    "forgot password, route": (register_verified, "forgot-password", "route"),
}


@pytest.mark.parametrize(("prepare", "path", "limit"), _WAITING.values(), ids=_WAITING.keys())
def test_others_are_answered_while_a_limit_waits(client, monkeypatch, prepare, path, limit):
    """The mail limit and a route's own limit are asked off the event loop, on every branch."""
    waiting = _mail_requests(client, prepare, path)
    silence = _Silence()
    if limit == "route":
        _silent_limit(monkeypatch, silence, f"/api/v1/auth/{path}")
    else:
        mails = MagicMock(spec=EmailSendThrottle)
        mails.allow.side_effect = mails.record.side_effect = silence.then(True)
        for dependency in (get_verification_email_throttle, get_reset_email_throttle):
            client.app.dependency_overrides[dependency] = lambda: mails

    assert _others_are_answered_while(client, silence, waiting) == [202] * _AT_ONCE


@pytest.mark.parametrize("silent", ["get", "set"])
def test_others_are_answered_while_the_domain_cache_waits(client, silent):
    """Registration reads and writes the verdict of the address's domain off the event loop."""
    silence = _Silence()
    cache = MagicMock(spec=DomainVerdictCache)
    cache.get.return_value = None
    getattr(cache, silent).side_effect = silence.then(True if silent == "get" else None)
    resolver = MagicMock(spec=dns.asyncresolver.Resolver)
    resolver.resolve = AsyncMock(return_value=[])
    policy = EmailAddressPolicy(resolver=resolver, cache=cache)
    client.app.dependency_overrides[get_email_address_policy] = lambda: policy
    waiting = _mail_requests(client, None, "register")

    assert _others_are_answered_while(client, silence, waiting) == [202] * _AT_ONCE


def _upload(client: TestClient, token: str | None) -> Response:
    """Upload to an app without storage, which answers 503 to a signed-in caller."""
    headers = auth_header(token) if token else {}
    files = {"file": ("photo.jpg", b"x", "image/jpeg")}
    return client.post("/api/v1/users/me/photo", headers=headers, files=files)


def test_others_are_answered_while_the_limit_of_an_upload_waits(client, monkeypatch):
    """The count of the upload's limit waits off the event loop."""
    token = register_and_login(client, _ADDRESS)
    silence = _Silence()
    _silent_limit(monkeypatch, silence, "/api/v1/users/me/photo")
    waiting = [lambda: _upload(client, token)] * _AT_ONCE

    assert _others_are_answered_while(client, silence, waiting) == [503] * _AT_ONCE


# Every async route with a limit of its own, by endpoint name: the request, how many the limit
# lets through in a minute, and what they answer.
_ASYNC_LIMITED = {
    "register": (lambda client, _: _post(client, "register", _ADDRESS), 5, 202),
    "resend_verification": (
        lambda client, _: _post(client, "resend-verification", _ADDRESS),
        3,
        202,
    ),
    "forgot_password": (lambda client, _: _post(client, "forgot-password", _ADDRESS), 3, 202),
    "upload_photo": (_upload, 10, 503),
}


def test_every_async_route_with_a_limit_has_a_case():
    """A new async route with a limit of its own must join the table above."""
    limited = limiter._route_limits.keys() | limiter._dynamic_route_limits.keys()

    routes = {
        route.endpoint.__name__
        for route in api_routes()
        if inspect.iscoroutinefunction(route.endpoint)
        and f"{route.endpoint.__module__}.{route.endpoint.__name__}" in limited
    }

    assert routes == set(_ASYNC_LIMITED)


@pytest.fixture
def limiter_on(monkeypatch) -> Callable[[], None]:
    """Return a switch for the shared limiter, with empty counters, for after the setup.

    The in-memory store's clock stands still from then on, so a burst stays in one window
    however slowly the machine sends it.
    """

    def switch_on() -> None:
        now = time.time()
        monkeypatch.setattr("limits.storage.memory.time", SimpleNamespace(time=lambda: now))
        limiter.reset()
        monkeypatch.setattr(limiter, "enabled", True)

    return switch_on


@pytest.mark.parametrize(
    ("send", "allowed", "answer"), _ASYNC_LIMITED.values(), ids=_ASYNC_LIMITED.keys()
)
def test_the_limit_of_an_async_route_is_counted_once_off_the_loop(
    client, monkeypatch, limiter_on, send, allowed, answer
):
    """
    GIVEN an async route with a limit of its own and the limiter on
    WHEN it is called once more than the limit allows
    THEN each request is counted once, outside the event loop, and the last one is refused
    """
    token = register_and_login(client, "caller@example.com")
    limiter_on()
    on_loop: list[bool] = []
    count = limiter._check_request_limit

    def recording(*args: object, **kwargs: object) -> None:
        on_loop.append(asyncio._get_running_loop() is not None)
        count(*args, **kwargs)

    monkeypatch.setattr(limiter, "_check_request_limit", recording)

    responses = [send(client, token) for _ in range(allowed + 1)]

    assert [response.status_code for response in responses] == [answer] * allowed + [429]
    assert int(responses[-1].headers["Retry-After"]) >= 1
    assert on_loop == [False] * (allowed + 1)


def test_a_missing_token_is_refused_before_the_limit_of_an_upload(client, limiter_on):
    """An address that has used up the upload limit still gets the 401 of the sign-in."""
    token = register_and_login(client, _ADDRESS)
    limiter_on()

    spent = [_upload(client, token).status_code for _ in range(11)]

    assert spent == [503] * 10 + [429]
    assert _upload(client, None).status_code == 401


def test_a_stranger_is_refused_before_the_limit_of_a_project_route(client, limiter_on):
    """
    GIVEN an address that has used up the opinion limit of a project
    WHEN a stranger and a caller without a token send an opinion from it
    THEN they get the 404 and the 401 of the access check, not the 429
    """
    owner = register_and_login(client, _ADDRESS)
    stranger = register_and_login(client, "stranger@example.com")
    url = f"/api/v1/projects/{create_project(client, owner)['id']}/opinions"
    limiter_on()

    def send(token: str | None) -> int:
        headers = auth_header(token) if token else {}
        return client.post(url, json=_OPINION, headers=headers).status_code

    spent = [send(owner) for _ in range(31)]

    assert spent[-1] == 429
    assert set(spent[:-1]) <= {200, 201}
    assert (send(stranger), send(None)) == (404, 401)

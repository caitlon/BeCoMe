"""No route holds a database connection while it waits on mail, the bucket or a slow reader.

The deployed pool is small, so a connection held through such a wait takes it from every
other request. The app here runs on a pool of one connection, and each test records how many
connections are checked out at the moment of the wait. A request that takes a connection on the
event loop fails.
"""

import asyncio
import itertools
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from functools import partial
from io import BytesIO
from queue import Queue
from typing import NamedTuple
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from anyio import to_thread
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from httpx import Response
from PIL import Image
from sqlalchemy import Connection, Engine, event
from sqlalchemy.pool import QueuePool
from sqlmodel import Session, func, select
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api import current_user
from api.auth.email_throttle import EmailSendThrottle, get_verification_email_throttle
from api.auth.jwt import create_access_token
from api.auth.login_throttle import (
    LoginThrottle,
    get_activation_throttle,
    get_current_password_throttle,
    get_login_throttle,
)
from api.auth.revocation_store import get_revocation_store
from api.db.models import EmailVerificationToken, ExpertOpinion, PasswordResetToken, User
from api.db.session import get_session
from api.dependencies import get_email_service, get_storage_service
from api.middleware.rate_limit import limiter
from api.services.email.base import EmailLanguage, EmailSender
from api.services.email.exceptions import EmailSendError
from api.services.export import result_export_service
from api.services.export.data import ReportLang
from api.services.export.labels import ResultLabels, get_labels
from api.services.password_reset_service import PasswordResetService
from api.services.storage.base import ListedObject, StorageService
from api.services.user_cache import get_user_cache
from api.services.user_service import UserService
from tests.integration.api.auth.conftest import FakeEmailSender
from tests.integration.api.conftest import (
    auth_header,
    build_test_app,
    create_project,
    delete_account,
    register,
    register_and_login,
    register_verified,
    submit_opinion,
)
from tests.integration.api.tenant_helpers import send_route
from tests.shared.database import sqlite_engine
from tests.shared.helpers import DEFAULT_TEST_PASSWORD
from tests.unit.api.route_table import (
    api_routes,
    iter_dependants,
    project_access_levels,
    route_key,
)

_ADDRESS = "mail@example.com"
_CROWD = 3000


@pytest.fixture
def database_url(tmp_path) -> str:
    """A database file, which more than one engine can open."""
    return f"sqlite:///{tmp_path / 'pool.db'}"


def _refuse_on_the_event_loop(*_args: object) -> None:
    """Fail a request that takes a connection in the thread of the event loop.

    Taking one can wait for the pool, and on the loop that wait stops every other request,
    also the one that would give its connection back.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise AssertionError("a database connection was taken on the event loop")


@pytest.fixture
def engine(database_url) -> Iterator[Engine]:
    """An engine whose pool has one connection, which only a worker thread may take."""
    with sqlite_engine(
        database_url, poolclass=QueuePool, pool_size=1, max_overflow=0, pool_timeout=5
    ) as one_connection:
        event.listen(one_connection, "checkout", _refuse_on_the_event_loop)
        yield one_connection


@pytest.fixture
def app(engine) -> FastAPI:
    """The test app on the pool of one connection."""
    return build_test_app(engine)


@pytest.fixture
def pool_client(app) -> Iterator[TestClient]:
    """A client of the app on the pool of one connection."""
    with TestClient(app) as client:
        yield client


class _MailFlow(NamedTuple):
    """One request that sends a mail.

    :ivar account: What the address holds before the request: ``None``, ``register`` for a
        pending account or ``register_verified``.
    :ivar path: Route under ``/api/v1/auth``.
    :ivar body: Request body.
    :ivar detail: The acknowledgement, whatever happens to the mail.
    :ivar mail: Which of the three mails goes out.
    :ivar tokens: Activation and reset tokens committed by the time it goes out.
    """

    account: str | None
    path: str
    body: dict[str, str]
    detail: str
    mail: str
    tokens: tuple[int, int]


_REGISTRATION = {
    "email": _ADDRESS,
    "password": DEFAULT_TEST_PASSWORD,
    "first_name": "Test",
    "last_name": "User",
}
_REGISTERED = "Check your inbox to finish signing up."

_MAIL_FLOWS = {
    "free address": _MailFlow(None, "register", _REGISTRATION, _REGISTERED, "activation", (1, 0)),
    "taken address": _MailFlow(
        "register_verified", "register", _REGISTRATION, _REGISTERED, "notice", (1, 0)
    ),
    "resend": _MailFlow(
        "register",
        "resend-verification",
        {"email": _ADDRESS, "password": DEFAULT_TEST_PASSWORD},
        "If that address still needs confirming, a new link is on its way.",
        "activation",
        (2, 0),
    ),
    "forgot password": _MailFlow(
        "register_verified",
        "forgot-password",
        {"email": _ADDRESS},
        "If that email is registered, a reset link has been sent.",
        "reset",
        (1, 1),
    ),
}


def _stored_rows(observer: Engine) -> tuple[int, int, int]:
    """Count the committed accounts, activation tokens and reset tokens.

    :param observer: An engine of its own, so it sees only what another connection committed.
    """
    with Session(observer) as session:
        accounts, activations, resets = (
            session.exec(select(func.count()).select_from(model)).one()
            for model in (User, EmailVerificationToken, PasswordResetToken)
        )
    return accounts, activations, resets


class _RecordingSender(EmailSender):
    """A mail provider that records what the app holds while a send is awaited.

    :ivar sends: Per send: the mail, the connections checked out, and the committed accounts,
        activation tokens and reset tokens.
    """

    def __init__(self, engine: Engine, observer: Engine, *, fails: bool) -> None:
        self.sends: list[tuple[str, int, tuple[int, int, int]]] = []
        self._engine = engine
        self._observer = observer
        self._fails = fails

    def _send(self, mail: str) -> None:
        self.sends.append((mail, self._engine.pool.checkedout(), _stored_rows(self._observer)))
        if self._fails:
            raise EmailSendError("the provider is down")

    async def send_password_reset(
        self, *, to_email: str, reset_url: str, language: EmailLanguage
    ) -> None:
        self._send("reset")

    async def send_email_verification(
        self, *, to_email: str, verify_url: str, language: EmailLanguage
    ) -> None:
        self._send("activation")

    async def send_registration_attempt_notice(
        self, *, to_email: str, login_url: str, reset_url: str, language: EmailLanguage
    ) -> None:
        self._send("notice")


@pytest.mark.parametrize("fails", [False, True], ids=["sent", "provider down"])
@pytest.mark.parametrize("flow", _MAIL_FLOWS.values(), ids=_MAIL_FLOWS.keys())
def test_no_connection_is_held_while_a_mail_is_sent(pool_client, engine, database_url, flow, fails):
    """The rows are committed and the connection is back before the provider is awaited."""
    # GIVEN
    if flow.account == "register":
        register(pool_client, _ADDRESS)
    elif flow.account == "register_verified":
        register_verified(pool_client, _ADDRESS)
    # The setup's own mail started the address's cooldown, which would hold back this one.
    get_verification_email_throttle.cache_clear()

    with sqlite_engine(database_url) as observer:
        sender = _RecordingSender(engine, observer, fails=fails)
        pool_client.app.dependency_overrides[get_email_service] = lambda: sender

        # WHEN
        response = pool_client.post(f"/api/v1/auth/{flow.path}", json=flow.body)

        # THEN
        assert response.status_code == 202
        assert response.json() == {"detail": flow.detail}
        assert sender.sends == [(flow.mail, 0, (1, *flow.tokens))]
        assert _stored_rows(observer) == (1, *flow.tokens)


def _recording_storage(engine: Engine, calls: list[tuple[str, int]]) -> MagicMock:
    """A bucket that records the connections checked out at every call to it."""
    numbers = itertools.count(1)

    def upload(_content: bytes, _content_type: str, _user_id: str) -> str:
        calls.append(("upload", engine.pool.checkedout()))
        return f"profiles/test/{next(numbers):04d}.jpg"

    def delete(_key: str) -> None:
        calls.append(("delete", engine.pool.checkedout()))

    def list_objects(prefix: str) -> Iterator[ListedObject]:
        calls.append(("list", engine.pool.checkedout()))
        yield ListedObject(f"{prefix}0000.jpg", datetime.now(UTC))

    def delete_many(_keys: Sequence[str]) -> None:
        calls.append(("delete_many", engine.pool.checkedout()))

    storage = MagicMock(spec=StorageService)
    storage.upload.side_effect = upload
    storage.delete.side_effect = delete
    storage.list_objects.side_effect = list_objects
    storage.delete_many.side_effect = delete_many
    # The account deletion goes through the real method, to the list and delete calls above.
    storage.delete_account.side_effect = partial(StorageService.delete_account, storage)
    return storage


def _upload_photo(client: TestClient, token: str) -> None:
    """Upload a small real photo and require that it is accepted."""
    buffer = BytesIO()
    Image.new("RGB", (8, 8), 120).save(buffer, format="JPEG")
    response = client.post(
        "/api/v1/users/me/photo",
        headers=auth_header(token),
        files={"file": ("photo.jpg", buffer.getvalue(), "image/jpeg")},
    )
    assert response.status_code == 200


@pytest.fixture
def account_with_photo(pool_client, engine) -> tuple[str, list[tuple[str, int]]]:
    """A signed-in account with a photo, and the calls the bucket gets from here on."""
    calls: list[tuple[str, int]] = []
    storage = _recording_storage(engine, calls)
    pool_client.app.dependency_overrides[get_storage_service] = lambda: storage
    token = register_and_login(pool_client, _ADDRESS)
    _upload_photo(pool_client, token)
    calls.clear()
    return token, calls


class TestBucketCalls:
    """The photo routes and the account deletion ask the bucket with no connection out."""

    def test_replacing_a_photo(self, pool_client, account_with_photo):
        """Neither the upload of the new object nor the removal of the old one holds one."""
        # GIVEN
        token, calls = account_with_photo

        # WHEN
        _upload_photo(pool_client, token)

        # THEN
        assert calls == [("upload", 0), ("delete", 0)]

    def test_an_upload_whose_key_cannot_be_recorded(
        self, pool_client, engine, account_with_photo, monkeypatch
    ):
        """The new object is deleted after the failed transaction is over."""
        # GIVEN a row lock that fails after the transaction began
        token, calls = account_with_photo

        def failing_lock(service: UserService, *_args: object, **_kwargs: object) -> None:
            service.session.connection()
            assert engine.pool.checkedout() == 1
            raise RuntimeError("no lock")

        monkeypatch.setattr(UserService, "_lock_user", failing_lock)

        # WHEN
        with pytest.raises(RuntimeError, match="no lock"):
            _upload_photo(pool_client, token)

        # THEN
        assert calls == [("upload", 0), ("delete", 0)]

    def test_removing_a_photo(self, pool_client, account_with_photo):
        """The row is committed before the object is deleted."""
        # GIVEN
        token, calls = account_with_photo

        # WHEN
        response = pool_client.delete("/api/v1/users/me/photo", headers=auth_header(token))

        # THEN
        assert response.status_code == 204
        assert calls == [("delete", 0)]

    def test_deleting_an_account_without_a_project(self, pool_client, account_with_photo):
        """No project step commits here, so the route itself releases the connection."""
        token, calls = account_with_photo

        response = delete_account(pool_client, token)

        assert response.status_code == 204
        assert calls == [("list", 0), ("delete_many", 0), ("delete", 0)]

    def test_deleting_an_account_with_an_owned_project(self, pool_client, account_with_photo):
        """The project steps are committed, then the files go with no connection out."""
        # GIVEN
        token, calls = account_with_photo
        project = create_project(pool_client, token)

        # WHEN
        response = delete_account(
            pool_client, token, [{"project_id": project["id"], "action": "delete"}]
        )

        # THEN
        assert response.status_code == 204
        assert calls == [("list", 0), ("delete_many", 0), ("delete", 0)]


class _Setup(NamedTuple):
    """What the requests below need.

    :ivar token: An access token of ``_ADDRESS``.
    :ivar project: ID of that account's project.
    :ivar reset: Token of its reset link.
    :ivar activation: Token of the activation link of ``_PENDING_ADDRESS``.
    """

    token: str
    project: str
    reset: str
    activation: str


class _RedisFlow(NamedTuple):
    """One request that asks Redis after it has read the database.

    :ivar send: Sends the request.
    :ivar status: The answer.
    :ivar asked: How many times Redis is asked.
    """

    send: Callable[[TestClient, _Setup], Response]
    status: int
    asked: int


_NEW_PASSWORD = f"{DEFAULT_TEST_PASSWORD}2"
_PENDING_ADDRESS = "pending@example.com"


def _change_password(client: TestClient, setup: _Setup) -> Response:
    return client.put(
        "/api/v1/users/me/password",
        headers=auth_header(setup.token),
        json={"current_password": DEFAULT_TEST_PASSWORD, "new_password": _NEW_PASSWORD},
    )


def _delete_account(client: TestClient, setup: _Setup) -> Response:
    dispositions = [{"project_id": setup.project, "action": "delete"}]
    return delete_account(client, setup.token, dispositions)


def _reset_password(client: TestClient, setup: _Setup) -> Response:
    body = {"token": setup.reset, "new_password": _NEW_PASSWORD}
    return client.post("/api/v1/auth/reset-password", json=body)


def _read_profile(client: TestClient, setup: _Setup) -> Response:
    return client.get("/api/v1/auth/me", headers=auth_header(setup.token))


def _sign_in(email: str, password: str) -> Callable[[TestClient, _Setup | None], Response]:
    def send(client: TestClient, _setup: _Setup | None) -> Response:
        return client.post("/api/v1/auth/login", data={"username": email, "password": password})

    return send


def _activate(password: str) -> Callable[[TestClient, _Setup], Response]:
    def send(client: TestClient, setup: _Setup) -> Response:
        body = {"token": setup.activation, "password": password}
        return client.post("/api/v1/auth/verify-email", json=body)

    return send


def _register(email: str) -> Callable[[TestClient, _Setup], Response]:
    return lambda client, _setup: register(client, email)


def _resend(client: TestClient, _setup: _Setup) -> Response:
    body = {"email": _PENDING_ADDRESS, "password": DEFAULT_TEST_PASSWORD}
    return client.post("/api/v1/auth/resend-verification", json=body)


_REDIS_FLOWS = {
    "password change": _RedisFlow(_change_password, 204, 5),
    "account deletion": _RedisFlow(_delete_account, 204, 4),
    "password reset": _RedisFlow(_reset_password, 204, 5),
    "sign-in": _RedisFlow(_sign_in(_ADDRESS, DEFAULT_TEST_PASSWORD), 200, 3),
    "sign-in, wrong password": _RedisFlow(_sign_in(_ADDRESS, _NEW_PASSWORD), 401, 2),
    "sign-in, unknown address": _RedisFlow(
        _sign_in("nobody@example.com", DEFAULT_TEST_PASSWORD), 401, 2
    ),
    "sign-in, pending account": _RedisFlow(
        _sign_in(_PENDING_ADDRESS, DEFAULT_TEST_PASSWORD), 403, 2
    ),
    "activation": _RedisFlow(_activate(DEFAULT_TEST_PASSWORD), 200, 4),
    "activation, wrong password": _RedisFlow(_activate(_NEW_PASSWORD), 403, 3),
    "registration, free address": _RedisFlow(_register("free@example.com"), 202, 1),
    "registration, pending address": _RedisFlow(_register(_PENDING_ADDRESS), 202, 1),
    "registration, taken address": _RedisFlow(_register(_ADDRESS), 202, 1),
    "resend": _RedisFlow(_resend, 202, 1),
    "profile not in the cache": _RedisFlow(_read_profile, 200, 1),
}


@pytest.mark.parametrize("flow", _REDIS_FLOWS.values(), ids=_REDIS_FLOWS.keys())
def test_no_connection_is_held_while_redis_is_asked(
    pool_client, engine, database_url, monkeypatch, flow
):
    """The attempts counters, the session store and the user cache can wait for Redis."""
    # GIVEN an account, a pending one, a link of each and everything that lives in Redis
    # recording what is held when it is asked
    sender = FakeEmailSender()
    pool_client.app.dependency_overrides[get_email_service] = lambda: sender
    register(pool_client, _PENDING_ADDRESS)
    activation = sender.verification_calls[-1]["verify_url"].split("token=")[1]
    token = register_and_login(pool_client, _ADDRESS)
    project = create_project(pool_client, token)
    with sqlite_engine(database_url) as observer, Session(observer) as session:
        reset = PasswordResetService(session).create_reset_token(_ADDRESS).split("token=")[1]
    get_user_cache().clear()
    held: list[int] = []

    def record(*_args: object) -> bool:
        held.append(engine.pool.checkedout())
        return True

    for method in ("set", "invalidate"):
        monkeypatch.setattr(get_user_cache(), method, record)
    for method in ("set_user_valid_after", "start_session"):
        monkeypatch.setattr(get_revocation_store(), method, record)
    attempts = MagicMock(spec=LoginThrottle)
    mails = MagicMock(spec=EmailSendThrottle)
    for call in (
        attempts.reserve,
        attempts.confirm_failure,
        attempts.record_failure,
        attempts.release,
        attempts.reset,
        mails.allow,
        mails.record,
    ):
        call.side_effect = record
    overrides = pool_client.app.dependency_overrides
    for dependency in (get_current_password_throttle, get_login_throttle, get_activation_throttle):
        overrides[dependency] = lambda: attempts
    overrides[get_verification_email_throttle] = lambda: mails

    # WHEN
    response = flow.send(pool_client, _Setup(token, project["id"], reset, activation))

    # THEN
    assert response.status_code == flow.status
    assert held == [0] * flow.asked


# Every project route with a limit of its own, by endpoint name: its key in ``ALL_ROUTES`` of the
# tenant helpers and the answer it gives.
_LIMITED_PROJECT_ROUTES = {
    "submit_opinion": ("submit_opinion", 201),
    "delete_opinion": ("delete_opinion", 204),
    "export_result": ("export_result", 200),
    "invite_by_email": ("invite", 201),
}


def test_every_limited_project_route_has_a_case():
    """A new project route with a limit of its own must join the table above."""
    # GIVEN the endpoints the limiter holds a limit for
    limited = limiter._route_limits.keys() | limiter._dynamic_route_limits.keys()

    # WHEN
    project_routes = {
        route.endpoint.__name__
        for route in api_routes()
        if project_access_levels(route)
        and f"{route.endpoint.__module__}.{route.endpoint.__name__}" in limited
    }

    # THEN
    assert project_routes == set(_LIMITED_PROJECT_ROUTES)


@pytest.mark.parametrize(
    ("name", "status"), _LIMITED_PROJECT_ROUTES.values(), ids=_LIMITED_PROJECT_ROUTES.keys()
)
def test_no_connection_is_held_when_a_project_route_asks_the_limiter(
    pool_client, engine, monkeypatch, name, status
):
    """The limit of a route is counted in Redis, after the access check has read the database."""
    # GIVEN a project with an opinion, an account to invite and a limiter that records what is
    # held when it is asked
    token = register_and_login(pool_client, _ADDRESS)
    register_verified(pool_client, _PENDING_ADDRESS)
    project_id = create_project(pool_client, token)["id"]
    submit_opinion(pool_client, token, project_id)
    held: list[int] = []

    def record(request: Request, *_args: object) -> None:
        request.state.view_rate_limit = None
        held.append(engine.pool.checkedout())

    monkeypatch.setattr(limiter, "enabled", True)
    monkeypatch.setattr(limiter, "_check_request_limit", record)

    # WHEN
    response = send_route(pool_client, name, token, project_id, invitee_email=_PENDING_ADDRESS)

    # THEN
    assert response.status_code == status
    assert held == [0]


@pytest.mark.parametrize(
    "send", [_register("free@example.com"), _resend], ids=["sign-up", "resend"]
)
def test_others_are_answered_while_a_link_waits_for_a_connection(pool_client, engine, send):
    """Every connection can be out when the activation link is stored."""
    # GIVEN a pending account, and another request that takes the only connection between the
    # lookup of the address and the write of the link
    sender = FakeEmailSender()
    pool_client.app.dependency_overrides[get_email_service] = lambda: sender
    register(pool_client, _PENDING_ADDRESS)
    sender.verification_calls.clear()
    # The mail limit is asked on the loop, so the stand-in below takes the connection there.
    event.remove(engine, "checkout", _refuse_on_the_event_loop)
    with ThreadPoolExecutor() as threads:
        taken: Queue[Connection] = Queue()

        def take_the_connection(_address: str) -> bool:
            taken.put(engine.connect())
            return True

        mails = MagicMock(spec=EmailSendThrottle)
        mails.allow.side_effect = take_the_connection
        mails.record.side_effect = take_the_connection
        pool_client.app.dependency_overrides[get_verification_email_throttle] = lambda: mails

        # WHEN
        waiting = threads.submit(send, pool_client, None)
        connection = taken.get(timeout=30)
        health = pool_client.get("/api/v1/health")
        still_waiting = not waiting.done()
        connection.close()

        # THEN the other request is answered first, and the link goes out afterwards
        assert health.status_code == 200
        assert still_waiting
        assert waiting.result().status_code == 202
        assert len(sender.verification_calls) == 1


def _leave_one_worker_thread() -> None:
    to_thread.current_default_thread_limiter().total_tokens = 1


@pytest.mark.parametrize(
    ("path", "prepare", "fields"),
    [
        ("register", None, ("email", "password", "first_name", "last_name")),
        ("resend-verification", register, ("email", "password")),
        ("forgot-password", register_verified, ("email",)),
    ],
    ids=["sign-up", "resend", "forgot password"],
)
def test_requests_at_once_get_by_with_one_worker_thread(pool_client, path, prepare, fields):
    """A request that waits for a connection never keeps the thread its holder needs."""
    # GIVEN eight addresses, and one thread for all the work off the event loop
    sender = FakeEmailSender()
    pool_client.app.dependency_overrides[get_email_service] = lambda: sender
    requests = [_REGISTRATION | {"email": f"{number}@example.com"} for number in range(8)]
    for request in requests:
        if prepare is not None:
            prepare(pool_client, request["email"])
    prepared = len(sender.verification_calls)
    # The sign-ups above started the wait before the next mail to their addresses.
    get_verification_email_throttle.cache_clear()
    pool_client.portal.call(_leave_one_worker_thread)

    def send(request: dict[str, str]) -> int:
        body = {field: request[field] for field in fields}
        return pool_client.post(f"/api/v1/auth/{path}", json=body).status_code

    # WHEN they arrive together
    with ThreadPoolExecutor(len(requests)) as threads:
        answers = list(threads.map(send, requests))

    # THEN every one of them is answered and mails its link
    assert answers == [202] * len(requests)
    mailed = len(sender.verification_calls) - prepared + len(sender.calls)
    assert mailed == len(requests)


_OPINION = {"position": "Expert", "lower_bound": 40.0, "peak": 60.0, "upper_bound": 80.0}

# Method, path under /api/v1, body and answer of a signed-in request, under the releases it needs.
_SIGNED_IN_REQUESTS = {
    # get_current_user and ReleasingRoute
    "project list": ("GET", "projects", None, 200),
    # get_current_user, RequireProjectAccess and ReleasingRoute
    "one project": ("GET", "projects/{project}", None, 200),
    "submitted opinion": ("POST", "projects/{project}/opinions", _OPINION, 201),
    # get_current_user_fresh and ReleasingRoute
    "data export": ("GET", "users/me/export", None, 200),
}


@pytest.mark.parametrize(
    ("method", "path", "body", "status"),
    _SIGNED_IN_REQUESTS.values(),
    ids=_SIGNED_IN_REQUESTS.keys(),
)
def test_signed_in_requests_at_once_get_by_with_one_worker_thread(
    pool_client, method, path, body, status
):
    """Each call that reads the database gives the connection back without a second one."""
    # GIVEN eight accounts with a project each, none of them cached, and one thread
    accounts = []
    for number in range(8):
        token = register_and_login(pool_client, f"{number}@example.com")
        accounts.append((token, create_project(pool_client, token)["id"]))
    get_user_cache().clear()
    pool_client.portal.call(_leave_one_worker_thread)

    def send(account: tuple[str, str]) -> int:
        token, project = account
        url = f"/api/v1/{path.format(project=project)}"
        return pool_client.request(method, url, json=body, headers=auth_header(token)).status_code

    # WHEN they arrive together
    with ThreadPoolExecutor(len(accounts)) as threads:
        answers = list(threads.map(send, accounts))

    # THEN
    assert answers == [status] * len(accounts)


@pytest.mark.parametrize("path", ["projects", "users/me/export"], ids=["cached user", "fresh user"])
def test_no_connection_is_held_after_the_user_of_a_token_was_not_found(
    pool_client, engine, monkeypatch, path
):
    """The read that finds no account gives its connection back too."""
    # GIVEN a valid token of an account that does not exist
    held: list[int] = []
    monkeypatch.setattr(
        current_user, "_log_user_missing", lambda _id: held.append(engine.pool.checkedout())
    )

    # WHEN
    response = pool_client.get(f"/api/v1/{path}", headers=auth_header(create_access_token(uuid4())))

    # THEN
    assert response.status_code == 401
    assert held == [0]


def test_no_connection_is_held_after_the_account_could_not_be_read(
    pool_client, engine, monkeypatch
):
    """The sign-in gives its throttle slot back with the failed transaction closed."""
    # GIVEN a lookup that fails after its transaction began
    held: list[int] = []

    def failing_lookup(service: UserService, _email: str) -> None:
        service.session.connection()
        assert engine.pool.checkedout() == 1
        raise RuntimeError("no answer")

    monkeypatch.setattr(UserService, "get_by_email", failing_lookup)
    throttle = MagicMock(spec=LoginThrottle)
    throttle.release.side_effect = lambda _email: held.append(engine.pool.checkedout())
    pool_client.app.dependency_overrides[get_login_throttle] = lambda: throttle

    # WHEN
    with pytest.raises(RuntimeError, match="no answer"):
        _sign_in(_ADDRESS, DEFAULT_TEST_PASSWORD)(pool_client, None)

    # THEN
    assert held == [0]


def test_no_connection_is_held_after_an_activation_could_not_be_written(
    pool_client, engine, monkeypatch
):
    """The activation gives its throttle slot back with the failed transaction closed."""
    # GIVEN a link, and a commit that fails after the account was written
    sender = FakeEmailSender()
    overrides = pool_client.app.dependency_overrides
    overrides[get_email_service] = lambda: sender
    register(pool_client, _PENDING_ADDRESS)
    activation = sender.verification_calls[-1]["verify_url"].split("token=")[1]
    held: list[int] = []

    def failing_commit(session: Session) -> None:
        assert engine.pool.checkedout() == 1
        session.rollback()
        session.connection()
        raise RuntimeError("no commit")

    monkeypatch.setattr(Session, "commit", failing_commit)
    throttle = MagicMock(spec=LoginThrottle)
    throttle.release.side_effect = lambda _token: held.append(engine.pool.checkedout())
    overrides[get_activation_throttle] = lambda: throttle

    # WHEN
    with pytest.raises(RuntimeError, match="no commit"):
        _activate(DEFAULT_TEST_PASSWORD)(pool_client, _Setup("", "", "", activation))

    # THEN
    assert held == [0]


class _SendRecorder:
    """ASGI wrapper that records the connections checked out as the answer is sent.

    :ivar held: One entry per message of the response: its start and each part of its body.
    """

    def __init__(self, app: ASGIApp, engine: Engine) -> None:
        self.held: list[int] = []
        self._app = app
        self._engine = engine

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def recording_send(message: Message) -> None:
            if message["type"] in ("http.response.start", "http.response.body"):
                self.held.append(self._engine.pool.checkedout())
            await send(message)

        await self._app(scope, receive, recording_send)


def _add_opinions(engine: Engine, project_id: UUID, count: int) -> None:
    """Store the opinions of that many new experts, past the API, which takes one at a time."""
    with Session(engine) as session:
        experts = [
            User(
                email=f"expert{number}@example.com",
                hashed_password="not-a-real-hash",  # pragma: allowlist secret
                first_name="Expert",
                last_name=str(number),
            )
            for number in range(count)
        ]
        session.add_all(experts)
        session.add_all(
            ExpertOpinion(
                project_id=project_id,
                user_id=expert.id,
                position="Expert",
                lower_bound=10.0,
                peak=20.0,
                upper_bound=30.0,
            )
            for expert in experts
        )
        session.commit()


@pytest.mark.parametrize(
    ("path", "crowd"),
    [
        ("/api/v1/projects/{project}/result/export?format=csv", _CROWD),
        ("/api/v1/projects/{project}/result/export?format=pdf", 0),
        ("/api/v1/users/me/export", 0),
        ("/api/v1/projects", 0),
        ("/api/v1/projects/{project}", 0),
    ],
    ids=["csv export", "pdf export", "data export", "project list", "one project"],
)
def test_no_connection_is_held_while_the_answer_is_sent(pool_client, app, engine, path, crowd):
    """A client that reads slowly keeps no connection from the other requests."""
    # GIVEN a project with a result, and many opinions where the answer should be large
    token = register_and_login(pool_client, _ADDRESS)
    project_id = create_project(pool_client, token)["id"]
    submit_opinion(pool_client, token, project_id)
    _add_opinions(engine, UUID(project_id), crowd)
    recorder = _SendRecorder(app, engine)

    # WHEN
    response = TestClient(recorder).get(path.format(project=project_id), headers=auth_header(token))

    # THEN
    assert response.status_code == 200
    assert response.content.count(b"\n") >= crowd
    assert len(recorder.held) >= 2
    assert recorder.held == [0] * len(recorder.held)


def test_no_connection_is_held_while_an_export_is_rendered(pool_client, engine, monkeypatch):
    """The rows are read first, and the slow drawing of the file runs with no connection out."""
    # GIVEN a project with a result, and a look at the pool as the renderer is called
    token = register_and_login(pool_client, _ADDRESS)
    project_id = create_project(pool_client, token)["id"]
    submit_opinion(pool_client, token, project_id)
    held: list[int] = []

    def recording_labels(lang: ReportLang) -> ResultLabels:
        held.append(engine.pool.checkedout())
        return get_labels(lang)

    monkeypatch.setattr(result_export_service, "get_labels", recording_labels)

    # WHEN
    response = pool_client.get(
        f"/api/v1/projects/{project_id}/result/export?format=pdf", headers=auth_header(token)
    )

    # THEN
    assert response.status_code == 200
    assert held == [0]


def test_every_route_ends_its_session_before_the_answer_is_sent():
    """A session of the default scope would keep its connection until the answer is sent.

    One request must also get one session, and the dependency cache tells the scopes apart.
    """
    # WHEN
    uses = [
        (route_key(route), dependant.scope)
        for route in api_routes()
        for dependant in iter_dependants(route.dependant)
        if dependant.call is get_session
    ]

    # THEN
    assert any("/assistant/chat" in route for route, _ in uses), "no assistant route was walked"
    assert [use for use in uses if use[1] != "function"] == []

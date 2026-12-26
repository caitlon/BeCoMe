"""Pytest fixtures and helpers for API integration tests."""

import os
from collections.abc import Iterator
from contextlib import contextmanager

# The suite never inherits a developer's local switch from .env or the shell; a test
# that needs the assistant on sets it explicitly with monkeypatch.
os.environ["ASSISTANT_ENABLED"] = "false"

import dns.asyncresolver
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pytest_postgresql import factories
from slowapi.errors import RateLimitExceeded
from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, create_engine, select

from api.config import get_settings
from api.db.models import User
from api.db.session import get_session
from api.db.utils import utc_now
from api.dependencies import get_email_address_policy
from api.middleware.csrf import CSRFMiddleware
from api.middleware.exception_handlers import register_exception_handlers
from api.middleware.rate_limit import limiter, rate_limit_handler
from api.middleware.request_logging import RequestLoggingMiddleware
from api.openapi_responses import APP_RESPONSES
from api.routes import auth, calculate, health, invitations, opinions, projects, users
from api.services.email_policy import EmailAddressPolicy
from api.services.email_verification_service import EmailVerificationService, PendingCredentials
from api.services.user_cache import get_user_cache
from api.services.user_service import UserService
from tests.guards import api_answer_guard, connection_guard, store_guard
from tests.shared.database import sqlite_engine
from tests.shared.helpers import DEFAULT_TEST_PASSWORD, auth_header, insert_demo_experts
from tests.shared.pgvector import PG_CTL
from tests.shared.postgres_servers import prepare_for_server

# Registration address policy for the integration app, with the DNS half switched off so
# no test ever depends on a live resolver. The blocklist half stays on: it is a local
# lookup and the registration tests assert on it. The MX half is covered against a
# stubbed resolver in tests/unit/api/services/test_email_policy.py, and the tests that
# need a route-level DNS rejection override this dependency again with their own stub.
# The resolver is built with configure=False so importing this module never reads
# /etc/resolv.conf (which is absent in some containers).
_OFFLINE_EMAIL_POLICY = EmailAddressPolicy(
    resolver=dns.asyncresolver.Resolver(configure=False),
    mx_check_enabled=False,
)


api_answer_guard.install()
connection_guard.install()
store_guard.install()


@pytest.fixture(autouse=True)
def _every_answer_is_declared() -> Iterator[None]:
    """Fail a test whose client got an answer the OpenAPI document does not declare."""
    api_answer_guard.take_violations()  # What a unit test left behind is not this tier's.
    yield
    if found := api_answer_guard.take_violations():
        pytest.fail("undeclared answer(s):\n" + "\n".join(found), pytrace=False)


@pytest.fixture(autouse=True)
def _every_worker_call_gives_its_connection_back() -> Iterator[None]:
    """Fail a test whose app kept a connection when a worker-thread call ended."""
    connection_guard.take_violations()
    yield
    if found := connection_guard.take_violations():
        report = "connection(s) kept after a worker-thread call:\n" + "\n".join(found)
        pytest.fail(report, pytrace=False)


@pytest.fixture(autouse=True)
def _no_request_asks_a_store_on_the_event_loop() -> Iterator[None]:
    """Fail a test whose app asked a store on the event loop, where its client would wait."""
    store_guard.take_violations()
    yield
    if found := store_guard.take_violations():
        pytest.fail("store(s) asked on the event loop:\n" + "\n".join(found), pytrace=False)


def create_test_app() -> FastAPI:
    """Create FastAPI app without lifespan for testing.

    Includes all API routers and exception handlers for integration testing. The app does not
    run ``enforce_default_limits``, so integration limit tests here cover a route's own decorator
    and not the limiter's default limits; those are tested on the real app in
    ``test_default_rate_limits.py``.
    """
    settings = get_settings()
    app = FastAPI(
        title="BeCoMe API Test",
        version=settings.api_version,
        responses=APP_RESPONSES,
    )

    app.dependency_overrides[get_email_address_policy] = lambda: _OFFLINE_EMAIL_POLICY

    # Rate limiting setup (required for auth routes)
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, rate_limit_handler)  # type: ignore[arg-type]

    # CSRF double-submit guard (dormant unless the request carries the csrf_token cookie).
    app.add_middleware(CSRFMiddleware)

    # Binds the request id, which a streamed assistant turn's log record must keep.
    app.add_middleware(RequestLoggingMiddleware)

    # Register exception handlers (OCP: centralized error handling)
    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(calculate.router)
    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(projects.router)
    app.include_router(invitations.router)
    app.include_router(opinions.router)

    # Mirrors api/main.py::create_app(): imported here, never at module level, so the
    # shared test app still builds where the assistant extra is not installed.
    if settings.assistant_enabled:
        from api.assistant.deps import get_docs_retriever
        from api.assistant.errors import (
            AssistantBusyError,
            AssistantError,
            AssistantNotFoundError,
            AssistantRateLimitedError,
            AssistantUnavailableError,
            AssistantUpstreamError,
        )
        from api.assistant.exception_handlers import (
            assistant_busy_handler,
            assistant_error_handler,
            assistant_not_found_handler,
            assistant_rate_limited_handler,
            assistant_unavailable_handler,
            assistant_upstream_handler,
        )
        from api.routes import assistant
        from tests.shared.assistant_fakes import StaticDocsRetriever

        app.include_router(assistant.router)
        app.add_exception_handler(AssistantBusyError, assistant_busy_handler)  # type: ignore[arg-type]
        app.add_exception_handler(AssistantRateLimitedError, assistant_rate_limited_handler)  # type: ignore[arg-type]
        app.add_exception_handler(AssistantUnavailableError, assistant_unavailable_handler)  # type: ignore[arg-type]
        app.add_exception_handler(AssistantUpstreamError, assistant_upstream_handler)  # type: ignore[arg-type]
        app.add_exception_handler(AssistantNotFoundError, assistant_not_found_handler)  # type: ignore[arg-type]
        app.add_exception_handler(AssistantError, assistant_error_handler)  # type: ignore[arg-type]
        # No integration test may reach a real vector database or embedding server; a
        # test that needs particular passages overrides this again with its own fake.
        app.dependency_overrides[get_docs_retriever] = lambda: StaticDocsRetriever([])
    return app


def build_test_app(engine: Engine) -> FastAPI:
    """Create the test app with a new database session for every request.

    :param engine: Engine the sessions are bound to.
    :return: The app of ``create_test_app()`` with ``get_session`` overridden.
    """
    app = create_test_app()

    def override_get_session() -> Iterator[Session]:
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_session] = override_get_session
    return app


@contextmanager
def app_session(client: TestClient):
    """Yield a database session bound to the engine the test app writes through.

    Lets a test set up or inspect state the API exposes no endpoint for, using the
    same connection the app uses so nothing is hidden behind an open transaction.

    :param client: Test client whose app has get_session overridden.
    """
    generator = client.app.dependency_overrides[get_session]()
    try:
        yield next(generator)
    finally:
        generator.close()


def register(
    client: TestClient,
    email: str,
    password: str = DEFAULT_TEST_PASSWORD,
    first_name: str = "Test",
    last_name: str = "User",
):
    """Post a registration and return the raw response.

    :param client: Test client instance
    :param email: Email to register
    :param password: Password to register with
    :param first_name: First name to register with
    :param last_name: Last name to register with
    :return: The registration response
    """
    return client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "first_name": first_name,
            "last_name": last_name,
        },
    )


def mark_email_verified(client: TestClient, email: str) -> None:
    """Mark a registered address verified straight through the database.

    Registration only creates an unverified account, and login refuses those, so
    almost every test in the suite needs its fixture user activated. Doing it through
    the real register-mail-verify round trip would make every unrelated test depend on
    the verification feature (and on a captured email); writing the column directly is
    fast, deterministic, and keeps that coupling in one place. The real round trip is
    exercised in tests/integration/api/auth/test_email_verification.py.

    :param client: Test client instance
    :param email: Address of an already-registered account
    """
    with app_session(client) as session:
        user = session.exec(select(User).where(User.email == email.lower())).first()
        assert user is not None, f"no account is registered for {email}"
        user.email_verified_at = utc_now()
        session.add(user)
        session.commit()
        user_id = user.id
    get_user_cache().invalidate(user_id)


def stored_accounts(client: TestClient, email: str) -> list[dict]:
    """Return every stored account for an address, as plain field values.

    Registration no longer echoes the created user back, so tests that used to assert
    on the response body assert on the row instead. Values are copied out while the
    session is open, so callers never touch a detached ORM instance.

    :param client: Test client instance
    :param email: Address to look up (case-insensitive)
    :return: One dict per matching account (at most one, since the column is unique)
    """
    with app_session(client) as session:
        users = session.exec(select(User).where(User.email == email.lower())).all()
        return [
            {
                "id": user.id,
                "email": user.email,
                "first_name": user.first_name,
                "last_name": user.last_name,
                "email_verified_at": user.email_verified_at,
            }
            for user in users
        ]


def register_verified(
    client: TestClient,
    email: str,
    password: str = DEFAULT_TEST_PASSWORD,
    first_name: str = "Test",
    last_name: str = "User",
) -> None:
    """Register a user and activate the account, ready to log in.

    :param client: Test client instance
    :param email: Email to register
    :param password: Password to register with
    :param first_name: First name to register with
    :param last_name: Last name to register with
    """
    register(client, email, password, first_name, last_name)
    mark_email_verified(client, email)


def register_and_login(client: TestClient, email: str = "test@example.com") -> str:
    """Register a user, activate the account, and return their access token.

    :param client: Test client instance
    :param email: User email (default: test@example.com)
    :return: JWT access token
    """
    register_verified(client, email)
    response = client.post(
        "/api/v1/auth/login",
        data={"username": email, "password": DEFAULT_TEST_PASSWORD},
    )
    # Drop the session cookies the login set, so header-based tests authenticate purely
    # via the returned token; otherwise an ambient cookie would override an explicit
    # Authorization header (e.g. a later login as another user).
    client.cookies.clear()
    return response.json()["access_token"]


def delete_account(
    client: TestClient,
    token: str,
    dispositions: list[dict] | None = None,
    password: str = DEFAULT_TEST_PASSWORD,
):
    """Send DELETE /users/me with the current password and the given dispositions.

    :param client: Test client instance
    :param token: Access token of the account being deleted
    :param dispositions: Per-owned-project dispositions (default: none)
    :param password: Current password (default: the one ``register_and_login`` sets)
    :return: The raw response
    """
    return client.request(
        "DELETE",
        "/api/v1/users/me",
        json={"current_password": password, "project_dispositions": dispositions or []},
        headers=auth_header(token),
    )


def create_project(client: TestClient, token: str, name: str = "Test Project") -> dict:
    """Create a project and return its data.

    :param client: Test client instance
    :param token: Admin user's access token
    :param name: Project name
    :return: Project response data
    """
    response = client.post(
        "/api/v1/projects",
        json={"name": name},
        headers=auth_header(token),
    )
    return response.json()


def submit_opinion(
    client: TestClient,
    token: str,
    project_id: str,
    lower_bound: float = 40.0,
    peak: float = 60.0,
    upper_bound: float = 80.0,
    position: str = "Expert",
) -> dict:
    """Submit an opinion and return response data.

    :param client: Test client instance
    :param token: User's access token
    :param project_id: Project UUID string
    :param lower_bound: Fuzzy number lower bound
    :param peak: Fuzzy number peak
    :param upper_bound: Fuzzy number upper bound
    :param position: Expert's position
    :return: Opinion response data
    """
    response = client.post(
        f"/api/v1/projects/{project_id}/opinions",
        json={
            "position": position,
            "lower_bound": lower_bound,
            "peak": peak,
            "upper_bound": upper_bound,
        },
        headers=auth_header(token),
    )
    return response.json()


def join_project(
    client: TestClient, owner_token: str, project_id: str, email: str
) -> tuple[str, str]:
    """Register an expert, invite them into the project and accept as them.

    :param client: Test client instance
    :param owner_token: Access token of the project's admin, who sends the invitation
    :param project_id: Project UUID string
    :param email: Address of the expert to register and invite
    :return: The expert's access token and user id
    """
    expert_token = register_and_login(client, email)
    invitation = client.post(
        f"/api/v1/projects/{project_id}/invite",
        json={"email": email},
        headers=auth_header(owner_token),
    ).json()
    accept = client.post(
        f"/api/v1/invitations/{invitation['id']}/accept",
        headers=auth_header(expert_token),
    )
    assert accept.status_code == 201
    return expert_token, accept.json()["user_id"]


@pytest.fixture
def test_engine():
    """In-memory SQLite engine with the tables created and foreign keys enforced."""
    with sqlite_engine() as engine:
        yield engine


@pytest.fixture
def session(test_engine):
    """Create a database session for testing."""
    with Session(test_engine) as session:
        yield session


@pytest.fixture
def pending_account(session):
    """Register an account and return the raw activation token with its password.

    The database stores only the SHA-256 of the token, so the raw value is taken from
    the verification URL the service mints, the same trick the unit tests use.

    Also seeds the demo expert pool: the in-memory schema carries no data of its own,
    and without the pool ExampleProjectService.seed_for refuses to seed anything.
    """
    insert_demo_experts(session)
    password = "PendingPassword1!"
    users = UserService(session)
    user = users.create_user(
        email="pending@example.com",
        password=password,
        first_name="Pending",
        last_name="Account",
    )
    verification = EmailVerificationService(session)
    url = verification.create_verification_url(
        user,
        PendingCredentials(
            hashed_password=user.hashed_password,
            first_name=user.first_name,
            last_name=user.last_name,
        ),
    )
    return url.split("token=")[1], password


@pytest.fixture(autouse=True)
def _reset_auth_throttles():
    """Give each test fresh login, activation, current-password, reset-email, and
    verification-email throttles.

    All five factories are lru_cache singletons, so their in-memory state would
    otherwise leak between tests that reuse an email address, and every test that
    registers a user now goes through the verification-email throttle.
    """
    from api.auth.email_throttle import (
        get_reset_email_throttle,
        get_verification_email_throttle,
    )
    from api.auth.login_throttle import (
        get_activation_throttle,
        get_current_password_throttle,
        get_login_throttle,
    )

    def clear_all():
        get_login_throttle.cache_clear()
        get_activation_throttle.cache_clear()
        get_current_password_throttle.cache_clear()
        get_reset_email_throttle.cache_clear()
        get_verification_email_throttle.cache_clear()

    clear_all()
    yield
    clear_all()


@pytest.fixture
def assistant_settings(monkeypatch):
    """Switch the assistant on for one test; list this BEFORE any fixture that builds the app.

    ``create_test_app()`` reads the settings once, when it builds the app, to decide
    whether to mount the assistant router: the same gate ``api/main.py`` uses. A test
    that wants the router must therefore raise the flag and clear the settings cache
    before ``client`` or ``cookie_client`` builds the app, which is why this fixture has to
    come first in the test's parameter list: pytest sets up independent fixtures in the
    order the test names them.
    """
    monkeypatch.setenv("ASSISTANT_ENABLED", "1")
    get_settings.cache_clear()
    yield
    # Back to the suite's own default before the cache is cleared, so nothing that reads
    # the settings while the other fixtures tear down caches the raised flag.
    monkeypatch.setenv("ASSISTANT_ENABLED", "false")
    get_settings.cache_clear()


@pytest.fixture(autouse=True)
def _reset_user_cache():
    """Give each test a fresh user cache.

    ``get_user_cache`` is an lru_cache singleton whose in-memory state would
    otherwise leak between tests reusing a user id.
    """
    from api.services.user_cache import InMemoryUserCache

    get_user_cache.cache_clear()
    store = get_user_cache()
    if isinstance(store, InMemoryUserCache):
        store.clear()
    yield
    get_user_cache.cache_clear()


class _HeaderOnlyClient(TestClient):
    """Test client that discards response cookies after each request.

    Existing tests authenticate with an explicit Authorization header. Dropping the
    session cookies the app now sets keeps them isolated from cookie/CSRF behaviour: no
    ambient cookie overrides the header, and the CSRF check stays dormant. The cookie and
    CSRF flow is exercised through the plain ``cookie_client`` fixture instead.
    """

    def request(self, *args, **kwargs):
        response = super().request(*args, **kwargs)
        self.cookies.clear()
        return response


@pytest.fixture
def client(test_engine):
    """Create a header-auth test client (session cookies are not retained)."""
    with _HeaderOnlyClient(build_test_app(test_engine)) as test_client:
        yield test_client


@pytest.fixture
def cookie_client(test_engine):
    """Create a cookie-retaining test client for the cookie + CSRF session flow.

    The base URL is https, and it has to be: the session cookies are ``Secure`` (their
    ``__Host-``/``__Secure-`` prefixes are only valid that way), and httpx applies the
    same rule a browser does: it stores such a cookie but will not send it back over
    plain http. On ``http://testserver`` every request after login would arrive with no
    cookies at all, which reads as "authentication is broken" rather than as the
    transport mismatch it is.
    """
    with TestClient(build_test_app(test_engine), base_url="https://testserver") as test_client:
        yield test_client


@pytest.fixture
def client_with_session(test_engine):
    """Create test client with access to database session for direct manipulation.

    Useful for tests that need to modify database state directly.
    Uses the same session instance for both app and test code to avoid
    transaction isolation issues.
    """
    test_app = create_test_app()

    with Session(test_engine) as session:

        def override_get_session():
            yield session

        test_app.dependency_overrides[get_session] = override_get_session

        with _HeaderOnlyClient(test_app) as test_client:
            yield test_client, session


def _load_schema(**kwargs) -> None:
    """Create the tables of the models in the database that pytest-postgresql names."""
    engine = create_engine(
        f"postgresql+psycopg2://{kwargs['user']}:"
        f"@{kwargs['host']}:{kwargs['port']}/{kwargs['dbname']}"
    )
    SQLModel.metadata.create_all(engine)
    engine.dispose()


postgresql_server = factories.postgresql_proc(executable=PG_CTL)


@pytest.fixture(scope="session")
def postgresql_proc(request, tmp_path_factory):
    """Start the one PostgreSQL server of this test process.

    It replaces the fixture that pytest-postgresql has under this name, so a test file that asks
    for the plugin's own fixtures gets this server too. The servers of killed runs are stopped
    first, because macOS has 32 shared memory segments and each server holds one.
    """
    prepare_for_server(tmp_path_factory.getbasetemp())
    return request.getfixturevalue("postgresql_server")


postgresql = factories.postgresql("postgresql_proc")
postgresql_schema_proc = factories.postgresql_noproc(
    depends_on="postgresql_proc", load=[_load_schema]
)
postgresql_with_schema = factories.postgresql("postgresql_schema_proc")


@pytest.fixture
def pg_engine(postgresql_with_schema) -> Iterator[Engine]:
    """Engine on a PostgreSQL database with the tables of the models."""
    info = postgresql_with_schema.info
    engine = create_engine(
        f"postgresql+psycopg2://{info.user}:@{info.host}:{info.port}/{info.dbname}"
    )
    yield engine
    engine.dispose()


@pytest.fixture
def tokyo_engine(postgresql_with_schema):
    """Engine on a PostgreSQL database with the tables, its sessions in Asia/Tokyo."""
    info = postgresql_with_schema.info
    engine = create_engine(
        f"postgresql+psycopg2://{info.user}:@{info.host}:{info.port}/{info.dbname}",
        connect_args={"options": "-c timezone=Asia/Tokyo"},
    )
    yield engine
    engine.dispose()

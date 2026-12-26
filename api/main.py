"""FastAPI application entry point."""

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from typing import Literal

import sentry_sdk
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sentry_sdk.integrations import DidNotEnable, Integration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.redis import RedisIntegration
from slowapi.errors import RateLimitExceeded

from api.observability.error_hooks import (
    LifespanFailedError,
    install_loop_handler,
    install_process_hooks,
    log_lifespan_failure,
)

# Before the imports below: api.middleware.rate_limit reads the settings and opens the limiter's
# storage when it is imported, and an exception there ends the process.
install_process_hooks()

from api.config import Environment, Settings, get_settings
from api.db.engine import create_db_and_tables, warm_up_connection_pool
from api.middleware.body_size import BodySizeLimitMiddleware
from api.middleware.csrf import CSRFMiddleware
from api.middleware.exception_handlers import register_exception_handlers
from api.middleware.origin_lock import OriginLockMiddleware
from api.middleware.rate_limit import enforce_default_limits, limiter, rate_limit_handler
from api.middleware.request_logging import RequestLoggingMiddleware
from api.middleware.security_headers import SecurityHeadersMiddleware
from api.middleware.unhandled_errors import UnhandledErrorMiddleware
from api.observability.logging_config import setup_logging
from api.observability.sentry_filter import (
    data_collection,
    filter_breadcrumb,
    filter_event,
    scrub_span,
)
from api.openapi_responses import APP_RESPONSES
from api.routes import auth, calculate, health, invitations, opinions, projects, users
from api.startup_checks import run_startup_checks

logger = logging.getLogger("api.main")


# What ends the lifespan from outside, at any point of it.
_INTERRUPTS = (KeyboardInterrupt, SystemExit, GeneratorExit)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
    """Run the application, and let no exception text out when its start or stop fails.

    Starlette turns the traceback of whatever leaves the lifespan into a string and uvicorn logs
    it. So the failure is logged here, where the formatters reduce it, and
    :class:`~api.observability.error_hooks.LifespanFailedError` is raised in its place.

    An interrupt, and a cancellation while the application serves, are no failure of the start or
    the stop. They pass through as the same exception, but without the exception behind it, which
    would be printed too: when the server ends on an exception, its lifespan is cancelled while
    that exception is handled. An interrupt also loses its text.

    :param app: The application.
    :raises LifespanFailedError: If the start or the stop fails.
    """
    phase: Literal["startup", "shutdown"] = "startup"
    serving = False
    try:
        async with _running(app):
            phase = "shutdown"
            serving = True
            yield
            serving = False
    except _INTERRUPTS as exc:
        exc.args = ()
        # Setting the cause also suppresses the context.
        exc.__cause__ = None
        raise
    except BaseException as exc:
        if serving and isinstance(exc, asyncio.CancelledError):
            # Its text stays: a cancel scope recognises its own cancellation by it.
            exc.__cause__ = None
            raise
        log_lifespan_failure(phase, exc)
        raise LifespanFailedError from None


@asynccontextmanager
async def _running(app: FastAPI) -> AsyncGenerator[None]:
    """Initialize database tables and log the application lifecycle.

    The startup and shutdown records carry the running version and active
    profile so the journal pins which build and environment served the run.
    The backends are checked in a background task once the app has started, so
    the app serves at once, and the task is cancelled if it is still running at
    shutdown, including when the app exits on an exception. Test runs skip the
    checks, which would reach the network. It also installs the loop handler of
    ``api/observability/error_hooks.py`` and puts the previous one back at shutdown.
    """
    settings = get_settings()
    lifecycle = {"api_version": settings.api_version, "environment": settings.environment.value}

    create_db_and_tables()
    # Establish one live connection now so the first real request hits a warm pool
    # instead of paying the TCP + TLS + auth cost (a no-op for SQLite/test runs).
    warm_up_connection_pool()
    logger.info("Application started", extra={"event": "app_startup", **lifecycle})
    # Before the checks task exists, so its failures and those of every task the app starts
    # reach a handler that keeps the message of an exception out of stderr.
    restore_loop_handler = install_loop_handler(asyncio.get_running_loop())
    try:
        checks = None if settings.testing else asyncio.create_task(run_startup_checks(settings))
        try:
            yield
        finally:
            if checks is not None:
                checks.cancel()
                with suppress(asyncio.CancelledError):
                    await checks
            if settings.assistant_enabled:
                # Imported only when the flag is on, like the router in create_app(), so a
                # deployed process never loads the assistant package.
                from api.assistant.agent.tracing import shutdown_tracing
                from api.assistant.deps import close_assistant_resources

                try:
                    shutdown_tracing()
                finally:
                    await close_assistant_resources()
            logger.info("Application stopped", extra={"event": "app_shutdown", **lifecycle})
    finally:
        # Outermost, so the loop's own handler comes back even when the cleanup above raises.
        restore_loop_handler()


def _init_sentry(settings: Settings) -> None:
    """Initialise Sentry error tracking when a DSN is configured.

    The FastAPI integration is auto-detected and adds request context. An
    exception a route raises is reported by ``UnhandledErrorMiddleware``; one
    that escapes to Starlette's ``ServerErrorMiddleware`` is reported by the
    integration. A no-op when the DSN is unset, which keeps development and
    tests offline.

    What the SDK collects is set by :func:`api.observability.sentry_filter.data_collection`, and
    three hooks apply the allowlist again on the result:
    :func:`api.observability.sentry_filter.filter_event` for every event, which drops the repeats of
    a failed start or stop and empties the value of every exception (a database error keeps its
    reduced text, and an exception of a marked class keeps the first line of its message),
    :func:`api.observability.sentry_filter.filter_breadcrumb` for every breadcrumb and
    :func:`api.observability.sentry_filter.scrub_span` for every span. The first two also reduce the
    log record of a library, as the log handlers do. There are no transactions: a sampled request is
    a segment span. The logging integration turns an ERROR record into an event and an INFO record
    into a breadcrumb, and sends no record as a Sentry log. The SDK attaches no stack trace to an
    event that has no exception, so such an ERROR record stays grouped by its message. The Redis
    integration is switched off, and so are ``LangchainIntegration``, ``LanggraphIntegration`` and
    ``OpenAIIntegration``: the assistant's failures reach Sentry through its log record.

    :param settings: Application settings.
    """
    if settings.sentry_dsn:
        disabled_integrations: list[Integration] = [
            # The Redis integration records command keys, which hold token and session
            # ids and a digest of the email address.
            RedisIntegration()
        ]
        # LangchainIntegration, LanggraphIntegration and OpenAIIntegration enable themselves
        # when their package is installed, and each reports a failed model call with the
        # exception's message. All three are listed because switching one off leaves the others on.
        # DidNotEnable is suppressed because each package comes only with the assistant
        # extra, and then the integration cannot enable itself.
        with suppress(DidNotEnable):
            from sentry_sdk.integrations.langchain import LangchainIntegration

            disabled_integrations.append(LangchainIntegration())
        with suppress(DidNotEnable):
            from sentry_sdk.integrations.langgraph import LanggraphIntegration

            disabled_integrations.append(LanggraphIntegration())
        with suppress(DidNotEnable):
            from sentry_sdk.integrations.openai import OpenAIIntegration

            disabled_integrations.append(OpenAIIntegration())
        sentry_sdk.init(
            dsn=settings.sentry_dsn,
            traces_sample_rate=0.1,
            environment=settings.environment.value,
            # Left out, it follows SENTRY_DEBUG, and then the SDK prints the text of every
            # exception it drops as a repeat to stderr.
            debug=False,
            # What the SDK collects, key by key (api/observability/sentry_filter.py). This replaces
            # the 2.x switches send_default_pii and include_local_variables; the SDK's defaults for
            # it collect the user, the query string, bodies and frame locals.
            data_collection=data_collection(),
            disabled_integrations=disabled_integrations,
            # The logging integration is not installed unless it is passed: an ERROR record
            # becomes an issue, an INFO record becomes a breadcrumb and no record leaves as a
            # Sentry log, which would carry its message and extra fields.
            integrations=[
                LoggingIntegration(
                    level=None, event_level=logging.ERROR, breadcrumb_level=logging.INFO
                )
            ],
            # Since 3.0 the SDK attaches the current stack to every message without an
            # exception. That would change the grouping of an ERROR record without one,
            # which is grouped by its message.
            attach_stacktrace=False,
            # A second layer behind data_collection, whose http_bodies is empty.
            max_request_body_size="never",
            before_send=filter_event,
            before_breadcrumb=filter_breadcrumb,
            before_send_span=scrub_span,
        )


def _report_disabled_bot_check(settings: Settings) -> None:
    """Record an ERROR when a deployed service runs with the bot check switched off.

    ``TURNSTILE_ENABLED`` is a kill switch. The check is fail-closed, so a Cloudflare
    siteverify outage refuses every request to register, login, forgot-password and
    resend-verification, and flipping the switch is the only way out that does not
    involve a revert and a redeploy. ``Settings`` therefore lets such a deploy start.

    What it may not do is start quietly: in that state the four unauthenticated
    endpoints are open to a script, and nothing downstream can tell a deploy that meant
    to turn the check off from one that never turned it on. ERROR is the level Sentry
    turns into an event and a Better Stack alert keys on, so the state is visible for
    as long as it lasts rather than only in whoever set the variable.

    :param settings: Application settings.
    """
    if settings.is_deploy and not settings.turnstile_enabled:
        logger.error(
            "Bot check disabled on a deployed service",
            extra={
                "event": "turnstile_disabled",
                "environment": settings.environment.value,
            },
        )


def create_app() -> FastAPI:
    """Create and configure FastAPI application.

    Exception handling follows OCP: all API exceptions are handled
    centrally in middleware, routes don't need try-except blocks.
    """
    settings = get_settings()
    setup_logging(settings)
    _init_sentry(settings)
    # After both, so the record reaches the configured handlers and the tracker rather
    # than only stderr.
    _report_disabled_bot_check(settings)

    # Hide interactive docs and the OpenAPI schema in production so the full API
    # surface (every route and schema) is not publicly enumerable.
    docs_hidden = settings.environment is Environment.PROD
    app = FastAPI(
        title="BeCoMe API",
        description="Best Compromise Mean: group decision making under fuzzy uncertainty",
        version=settings.api_version,
        lifespan=lifespan,
        docs_url=None if docs_hidden else "/docs",
        redoc_url=None if docs_hidden else "/redoc",
        openapi_url=None if docs_hidden else "/openapi.json",
        dependencies=[Depends(enforce_default_limits)],
        responses=APP_RESPONSES,
    )

    # Rate limiting: enforce_default_limits (an app-level dependency, see the FastAPI call above)
    # counts the default limits of this limiter; a route's own @limiter.limit applies on top.
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, rate_limit_handler)  # type: ignore[arg-type]

    # Innermost: answers an exception no handler maps with a 500 that then passes back out
    # through every middleware below, CORS included.
    app.add_middleware(UnhandledErrorMiddleware)

    # Security headers middleware (executes after everything but the error guard)
    app.add_middleware(SecurityHeadersMiddleware)

    # Session-bound CSRF check for cookie-authenticated mutations (no-op for Bearer clients).
    app.add_middleware(CSRFMiddleware)

    # Body-size guard. It sits inside the request logging below, so the access line reports
    # the 413 the client got and the guard's own records carry the request id. Logging never
    # reads the body, so the guard still drops an over-large body before anything buffers it.
    app.add_middleware(BodySizeLimitMiddleware)

    # Origin lock: a deployed service refuses a request without the Cloudflare origin
    # secret. It sits inside the request logging, so the access line records the 403 and
    # its unverified address, outside the body-size guard, so nothing is read before the
    # refusal, and inside CORS, so a refusal stays readable to the SPA.
    if settings.is_deploy:
        app.add_middleware(OriginLockMiddleware)

    # Request/response logging with correlation IDs. Outside the body-size guard, because the
    # access line has to report what the client actually got, the guard's 413 included.
    app.add_middleware(RequestLoggingMiddleware)

    # CORS middleware for frontend integration (restricted for security). Added last, so
    # it is outermost: a refusal produced by any middleware inside it (the origin-lock
    # 403, the CSRF 403, the body-size 413, the rate-limit 429) still carries the CORS
    # headers, without which the browser hides the response from the SPA. It also answers
    # preflight OPTIONS on its own, before the rate limit or the request log ever see them.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Authorization",
            "Accept",
            "Accept-Language",
            "X-Request-ID",
            "X-CSRF-Token",
            # The SPA and the API are on different hosts, so the sign-up and sign-in
            # requests are cross-origin: without this the browser's preflight refuses
            # the Turnstile token header and the request never leaves the page.
            "X-Turnstile-Token",
        ],
        # allow_headers covers the request direction only. The SPA runs on a different
        # host than the API, so the CSRF token reaches it as a response header, and a
        # cross-origin response header stays invisible to JavaScript unless it is named
        # here (see api/auth/cookies.py::set_csrf_header). Retry-After is exposed for the
        # same reason: the SPA's retry timer reads it off a 429 and off the assistant's busy 503.
        expose_headers=["X-CSRF-Token", "Retry-After"],
        max_age=600,  # Cache preflight requests for 10 minutes
    )

    # Register exception handlers (OCP: centralized error handling)
    register_exception_handlers(app)

    # Register routers
    app.include_router(health.router)
    app.include_router(calculate.router)
    app.include_router(auth.router)
    app.include_router(users.router)
    app.include_router(projects.router)
    app.include_router(invitations.router)
    app.include_router(opinions.router)

    # Imported only when the flag is on, so the assistant package - and, once later
    # PRs add them, its LangChain/LangGraph imports from the "assistant" extra -
    # never loads in a process that leaves the flag off. Settings._validate_assistant_deploy
    # refuses to start a Railway environment other than dev and prod with
    # assistant_enabled set.
    if settings.assistant_enabled:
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

        app.include_router(assistant.router)
        # Registered here, not in EXCEPTION_MAP, so a deployed process never imports
        # the assistant package to build its error table. A specific class outranks
        # the BeCoMeAPIError handler, and a subclass's own handler outranks the
        # AssistantError one, so these answer before the generic ones.
        app.add_exception_handler(AssistantBusyError, assistant_busy_handler)  # type: ignore[arg-type]
        app.add_exception_handler(AssistantRateLimitedError, assistant_rate_limited_handler)  # type: ignore[arg-type]
        app.add_exception_handler(AssistantUnavailableError, assistant_unavailable_handler)  # type: ignore[arg-type]
        app.add_exception_handler(AssistantUpstreamError, assistant_upstream_handler)  # type: ignore[arg-type]
        app.add_exception_handler(AssistantNotFoundError, assistant_not_found_handler)  # type: ignore[arg-type]
        app.add_exception_handler(AssistantError, assistant_error_handler)  # type: ignore[arg-type]

    return app


app = create_app()

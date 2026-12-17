"""The application's route table, read from the real app, for the structural guards.

Shared by ``test_route_access_levels.py``, ``schemas/test_route_bodies_forbid_extra.py``
and, in the integration tier, the anonymous-request test, ``test_test_app_routes.py`` and
``test_test_app_handlers.py``: the route walk, the one decision they share (the list of
routes a caller may reach without signing in), and the real application, built once as a
laptop builds it and once as a deployed service does.
"""

import logging
import os
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from functools import lru_cache
from unittest import mock

from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from api.auth.dependencies import (
    get_current_token_payload,
    get_current_user,
    get_current_user_fresh,
)
from api.dependencies import RequireProjectAccess, require_project_admin, require_project_member

# Routes that answer without an access token, each with the reason that is acceptable.
# Adding a line is a decision, not a formality: the route must hold nothing a stranger
# may not see.
PUBLIC_ROUTES: dict[str, str] = {
    "GET /api/v1/health": "Liveness probe: a fixed status, no data.",
    "POST /api/v1/auth/register": "Creates an account; guarded by the bot check and limits.",
    "POST /api/v1/auth/login": "Trades credentials for a token; guarded by the login throttle.",
    "POST /api/v1/auth/verify-email": "The single-use token mailed to the address is the credential.",
    "POST /api/v1/auth/resend-verification": "Answers the same for any address; throttled.",
    "POST /api/v1/auth/refresh": (
        "Authenticated by its own credential, the refresh token (cookie, else body), which "
        "the handler decodes and rotates; 401 without a valid one. The access token has "
        "expired by the time it is called, so it takes none."
    ),
    "POST /api/v1/auth/forgot-password": (  # pragma: allowlist secret
        "Answers 202 for any address; guarded and throttled."
    ),
    "POST /api/v1/auth/reset-password": (  # pragma: allowlist secret
        "The single-use token mailed to the address is the credential."
    ),
    "GET /api/v1/users/{user_id}/photo": (
        "An <img> tag cannot send a header and members render each other's avatars; serves "
        "only the avatar bytes and 404s without one."
    ),
}

# The routes FastAPI itself registers for the interactive docs and the schema, which are not
# ``APIRoute`` entries. Production switches all of them off.
FRAMEWORK_ROUTES: frozenset[str] = frozenset(
    {"Route /openapi.json", "Route /docs", "Route /docs/oauth2-redirect", "Route /redoc"}
)

# The ``assistant`` settings the build needs: the router is mounted only when the flag is on.
_BUILD_ENV: dict[str, str | None] = {
    "APP_ENV": "dev",
    "SECRET_KEY": "a-sufficiently-strong-secret-value",  # pragma: allowlist secret
    "ASSISTANT_ENABLED": "true",
}


@contextmanager
def _logging_state_kept() -> Iterator[None]:
    """Leave the process-wide loggers as found, whatever the block configures.

    Importing ``api.main`` and calling ``create_app`` run ``setup_logging``, which sets
    level, handlers and propagation on the ``api`` logger and the third-party loggers it
    names, and the formatter of the last-resort handler. For the rest of the worker that
    would change what every other test logs, so all of it is put back.
    """
    from api.logging_config import _EXTERNAL_LOG_LEVELS

    saved = {
        name: (list(log.handlers), log.level, log.propagate)
        for name in ("api", *_EXTERNAL_LOG_LEVELS)
        for log in (logging.getLogger(name),)
    }
    last_resort = logging.lastResort
    formatter = last_resort.formatter if last_resort is not None else None
    try:
        yield
    finally:
        for name, (handlers, level, propagate) in saved.items():
            log = logging.getLogger(name)
            log.handlers[:] = handlers
            log.setLevel(level)
            log.propagate = propagate
        if last_resort is not None:
            last_resort.setFormatter(formatter)


def iter_api_routes(routes: Iterable[object]) -> Iterator[APIRoute]:
    """Walk a route list and yield every ``APIRoute``, descending into sub-routers.

    FastAPI wraps an included router in a container that keeps the real router under
    ``original_router``; both shapes are handled so the walk does not depend on that.

    :param routes: Routes or route containers to walk.
    :return: Iterator over the concrete API routes found.
    """
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
            continue
        nested = getattr(route, "routes", None)
        if nested is None:
            nested = getattr(getattr(route, "original_router", None), "routes", None)
        if nested is not None:
            yield from iter_api_routes(nested)


def route_key(route: APIRoute) -> str:
    """Render a route as the ``METHOD /path`` key the pinned tables use.

    :param route: The route to render.
    :return: Its stable identifier.
    """
    return f"{','.join(sorted(route.methods))} {route.path}"


def iter_dependants(dependant: Dependant) -> Iterator[Dependant]:
    """Yield every dependency below a route, at any depth.

    :param dependant: The route's resolved dependency tree.
    :return: Iterator over the sub-dependencies, the route's own entry excluded.
    """
    for sub in dependant.dependencies:
        yield sub
        yield from iter_dependants(sub)


def declares_authentication(route: APIRoute) -> bool:
    """Report whether a dependency in the route's tree refuses an anonymous caller.

    ``RequireProjectAccess`` is not listed because it takes ``CurrentUser``, so its
    routes already hold ``get_current_user``; ``_get_access_token`` only reads the token.
    The assistant chat calls ``get_current_user`` as a function from
    ``get_assistant_user``, so that wrapper is listed instead. It is imported here so
    importing this module does not load the assistant package.

    :param route: The route to inspect.
    :return: True when an authentication dependency sits anywhere in its tree.
    """
    from api.assistant.deps import get_assistant_user

    known = (
        get_current_user,
        get_current_user_fresh,
        get_current_token_payload,
        get_assistant_user,
    )
    return any(sub.call in known for sub in iter_dependants(route.dependant))


def project_access_levels(route: APIRoute) -> set[str]:
    """Collect the project access levels a route requires.

    The shared member and admin instances are told apart by identity, so no private
    attribute is read.

    :param route: The route to inspect.
    :return: The levels found: ``member``, ``admin``, both, or none.
    :raises AssertionError: If the route carries a ``RequireProjectAccess`` that is
        neither shared instance.
    """
    levels: set[str] = set()
    for sub in iter_dependants(route.dependant):
        if not isinstance(sub.call, RequireProjectAccess):
            continue
        if sub.call is require_project_member:
            levels.add("member")
        elif sub.call is require_project_admin:
            levels.add("admin")
        else:
            raise AssertionError(f"{route_key(route)} uses an unnamed RequireProjectAccess")
    return levels


def unaccounted_routes(routes: Iterable[object]) -> list[str]:
    """List the routes of an app that no guard here can see.

    The walk reads ``APIRoute`` entries only, so a plain ``Route``, a ``Mount`` or a
    WebSocket route would pass every guard unnoticed. An included router is a container
    and is searched through; anything else that is not an ``APIRoute`` is reported as
    ``"<class name> <path>"``.

    :param routes: The app's ``routes`` or a container's.
    :return: The routes that are neither an ``APIRoute`` nor an included router.
    """
    found: list[str] = []
    for route in routes:
        if isinstance(route, APIRoute):
            continue
        inner = getattr(route, "original_router", None)
        if inner is not None:
            found.extend(unaccounted_routes(inner.routes))
        else:
            found.append(f"{type(route).__name__} {getattr(route, 'path', '?')}")
    return found


# The settings a deployed service needs before ``create_app`` adds its deploy-only
# middleware, all dummies: nothing is connected to, because no lifespan starts. ``None``
# removes a variable, so the build does not depend on what the caller's environment holds;
# the prod profile counts as a deploy either way.
_DEPLOYED_BUILD_ENV: dict[str, str | None] = {
    "APP_ENV": "prod",
    "SECRET_KEY": "a-sufficiently-strong-secret-value",  # pragma: allowlist secret
    "DATABASE_URL": "postgresql://user:pass@host:5432/db",  # pragma: allowlist secret
    "MIGRATION_DATABASE_URL": "postgresql://migrator:pass@host:5432/db",  # pragma: allowlist secret
    "REDIS_URL": "redis://localhost:6379/0",
    "CLOUDFLARE_ORIGIN_SECRET": "an-origin-verify-secret",  # pragma: allowlist secret
    "CORS_ORIGINS": '["https://app.example.com"]',
    "FRONTEND_BASE_URL": "https://app.example.com",
    "EMAIL_PROVIDER": "http",
    "EMAIL_API_KEY": "a-resend-api-key",  # pragma: allowlist secret
    "TURNSTILE_ENABLED": "true",
    "TURNSTILE_SECRET_KEY": "a-turnstile-secret",  # pragma: allowlist secret
    "TURNSTILE_HOSTNAMES": '["app.example.com"]',
    "ASSISTANT_ENABLED": "false",
    "TESTING": None,
    "RAILWAY_ENVIRONMENT_NAME": None,
    "CLOUDFLARE_ORIGIN_SECRET_PREVIOUS": None,
}


def _build_real_app(env: dict[str, str | None], *, deployed: bool) -> FastAPI:
    """Build the real application under the given environment and return it.

    The build runs in a scratch working directory so a developer's ``.env`` is not read,
    and the settings cache is cleared on both sides. No lifespan starts, so no database
    is opened and nothing reaches the network.

    :param env: Variables to set for the build; ``None`` removes one.
    :param deployed: Whether the settings must count as a deployed service.
    :return: The application ``create_app`` builds.
    :raises AssertionError: If the settings disagree with ``deployed``.
    """
    from api.config import get_settings

    kept = {name: value for name, value in env.items() if value is not None}
    with tempfile.TemporaryDirectory() as scratch, _logging_state_kept():
        cwd = os.getcwd()
        os.chdir(scratch)
        try:
            # Imported before the environment is patched: modules such as the rate limiter
            # build their state from the settings at import, and that state outlives the build.
            import api.main

            with mock.patch.dict(os.environ, kept):
                for name in env.keys() - kept.keys():
                    os.environ.pop(name, None)
                get_settings.cache_clear()
                try:
                    assert get_settings().is_deploy is deployed, (
                        f"the build was meant to be deployed={deployed}"
                    )
                    return api.main.create_app()
                finally:
                    get_settings.cache_clear()
        finally:
            os.chdir(cwd)


@lru_cache(maxsize=1)
def real_app() -> FastAPI:
    """Build the real application once, assistant router included, and return it.

    :return: The application ``create_app`` builds on a laptop, with the assistant on.
    """
    return _build_real_app({**_BUILD_ENV, "RAILWAY_ENVIRONMENT_NAME": None}, deployed=False)


@lru_cache(maxsize=1)
def deployed_real_app() -> FastAPI:
    """Build the real application once as a deployed service builds it, and return it.

    The assistant is off: no middleware depends on it, and a deployed build with it on
    needs the assistant's whole deploy configuration.

    :return: The application ``create_app`` builds under the prod profile with
        ``TESTING`` unset, deploy-only middleware included.
    """
    return _build_real_app(_DEPLOYED_BUILD_ENV, deployed=True)


def app_routes() -> tuple[object, ...]:
    """Return ``app.routes`` of the application built by :func:`real_app`.

    :return: The top-level routes and route containers, with the assistant switched on.
    """
    return tuple(real_app().routes)


@lru_cache(maxsize=1)
def api_routes() -> tuple[APIRoute, ...]:
    """List every ``APIRoute`` of the application built by :func:`app_routes`.

    :return: Every API route the application exposes with the assistant switched on.
    """
    return tuple(iter_api_routes(app_routes()))

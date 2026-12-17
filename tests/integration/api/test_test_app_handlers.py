"""The integration test app answers errors the way the real app does.

``create_test_app()`` builds the integration tier's app by hand, and ``test_test_app_routes.py``
pins that its routes equal the real app's. Routes are only part of what a client sees: a 429, a
422 or a 500 comes from an exception handler, a middleware or an app-level dependency, and an
app that registers a different one answers differently from the real service while every
integration test stays green. The 429 was the case that showed it: the test app registered
slowapi's raw handler, so no test saw the ``rate_limit_exceeded`` log record or the
``Retry-After`` header clients get from ``rate_limit_handler``.

This compares what each app has, with the assistant switched on in the test app and in the
real app a laptop builds (the real app a deploy builds, read for its middleware only, has it
off):

* The exception handlers must be the same objects under the same keys. There is no deliberate
  difference today, so any difference is a bug in ``create_test_app()``.
* The set of middleware classes (not their order or options) may differ only where
  ``DELIBERATE_MIDDLEWARE_DIFFERENCES`` says so, each with the reason and the test files that
  cover the behaviour instead. The table is checked both ways: a listed class must be absent
  from the test app and present in the real app (built as a deploy builds it for a class
  ``create_app()`` adds only on a deployed service), and every covering file it names must
  exist.
* The real app has the default-limits dependency and the test app leaves it out on purpose.

The last test checks the behaviour the first one protects: the 429 the test app answers.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import cast
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.testclient import TestClient

from api.middleware.body_size import BodySizeLimitMiddleware
from api.middleware.origin_lock import OriginLockMiddleware
from api.middleware.rate_limit import (
    LIMIT_PWD_RESET,
    enforce_default_limits,
    limiter,
)
from api.middleware.security_headers import SecurityHeadersMiddleware
from api.middleware.unhandled_errors import UnhandledErrorMiddleware
from tests.integration.api.conftest import create_test_app
from tests.shared.helpers import captured_log_records
from tests.unit.api.route_table import deployed_real_app, real_app

_REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class DeliberateDifference:
    """A middleware the real app has and the test app leaves out on purpose.

    :param reason: Why the test app leaves it out.
    :param covered_in: The test files, from the repository root, that test its behaviour
        instead.
    :param deployed_only: Whether ``create_app()`` adds it only on a deployed service, so it
        is looked for in the real app as a deploy builds it.
    """

    reason: str
    covered_in: tuple[str, ...]
    deployed_only: bool = False


# Middleware the real app has and the test app leaves out, each with the reason and where the
# behaviour is tested instead. Adding an entry is a decision, not a formality: say where the
# behaviour is covered, and check that the file does cover it.
DELIBERATE_MIDDLEWARE_DIFFERENCES: dict[type, DeliberateDifference] = {
    UnhandledErrorMiddleware: DeliberateDifference(
        reason=(
            "Without it an exception no handler maps reaches TestClient raised, with its "
            "traceback, so a broken integration test fails at the bug and not on an opaque 500."
        ),
        covered_in=("tests/unit/api/middleware/test_unhandled_errors.py",),
    ),
    SecurityHeadersMiddleware: DeliberateDifference(
        reason=(
            "Response headers only; no test that uses the test app reads them. Tested on a "
            "minimal app, and on the real app's 429."
        ),
        covered_in=(
            "tests/unit/api/middleware/test_security_headers.py",
            "tests/integration/api/test_default_rate_limits.py",
        ),
    ),
    BodySizeLimitMiddleware: DeliberateDifference(
        reason=(
            "Guards the request size, which no integration request approaches. Tested on the "
            "real app and on minimal apps."
        ),
        covered_in=("tests/unit/api/middleware/test_body_size.py",),
    ),
    OriginLockMiddleware: DeliberateDifference(
        reason=(
            "Added only when settings.is_deploy, which no integration build is. Tested on the "
            "real app under the deployed profiles."
        ),
        covered_in=("tests/unit/api/middleware/test_origin_lock.py",),
        deployed_only=True,
    ),
    CORSMiddleware: DeliberateDifference(
        reason=(
            "Cross-origin headers and preflight; the test client sends no Origin. Tested on the "
            "real app: the exposed and allowed headers, a refusal that keeps the CORS headers, "
            "and the preflight."
        ),
        covered_in=(
            "tests/unit/api/test_main.py",
            "tests/unit/api/middleware/test_origin_lock.py",
            "tests/integration/api/middleware/test_request_logging_wiring.py",
        ),
    ),
}


def _is_repository_file(path: str) -> bool:
    """Tell whether a covering path names an existing file of this repository.

    :param path: The path as an entry names it.
    :return: True for a relative path with no ``..`` step that names an existing file.
    """
    relative = Path(path)
    if relative.is_absolute() or ".." in relative.parts:
        return False
    return (_REPOSITORY_ROOT / relative).is_file()


def _middleware_classes(app: FastAPI) -> set[type]:
    """List the middleware classes an app was built with.

    :param app: The application to inspect.
    :return: The class of each entry of ``app.user_middleware``.
    """
    # ``cls`` is typed as a factory, but the entries are the classes handed to add_middleware.
    return {cast(type, middleware.cls) for middleware in app.user_middleware}


def _describe(handler: object) -> str:
    """Name a handler for a failure message.

    :param handler: A handler callable (or ``None`` for a missing one).
    :return: ``module.qualname`` of the handler.
    """
    return f"{getattr(handler, '__module__', '?')}.{getattr(handler, '__qualname__', handler)}"


def test_test_app_registers_the_exception_handlers_of_the_real_app(assistant_settings):
    """
    GIVEN the real app and the integration test app, both built with the assistant on
    WHEN their exception handlers are compared key by key
    THEN both have the same exception classes, each mapped to the very same handler
    """
    # GIVEN
    real = real_app().exception_handlers
    test_app = create_test_app().exception_handlers

    # WHEN
    keys = set(real) | set(test_app)
    different = sorted(
        (key for key in keys if real.get(key) is not test_app.get(key)), key=lambda k: k.__name__
    )

    # THEN
    assert any(
        getattr(key, "__module__", "").startswith("api.assistant") for key in real | test_app
    ), "no assistant exception handler in either app: the comparison ran with the flag off"
    assert not different, "exception handlers differ between the real app and the test app: " + (
        "; ".join(
            f"{key.__name__}: real={_describe(real.get(key))}, "
            f"test app={_describe(test_app.get(key))}"
            for key in different
        )
        + ". Register the real handler in create_test_app() in tests/integration/api/conftest.py."
    )


class TestMiddleware:
    """The test app carries the real app's set of middleware classes, bar the listed ones.

    Only the set of classes is compared, not their order or options.
    """

    def test_test_app_has_no_middleware_the_real_app_lacks(self, assistant_settings):
        """
        GIVEN the real app and the integration test app
        WHEN their middleware classes are compared
        THEN the test app has nothing the real app lacks
        """
        # WHEN
        extra = _middleware_classes(create_test_app()) - _middleware_classes(real_app())

        # THEN
        assert not extra, (
            f"middleware only in the test app: {sorted(cls.__name__ for cls in extra)}. "
            "A request the integration tier makes would pass through code the service never runs."
        )

    def test_every_middleware_missing_from_the_test_app_is_listed_with_a_reason(
        self, assistant_settings
    ):
        """
        GIVEN the real app, built as a laptop and as a deploy builds it, and the test app
        WHEN the middleware only the real app has is listed
        THEN each of them is a key of DELIBERATE_MIDDLEWARE_DIFFERENCES
        """
        # WHEN
        real = _middleware_classes(real_app()) | _middleware_classes(deployed_real_app())
        missing = real - _middleware_classes(create_test_app())
        unexplained = missing - DELIBERATE_MIDDLEWARE_DIFFERENCES.keys()

        # THEN
        assert not unexplained, (
            f"middleware only in the real app, without a reason: "
            f"{sorted(cls.__name__ for cls in unexplained)}. Add it to create_test_app() or "
            "to DELIBERATE_MIDDLEWARE_DIFFERENCES as a DeliberateDifference with the reason, the "
            "covering test files and deployed_only=True if only a deployed service adds it."
        )

    def test_a_listed_difference_is_still_a_difference(self, assistant_settings):
        """
        GIVEN the middleware the test app deliberately leaves out
        WHEN the middleware of the test app is read
        THEN none of them is there, so no reason in the table is stale
        """
        # WHEN
        stale = _middleware_classes(create_test_app()) & DELIBERATE_MIDDLEWARE_DIFFERENCES.keys()

        # THEN
        assert not stale, (
            f"in DELIBERATE_MIDDLEWARE_DIFFERENCES but now in the test app: "
            f"{sorted(cls.__name__ for cls in stale)}. Remove the entry."
        )

    def test_a_listed_difference_is_still_in_the_real_app(self, assistant_settings) -> None:
        """
        GIVEN the middleware the test app deliberately leaves out
        WHEN the real app is built as the entry says, as a deploy or as a laptop builds it
        THEN each class is in that build, and a deploy-only one is in no other,
            so no entry outlives the middleware or the condition it describes
        """
        # GIVEN
        laptop = _middleware_classes(real_app())
        deployed = _middleware_classes(deployed_real_app())

        # WHEN
        gone = [
            cls.__name__
            for cls, entry in DELIBERATE_MIDDLEWARE_DIFFERENCES.items()
            if cls not in (deployed if entry.deployed_only else laptop)
        ]
        not_deploy_only = [
            cls.__name__
            for cls, entry in DELIBERATE_MIDDLEWARE_DIFFERENCES.items()
            if entry.deployed_only and cls in laptop
        ]

        # THEN
        assert not gone, (
            f"in DELIBERATE_MIDDLEWARE_DIFFERENCES but no longer in the real app: {sorted(gone)}. "
            "Remove the entry, or check deployed_only against api/main.py::create_app()."
        )
        assert not not_deploy_only, (
            f"marked deployed_only but in the real app a laptop builds: {sorted(not_deploy_only)}. "
            "Clear deployed_only and correct the reason."
        )

    def test_every_covering_file_an_entry_names_exists(self) -> None:
        """
        GIVEN the middleware the test app deliberately leaves out
        WHEN the test files each entry names as covering it are looked up
        THEN every entry names at least one, and each is a file inside the repository
        """
        # WHEN
        uncovered = sorted(
            cls.__name__
            for cls, entry in DELIBERATE_MIDDLEWARE_DIFFERENCES.items()
            if not entry.covered_in
        )
        absent = sorted(
            f"{cls.__name__}: {path}"
            for cls, entry in DELIBERATE_MIDDLEWARE_DIFFERENCES.items()
            for path in entry.covered_in
            if not _is_repository_file(path)
        )

        # THEN
        assert not uncovered, f"entries that name no covering test file: {uncovered}"
        assert not absent, (
            f"covering test files that do not exist: {absent}. Name the file that now tests "
            "the behaviour, as a path from the repository root."
        )

    @pytest.mark.parametrize(
        ("path", "accepted"),
        [
            ("tests/unit/api/middleware/test_body_size.py", True),
            ("tests/unit/api/middleware/test_no_such_file.py", False),
            ("tests/unit/api/middleware", False),
            ("tests/../tests/unit/api/middleware/test_body_size.py", False),
            (str(Path(__file__).resolve()), False),
        ],
        ids=["file", "missing", "directory", "parent-step", "absolute"],
    )
    def test_a_covering_path_counts_only_as_a_file_inside_the_repository(
        self, path: str, accepted: bool
    ) -> None:
        """
        GIVEN a covering path as an entry would name it
        WHEN it is checked
        THEN only a relative path to an existing file, with no step up, is accepted
        """
        assert _is_repository_file(path) is accepted


def test_test_app_leaves_out_the_default_limits_the_real_app_enforces(assistant_settings):
    """
    GIVEN the real app and the integration test app
    WHEN their app-level dependencies are read
    THEN the real app counts the default limits and the test app does not, on purpose:
        the default limits are tested on the real app in test_default_rate_limits.py
    """
    # WHEN
    real = [dependency.dependency for dependency in real_app().router.dependencies]
    test_app = [dependency.dependency for dependency in create_test_app().router.dependencies]

    # THEN
    assert enforce_default_limits in real, "the real app no longer enforces the default limits"
    gained = [_describe(dependency) for dependency in test_app]
    assert test_app == [], (
        f"the test app gained app-level dependencies: {gained}. "
        "Compare them with api/main.py::create_app() and update this test."
    )


def test_rate_limited_request_gets_the_429_of_the_real_handler(client: TestClient) -> None:
    """
    GIVEN a route limited to LIMIT_PWD_RESET and the limiter switched on
    WHEN the route is called once more than the limit allows
    THEN the last answer is 429 with an integer Retry-After within the window,
        and the rate_limit_exceeded record the real handler writes is logged
    """
    # GIVEN
    allowed = int(LIMIT_PWD_RESET.split("/")[0])
    window_seconds = 60
    body = {"email": "nobody@example.com"}

    # WHEN
    with captured_log_records("api.ratelimit") as records, patch.object(limiter, "enabled", True):
        limiter.reset()
        try:
            answers = [
                client.post("/api/v1/auth/forgot-password", json=body) for _ in range(allowed + 1)
            ]
        finally:
            limiter.reset()

    # THEN
    assert [answer.status_code for answer in answers] == [202] * allowed + [429]
    retry_after = answers[-1].headers["Retry-After"]
    assert retry_after.isdigit()
    assert 1 <= int(retry_after) <= window_seconds
    events = [getattr(record, "event", None) for record in records]
    assert events == ["rate_limit_exceeded"]

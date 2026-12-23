"""The OpenAPI document declares the refusals the routes can give.

``tests/integration`` checks the answers the tests get against the document
(``tests/api_answer_guard.py``). Here the document is compared with what is knowable without a
request: the tables of the exception handlers, the dependency tree of each route and the
middleware.
"""

from collections.abc import Iterator
from functools import lru_cache
from typing import Any

import pytest
from fastapi.routing import APIRoute

from api.dependencies import ADMIN_REFUSALS, MEMBER_REFUSALS
from api.exceptions import UserExistsError
from api.middleware.csrf import _csrf_exempt
from api.middleware.exception_handlers import ERROR_CODES, EXCEPTION_MAP
from api.openapi_responses import (
    BODY_TOO_LARGE,
    CSRF_REFUSED,
    ORIGIN_REFUSED,
    UNREADABLE_BODY,
    refusal_of,
)
from api.services.email.exceptions import EmailError, EmailSendError
from api.services.storage.exceptions import (
    StorageConfigurationError,
    StorageDeleteError,
    StorageError,
)
from tests import api_answer_guard
from tests.unit.api.route_table import (
    api_routes,
    declares_authentication,
    project_access_levels,
    real_app,
)

# Exceptions with a status of their own that no route lets out, each with the reason.
NEVER_SENT: dict[type, str] = {
    UserExistsError: "Registration catches it and answers 202, so the address stays private.",
    StorageError: "The photo proxy, the only reader, catches it and answers 404.",
    StorageConfigurationError: "The storage dependency catches it and hands the route no storage.",
    StorageDeleteError: "Every route that deletes a photo suppresses it.",
    EmailError: "Only its subclass is raised.",
    EmailSendError: "Every route that sends mail logs it and answers as if it had been sent.",
}

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@lru_cache(maxsize=1)
def _document() -> dict[str, Any]:
    return api_answer_guard.document_of(real_app())


def _operations() -> list[tuple[str, str, APIRoute]]:
    return [(method, route.path, route) for route in api_routes() for method in route.methods]


def _responses(method: str, path: str) -> dict[str, Any]:
    return _document()["paths"][path][method.lower()]["responses"]


def _declares(method: str, path: str, status: int, text: str) -> bool:
    return text in _responses(method, path).get(str(status), {}).get("description", "")


def _descriptions(status: int) -> str:
    return "\n".join(
        operation["responses"].get(str(status), {}).get("description", "")
        for operations in _document()["paths"].values()
        for operation in operations.values()
    )


@pytest.mark.parametrize("exception", list(EXCEPTION_MAP), ids=lambda e: e.__name__)
def test_every_mapped_exception_is_declared_unless_no_route_sends_it(exception):
    """
    GIVEN an exception the handlers map to a status
    WHEN the document is searched for that status
    THEN an operation describes its answer, or it is listed as never sent and none does
    """
    refusal = refusal_of(exception)

    assert (refusal.detail in _descriptions(refusal.status)) is (exception not in NEVER_SENT)


@pytest.mark.parametrize("exception", list(ERROR_CODES), ids=lambda e: e.__name__)
def test_every_error_code_is_declared_by_an_operation(exception):
    """
    GIVEN an exception whose answer carries a code
    WHEN the document is searched
    THEN an operation names the code under the status of the exception
    """
    status = refusal_of(exception).status

    assert f"(code: {ERROR_CODES[exception]})" in _descriptions(status)


def _refusals_the_tree_gives(route: APIRoute) -> Iterator[tuple[int, str]]:
    """List the refusals the dependencies of a route can give, as ``(status, detail)``."""
    levels = project_access_levels(route)
    if "admin" in levels:
        yield from ((r.status, r.detail) for r in ADMIN_REFUSALS)
    elif "member" in levels:
        yield from ((r.status, r.detail) for r in MEMBER_REFUSALS)
    elif declares_authentication(route):
        yield from ((r.status, r.detail) for r in MEMBER_REFUSALS if r.status == 401)


@pytest.mark.parametrize(
    ("method", "path", "route"), _operations(), ids=lambda value: str(getattr(value, "name", value))
)
def test_an_operation_declares_the_refusals_of_its_dependencies_and_middleware(method, path, route):
    """
    GIVEN an operation of the API
    WHEN its dependency tree, method and body are read
    THEN it declares the refusals of its authentication and project access, of the CSRF check
        on an unsafe method, of an unreadable body, and of the middleware in front of it
    """
    expected = list(_refusals_the_tree_gives(route))
    expected += [(r.status, r.detail) for r in (BODY_TOO_LARGE, ORIGIN_REFUSED)]
    if method not in _SAFE_METHODS and not _csrf_exempt(path):
        expected.append((CSRF_REFUSED.status, CSRF_REFUSED.detail))
    if "requestBody" in _document()["paths"][path][method.lower()]:
        expected.append((UNREADABLE_BODY.status, UNREADABLE_BODY.detail))

    missing = [(status, detail) for status, detail in expected
               if not _declares(method, path, status, detail)]  # fmt: skip

    assert not missing
    schema = _responses(method, path).get("429", {}).get("content", {})
    # The health probe is exempt from the limiter.
    assert ("RateLimitResponse" in str(schema)) is (path != "/api/v1/health")


def _references(node: object) -> Iterator[str]:
    if isinstance(node, dict):
        if "$ref" in node:
            yield node["$ref"]
        for value in node.values():
            yield from _references(value)
    elif isinstance(node, list):
        for value in node:
            yield from _references(value)


def test_every_reference_of_the_document_resolves():
    """
    GIVEN the document
    WHEN every $ref in it is followed
    THEN each names a component schema it holds
    """
    schemas = _document()["components"]["schemas"]
    references = set(_references(_document()))

    unresolved = [
        ref for ref in references if ref.removeprefix("#/components/schemas/") not in schemas
    ]

    assert references
    assert unresolved == []

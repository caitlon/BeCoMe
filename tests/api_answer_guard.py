"""Check that the OpenAPI document declares every answer a test client gets from the app.

The observer reads the answers themselves, as ``tests/log_field_guard.py`` reads the records:
which routes can raise what is not visible in the source of one route, and an answer nobody
declared is what a scanner, or a client, meets first. For each answer of an app route, the
status must be declared for that operation, the content type must be declared for that status,
and the body of a refusal must have a declared shape.

Out of scope: a 500, which is a fault; a 405 and a path no route matches, which belong to no
operation; 499, which is logged for a client that has gone away and reaches nobody; and routes
a test builds itself, told apart by the module of the endpoint.
"""

import functools
import json
import weakref
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel, ConfigDict, ValidationError
from starlette import testclient

OUT_OF_SCOPE_STATUSES = frozenset({405, 499, 500})
_ROUTE_MODULE_PREFIX = "api.routes."
_INSTALLED_MARK = "_become_answer_guard"

# One line for each undeclared answer that no test has reported yet.
violations: list[str] = []
_documents: "weakref.WeakKeyDictionary[FastAPI, dict[str, Any]]" = weakref.WeakKeyDictionary()


class _Item(BaseModel):
    loc: list[str | int]
    msg: str
    type: str


class _ValidationList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    detail: list[_Item]


def document_of(app: FastAPI) -> dict[str, Any]:
    """Return the OpenAPI document of an app, built once and not cached on the app."""
    if app not in _documents:
        _documents[app] = get_openapi(title="t", version="1", routes=app.routes)
    return _documents[app]


def _operation(app: FastAPI, method: str, path: str) -> tuple[str, dict[str, Any]] | None:
    """Return the path template and document entry of the app route that serves a request."""
    from tests.unit.api.route_table import iter_api_routes

    for route in iter_api_routes(app.routes):
        if method in route.methods and route.path_regex.match(path):
            if not route.endpoint.__module__.startswith(_ROUTE_MODULE_PREFIX):
                return None
            entry = document_of(app)["paths"].get(route.path_format, {}).get(method.lower())
            return (route.path, entry) if entry is not None else None
    return None


def _body_problem(content: bytes, schema: dict[str, Any]) -> str | None:
    """Say why the body of a refusal has none of the declared shapes, or return None."""
    from api.schemas.errors import ErrorResponse, RateLimitResponse

    shapes: dict[str, type[BaseModel]] = {
        "ErrorResponse": ErrorResponse,
        "RateLimitResponse": RateLimitResponse,
        "HTTPValidationError": _ValidationList,
    }
    names = [b.get("$ref", "").rsplit("/", 1)[-1] for b in schema.get("anyOf", [schema])]
    if unknown := [name for name in names if name not in shapes]:
        return f"the declared schema is no error shape: {unknown}"
    try:
        body = json.loads(content)
    except ValueError:
        return "the body is not JSON"
    for name in names:
        try:
            shapes[name].model_validate(body, strict=True)
        except ValidationError:
            continue
        return None
    return f"the body has none of the declared shapes {names}"


def answer_problem(response: httpx.Response, entry: dict[str, Any]) -> str | None:
    """Say what the document leaves out about an answer, or return None.

    :param response: The answer, with its body read.
    :param entry: The operation that gave it.
    """
    status = response.status_code
    declared = entry["responses"].get(str(status))
    if declared is None:
        return "status not declared"
    content = declared.get("content", {})
    media_type = response.headers.get("content-type", "").partition(";")[0].strip()
    # FastAPI sends its JSON content type on an empty 204 as well.
    if not response.content and (status == 204 or not media_type):
        return None
    if media_type not in content:
        return f"content type {media_type!r} not declared, only {sorted(content)}"
    if status >= 400:
        return _body_problem(response.content, content[media_type].get("schema", {}))
    return None


def _check(app: object, request: httpx.Request, response: httpx.Response) -> None:
    if not isinstance(app, FastAPI) or response.status_code in OUT_OF_SCOPE_STATUSES:
        return
    found = _operation(app, request.method, request.url.path)
    if found is None:
        return
    path, entry = found
    if problem := answer_problem(response, entry):
        violations.append(
            f"{request.method} {path} -> {response.status_code}: {problem}; "
            f"body {response.content[:300]!r}"
        )


def install() -> None:
    """Check every answer of every ``TestClient``, for the rest of the process.

    The check sits in the transport, which ``request``, ``stream`` and ``send`` all go through.
    A violation is kept, not raised, so that code under test cannot swallow it.
    """
    transport = testclient._TestClientTransport
    if hasattr(transport, _INSTALLED_MARK):
        return
    handle_request = transport.handle_request

    @functools.wraps(handle_request)
    def checked(self: Any, request: httpx.Request) -> httpx.Response:
        response = handle_request(self, request)
        response.read()
        _check(self.app, request, response)
        return response

    transport.handle_request = checked  # type: ignore[method-assign]
    setattr(transport, _INSTALLED_MARK, True)


def take_violations() -> list[str]:
    """Return the violations recorded since the last call, each once, and forget them."""
    found = list(dict.fromkeys(violations))
    violations.clear()
    return found

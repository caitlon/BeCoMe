"""The refusals of the API, as its OpenAPI document declares them.

A route names what it can answer with ``responses=refusals(...)``. An exception class takes its
status, text and code from the tables of ``api/middleware/exception_handlers.py``. Any other
refusal is a :class:`Refusal`. A 500 is not declared: it is a fault, not an answer.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from functools import reduce
from operator import or_
from typing import Any

from pydantic import BaseModel

from api.exceptions import (
    BeCoMeAPIError,
    InvalidProjectDispositionError,
    ScaleRangeError,
    ValidationError,
    ValuesOutOfRangeError,
)
from api.middleware.body_size import BODY_TOO_LARGE_DETAIL
from api.middleware.csrf import CSRF_REFUSED_DETAIL
from api.middleware.exception_handlers import (
    CSRF_INVALID_CODE,
    DEFAULT_STATUS_CODES,
    ERROR_CODES,
    EXCEPTION_MAP,
    SESSION_STORE_UNAVAILABLE_DETAIL,
)
from api.middleware.origin_lock import ORIGIN_REFUSED_DETAIL
from api.schemas.errors import ErrorResponse, RateLimitResponse

# What the document says of a refusal whose text is the exception's own message.
_VARYING_DETAILS: dict[type[BeCoMeAPIError], str] = {
    ValuesOutOfRangeError: "An opinion value is outside the scale of the project",
    ScaleRangeError: "The minimum of the scale is not below its maximum",
    InvalidProjectDispositionError: "A transfer names no other member as the new admin",
    ValidationError: "The message is longer than the configured limit",
}


@dataclass(frozen=True)
class Refusal:
    """One answer that refuses a request.

    :param status: HTTP status of the answer.
    :param detail: The text it carries, or what the text says when it varies.
    :param code: The ``code`` field, for the refusals that have one.
    :param model: The shape of the body.
    """

    status: int
    detail: str
    code: str | None = None
    model: type[BaseModel] = ErrorResponse


# The middleware refusals: they are built in the middleware, outside the exception handlers.
BODY_TOO_LARGE = Refusal(413, BODY_TOO_LARGE_DETAIL)
ORIGIN_REFUSED = Refusal(403, ORIGIN_REFUSED_DETAIL)
CSRF_REFUSED = Refusal(403, CSRF_REFUSED_DETAIL, CSRF_INVALID_CODE)
# The text is slowapi's and ends with the limit that was passed.
RATE_LIMITED = Refusal(429, "Rate limit exceeded: <limit>", model=RateLimitResponse)
STORE_UNAVAILABLE = Refusal(503, SESSION_STORE_UNAVAILABLE_DETAIL)
# FastAPI and Starlette answer this themselves when a body cannot be read as what it says it is.
# A form parser names its own reason instead.
UNREADABLE_BODY = Refusal(400, "There was an error parsing the body")


def refusal_of(exception: type[BeCoMeAPIError]) -> Refusal:
    """Say how ``become_api_error_handler`` answers an exception class.

    :raises KeyError: If the answer is the exception's own message and no text is written for it.
    """
    if exception in EXCEPTION_MAP:
        status, detail = EXCEPTION_MAP[exception]
    else:
        status = next(
            code for base, code in DEFAULT_STATUS_CODES.items() if issubclass(exception, base)
        )
        detail = None
    return Refusal(status, detail or _VARYING_DETAILS[exception], ERROR_CODES.get(exception))


def refusals(*items: Refusal | type[BeCoMeAPIError]) -> dict[int | str, dict[str, Any]]:
    """Build the ``responses=`` of a route, router or application.

    One call names everything: a route's status replaces its router's and its application's,
    so a 403 also names the origin lock's refusal, which every deployed route can answer.

    :param items: Exception classes and :class:`Refusal` values.
    :return: One entry per status, naming every text and code of that status.
    """
    by_status: dict[int, list[Refusal]] = {}
    for item in items:
        refusal = item if isinstance(item, Refusal) else refusal_of(item)
        by_status.setdefault(refusal.status, []).append(refusal)
    if 403 in by_status:
        by_status[403].append(ORIGIN_REFUSED)
    return {status: _response(status, found) for status, found in by_status.items()}


def _response(status: int, found: list[Refusal]) -> dict[str, Any]:
    """Build the response entry of one status from every refusal that has it."""
    lines = (f"{r.detail} (code: {r.code})" if r.code else r.detail for r in found)
    models = list(dict.fromkeys(r.model for r in found))
    if status == 422:
        # FastAPI leaves its own 422 out of a route that declares one, and a route with
        # parameters or a body still answers the validation list.
        names = ["HTTPValidationError", *(model.__name__ for model in models)]
        schema = {"anyOf": [{"$ref": f"#/components/schemas/{name}"} for name in names]}
        description = "\n\n".join(dict.fromkeys(["Validation Error", *lines]))
        return {"description": description, "content": {"application/json": {"schema": schema}}}
    return {"description": "\n\n".join(dict.fromkeys(lines)), "model": reduce(or_, models)}


def binary_content(media_types: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Declare the ``content`` of an answer that is bytes in one of the media types."""
    return {
        media_type: {"schema": {"type": "string", "format": "binary"}} for media_type in media_types
    }


# What every route of the application can answer, whatever it declares itself.
APP_RESPONSES = refusals(ORIGIN_REFUSED, BODY_TOO_LARGE)

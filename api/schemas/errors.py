"""The bodies of the answers that refuse a request."""

from pydantic import BaseModel, ConfigDict
from pydantic.json_schema import SkipJsonSchema


class ErrorResponse(BaseModel):
    """A refusal: what went wrong, and a stable code where a client has to branch on it."""

    model_config = ConfigDict(extra="forbid")

    detail: str
    # Absent, never null, when the refusal has no code.
    code: str | SkipJsonSchema[None] = None


class RateLimitResponse(BaseModel):
    """The answer of the rate limiter, which has its own shape."""

    model_config = ConfigDict(extra="forbid")

    error: str

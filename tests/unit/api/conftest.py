"""Shared constants, helpers and Redis stub fixtures for API unit tests."""

import os
from collections.abc import Callable, Iterator

import pytest
import redis

# The suite never inherits a developer's local switch from .env or the shell; a test
# that needs the assistant on sets it explicitly with monkeypatch.
os.environ["ASSISTANT_ENABLED"] = "false"

from tests.shared.helpers import (  # noqa: F401
    DEFAULT_TEST_PASSWORD,
    auth_header,
    mock_datetime_offset,
)
from tests.shared.resp_stub import RespStub, resp_stub
from tests.shared.sentry_capture import KeepEnvelopes, app_sentry


@pytest.fixture
def redis_stub() -> Iterator[RespStub]:
    """A loopback server that answers like a read-only replica."""
    with resp_stub() as running:
        yield running


@pytest.fixture
def redis_client(redis_stub: RespStub) -> Iterator[redis.Redis]:
    """A client built the way the application builds it, pointed at the stub."""
    built = redis.from_url(redis_stub.url, socket_connect_timeout=2, socket_timeout=2)
    try:
        yield built
    finally:
        built.close()


@pytest.fixture
def sentry_events() -> Iterator[Callable[[], KeepEnvelopes]]:
    """Start Sentry with the app's own initialisation, sending to a transport that keeps envelopes.

    The SDK, its scopes and its integration registries are left as the test found them.
    """
    with app_sentry() as keep:
        yield lambda: keep

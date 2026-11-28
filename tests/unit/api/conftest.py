"""Shared constants, helpers and Redis stub fixtures for API unit tests."""

import os
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import patch

import pytest
import redis
import sentry_sdk

# The suite never inherits a developer's local switch from .env or the shell; a test
# that needs the assistant on sets it explicitly with monkeypatch.
os.environ["ASSISTANT_ENABLED"] = "false"

from api.config import get_settings
from api.main import _init_sentry
from tests.shared.helpers import (  # noqa: F401
    DEFAULT_TEST_PASSWORD,
    auth_header,
    mock_datetime_offset,
)
from tests.shared.resp_stub import RespStub, resp_stub
from tests.shared.sentry_capture import KeepEnvelopes, capturing_transport

_FAKE_DSN = "https://public@o0.ingest.sentry.io/0"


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

    The client is left unset afterwards, as ``capturing_transport`` leaves it.
    """
    real_init = sentry_sdk.init
    settings = get_settings().model_copy(update={"sentry_dsn": _FAKE_DSN})
    with capturing_transport() as keep:

        def init_with_transport(**kwargs: Any) -> None:
            real_init(**kwargs, transport=keep)

        with patch("api.main.sentry_sdk.init", init_with_transport):
            _init_sentry(settings)
        yield lambda: keep

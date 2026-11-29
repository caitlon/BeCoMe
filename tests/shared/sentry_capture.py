"""An in-memory Sentry transport and the set-up that makes a test's ``init`` start fresh."""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import patch

import sentry_sdk
import sentry_sdk.integrations as sentry_integrations
from sentry_sdk.transport import Transport

from api.config import get_settings

# Not a credential: the host is a Sentry ingest name no test reaches, and the key is a placeholder.
FAKE_DSN = "https://public@o0.ingest.sentry.io/0"

# The SDK's identifiers of the integrations ``_init_sentry`` switches off: Redis, and the two
# model integrations that come with the assistant extra.
_DISABLED_INTEGRATIONS = ("redis", "langchain", "openai")


class KeepEnvelopes(Transport):
    """A transport that keeps every envelope instead of sending it."""

    def __init__(self) -> None:
        super().__init__()
        self.envelopes: list[Any] = []

    def capture_envelope(self, envelope: Any) -> None:
        self.envelopes.append(envelope)

    def items(self, item_type: str) -> list[dict[str, Any]]:
        """Return the payloads of every envelope item of one type."""
        return [
            item.payload.json
            for envelope in self.envelopes
            for item in envelope.items
            if item.type == item_type
        ]

    def serialized(self) -> str:
        """Return every envelope payload as one string."""
        return json.dumps(
            [item.payload.json for envelope in self.envelopes for item in envelope.items],
            default=str,
        )


@contextmanager
def capturing_transport() -> Iterator[KeepEnvelopes]:
    """Yield the capturing transport, with the SDK set up as in a fresh process.

    The SDK records set-up integrations per process: an integration set up by an earlier
    ``init`` is kept by a later one, even when that ``init`` lists it in
    ``disabled_integrations``. A deployed process calls ``init`` once; a test worker calls
    it many times. So the entries of the integrations the application switches off (Redis,
    LangChain, OpenAI) are taken out of both registries for the test, which makes ``init``
    decide about them afresh. The test runs in forks of the current and isolation scopes,
    cleared. Afterwards the scopes, the global client and the registry entries of those three
    integrations are as the test found them. The integrations ``init`` sets up (Starlette,
    FastAPI, logging and others) stay in the registries, because their patches cannot be
    undone.
    """
    registries = (
        sentry_integrations._processed_integrations,
        sentry_integrations._installed_integrations,
    )
    earlier = [
        {name for name in _DISABLED_INTEGRATIONS if name in registry} for registry in registries
    ]
    previous_client = sentry_sdk.get_global_scope().client
    for registry in registries:
        registry.difference_update(_DISABLED_INTEGRATIONS)
    keep = KeepEnvelopes()
    try:
        with sentry_sdk.isolation_scope() as isolation:
            isolation.clear()
            sentry_sdk.get_current_scope().clear()
            yield keep
    finally:
        sentry_sdk.get_global_scope().set_client(previous_client)
        for registry, saved in zip(registries, earlier, strict=True):
            registry.difference_update(_DISABLED_INTEGRATIONS)
            registry.update(saved)


@contextmanager
def app_sentry() -> Iterator[KeepEnvelopes]:
    """Start Sentry with ``_init_sentry``, sending to a transport that keeps every envelope.

    Everything ``capturing_transport`` does around the test holds here too. ``_init_sentry``
    runs on the current settings with a fake DSN, so the SDK is configured as in a deployment
    and nothing leaves the process.
    """
    # Imported here: ``api.main`` reads the settings, which a helper import must not need.
    from api.main import _init_sentry

    real_init = sentry_sdk.init
    settings = get_settings().model_copy(update={"sentry_dsn": FAKE_DSN})
    with capturing_transport() as keep:

        def init_with_transport(**kwargs: Any) -> None:
            # Passed together, so a ``transport`` from ``_init_sentry`` raises, not replaces ``keep``.
            real_init(**kwargs, transport=keep)

        with patch("api.main.sentry_sdk.init", init_with_transport):
            _init_sentry(settings)
        yield keep

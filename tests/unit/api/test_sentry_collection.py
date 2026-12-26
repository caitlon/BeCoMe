"""Tests of the two layers that keep request data out of the tracker, one layer at a time.

The layers are the SDK's own ``data_collection`` setting and the two hooks in
``api/observability/sentry_filter.py``. Each test of the first layer replaces both hooks by
functions that pass everything through, so a sentinel that reaches an envelope got past the SDK's
own settings. Each test of the second layer sets the SDK to collect widely and keeps the real hooks,
so a sentinel that reaches an envelope got past the hooks. A control request in each group shows
that the SDK, set to collect widely and with no hook, does send every sentinel, so no check passes
because a request never carried it.
"""

from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from pydantic import BaseModel

from api.observability.sentry_filter import ALLOWED_REQUEST_HEADERS, data_collection
from tests.shared.sentry_capture import FAKE_DSN, KeepEnvelopes, capturing_transport

_ORIGIN = "https://app.example.com"
_BODY_PATH = "/api/v1/test-sentry-body"
_LOCALS_PATH = "/api/v1/test-sentry-locals"

# One sentinel per kind of data the SDK can collect. None is a credential.
_ADDRESS = "198.51.100.23"
_COOKIE = "cookie-sentinel-value"
_QUERY = "query-sentinel-value"
_HEADER = "header-sentinel-value"
_BODY = "body-sentinel-value"
_LOCAL = "local-sentinel-value"

_REQUEST_SENTINELS = {
    "the client address (user_info)": _ADDRESS,
    "a cookie (cookies)": _COOKIE,
    "a query parameter (url_query_params)": _QUERY,
    "a request header outside the allowlist (http_headers)": _HEADER,
    "a request body (http_bodies)": _BODY,
    "a local variable (stack_frame_variables)": _LOCAL,
}


class _Body(BaseModel):
    """The body of the test route that fails after FastAPI has parsed it."""

    field: str


@pytest.fixture
def transport() -> Iterator[KeepEnvelopes]:
    """The capturing transport, with the SDK set up as in a fresh process."""
    with capturing_transport() as keep:
        yield keep


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Iterator[None]:
    from api.config import get_settings

    yield
    get_settings.cache_clear()


def _pass_through(item: Any, hint: Any) -> Any:
    return item


def _start_app(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    keep: KeepEnvelopes,
    *,
    collect: Mapping[str, Any] | None = None,
    init_overrides: Mapping[str, Any] | None = None,
    filter_hooks: bool = False,
) -> TestClient:
    """Build the real app with Sentry on, sending to ``keep``.

    Every request is sampled. ``collect`` replaces the app's ``data_collection`` option,
    ``init_overrides`` replaces other keyword arguments of ``sentry_sdk.init``, and the two
    filter hooks are replaced by pass-through functions unless ``filter_hooks`` is set.
    """
    from api.config import get_settings
    from api.main import create_app

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("APP_ENV", "dev")
    monkeypatch.setenv("SECRET_KEY", "a-sufficiently-strong-secret-value")
    monkeypatch.setenv("CORS_ORIGINS", f'["{_ORIGIN}"]')
    monkeypatch.setenv("SENTRY_DSN", FAKE_DSN)
    get_settings.cache_clear()
    if not filter_hooks:
        monkeypatch.setattr("api.main.filter_event", _pass_through)
        monkeypatch.setattr("api.main.scrub_span", _pass_through)
    if collect is not None:
        monkeypatch.setattr("api.main.data_collection", lambda: dict(collect))
    real_init = sentry_sdk.init

    def init_with_transport(**kwargs: Any) -> None:
        kwargs.update(init_overrides or {})
        kwargs.update(transport=keep, traces_sample_rate=1.0)
        real_init(**kwargs)

    monkeypatch.setattr("api.main.sentry_sdk.init", init_with_transport)
    app = create_app()

    @app.post(_BODY_PATH)
    def _fails_after_the_body(body: _Body) -> None:
        raise RuntimeError("the route failed")

    @app.get(_LOCALS_PATH)
    def _fails_with_a_local() -> None:
        sentinel = _LOCAL  # noqa: F841 - the SDK reads frame locals
        raise RuntimeError("the route failed")

    return TestClient(app, raise_server_exceptions=False)


def _send_requests(client: TestClient) -> None:
    """Send the requests that carry every request sentinel, and flush the SDK."""
    headers = {
        "Origin": _ORIGIN,
        "X-Forwarded-For": _ADDRESS,
        "X-Probe": _HEADER,
        "Cookie": f"theme={_COOKIE}",
    }
    query = f"?probe={_QUERY}"
    client.get(f"/api/v1/health{query}", headers=headers)
    client.get(f"{_LOCALS_PATH}{query}", headers=headers)
    client.post(f"{_BODY_PATH}{query}", json={"field": _BODY}, headers=headers)
    sentry_sdk.flush()


class TestTheSdkSettingsAlone:
    """With no filter hook, the SDK's own settings keep request data out of every envelope."""

    def test_the_sdk_collects_every_sentinel_when_set_to_collect_widely(
        self, monkeypatch, tmp_path, transport
    ):
        """
        GIVEN the real app with Sentry on, no filter hook, the SDK's own defaults for what it
            collects and request bodies allowed
        WHEN requests carry a client address, a cookie, a query parameter, a custom header, a
            body and a local variable
        THEN every sentinel is in the envelopes (so the checks below can fail)
        """
        client = _start_app(
            monkeypatch,
            tmp_path,
            transport,
            collect={},
            init_overrides={"max_request_body_size": "always"},
        )

        _send_requests(client)

        sent = transport.serialized()
        for kind, sentinel in _REQUEST_SENTINELS.items():
            assert sentinel in sent, f"the SDK did not collect {kind}"

    def test_no_sentinel_reaches_an_event_or_a_span(self, monkeypatch, tmp_path, transport):
        """
        GIVEN the real app with Sentry on and no filter hook
        WHEN requests carry a client address, a cookie, a query parameter, a custom header, a
            body and a local variable
        THEN none of them is in any envelope, event or span
        """
        client = _start_app(monkeypatch, tmp_path, transport)

        _send_requests(client)

        assert transport.items("event")
        assert transport.spans()
        sent = transport.serialized()
        for kind, sentinel in _REQUEST_SENTINELS.items():
            assert sentinel not in sent, f"{kind} reached the tracker"


def _post_a_body(client: TestClient) -> None:
    """Post a JSON body to the route that fails after FastAPI has parsed it."""
    client.post(_BODY_PATH, json={"field": _BODY}, headers={"Origin": _ORIGIN})
    sentry_sdk.flush()


class TestRequestBodies:
    """A request body stays out of the envelopes, and each of the two settings keeps it out."""

    def test_the_body_is_sent_when_both_settings_allow_it(self, monkeypatch, tmp_path, transport):
        """
        GIVEN the real app with Sentry on and no filter hook, ``http_bodies`` allowing the body
            of an incoming request and ``max_request_body_size`` set to ``always``
        WHEN a request posts a JSON body to a route that fails after parsing it
        THEN the body is in the envelopes (so the two checks below can fail)
        """
        client = _start_app(
            monkeypatch,
            tmp_path,
            transport,
            collect={**data_collection(), "http_bodies": ["incoming_request"]},
            init_overrides={"max_request_body_size": "always"},
        )

        _post_a_body(client)

        assert _BODY in transport.serialized()

    def test_http_bodies_alone_keeps_the_body_out(self, monkeypatch, tmp_path, transport):
        """
        GIVEN the real app with Sentry on and no filter hook, ``max_request_body_size`` set to
            ``always``, and the app's own ``http_bodies``
        WHEN a request posts a JSON body to a route that fails after parsing it
        THEN the body is in no envelope
        """
        client = _start_app(
            monkeypatch, tmp_path, transport, init_overrides={"max_request_body_size": "always"}
        )

        _post_a_body(client)

        assert transport.items("event")
        assert _BODY not in transport.serialized()

    def test_max_request_body_size_alone_keeps_the_body_out(self, monkeypatch, tmp_path, transport):
        """
        GIVEN the real app with Sentry on and no filter hook, ``http_bodies`` allowing the body
            of an incoming request, and the app's own ``max_request_body_size``
        WHEN a request posts a JSON body to a route that fails after parsing it
        THEN the body is in no envelope
        """
        client = _start_app(
            monkeypatch,
            tmp_path,
            transport,
            collect={**data_collection(), "http_bodies": ["incoming_request"]},
        )

        _post_a_body(client)

        assert transport.items("event")
        assert _BODY not in transport.serialized()


class TestWhatStaysInTheEvent:
    """The settings leave out the user's data and keep what finds the fault."""

    def test_the_event_keeps_the_allowed_headers_and_the_source_of_our_code(
        self, monkeypatch, tmp_path, transport
    ):
        """
        GIVEN the real app with Sentry on and no filter hook
        WHEN a request to a route that fails carries an allowed and a custom header
        THEN the event keeps the allowed header's value and replaces the custom one
        AND the frame of the route carries the source lines around the failing one
        """
        client = _start_app(monkeypatch, tmp_path, transport)

        client.get(_LOCALS_PATH, headers={"Origin": _ORIGIN, "X-Probe": _HEADER})
        sentry_sdk.flush()

        (event,) = transport.items("event")
        headers = event["request"]["headers"]
        assert headers["host"] == "testserver"
        assert headers["x-probe"] == "[Filtered]"
        frames = [
            frame
            for value in event["exception"]["values"]
            for frame in value["stacktrace"]["frames"]
            if frame["function"] == "_fails_with_a_local"
        ]
        assert [len(frame["pre_context"]) for frame in frames] == [5]
        assert "raise RuntimeError" in frames[0]["context_line"]
        assert "vars" not in frames[0]


class TestTheResolvedOptions:
    """The settings that no test can exercise without a model or a GraphQL server."""

    @pytest.mark.usefixtures("sentry_events")
    def test_model_graphql_and_queue_data_are_off(self):
        """
        GIVEN Sentry started by the app's own initialisation
        WHEN the client's resolved ``data_collection`` is read
        THEN prompts and completions, Model Context Protocol data, GraphQL documents and
            variables, and queue messages are all off
        """
        resolved = sentry_sdk.get_client().options["data_collection"]

        assert resolved["gen_ai"] == {"inputs": False, "outputs": False}
        assert resolved["mcp"] == {"inputs": False, "outputs": False}
        assert resolved["graphql"] == {"document": False, "variables": False}
        assert resolved["queues"] is False


# The data the hooks remove from what a widely collecting SDK sends. The user agent is
# collected whatever ``data_collection`` says, so only the hooks keep it out.
_USER_AGENT = "user-agent-sentinel-value"
_HOOK_SENTINELS = {
    "the client address": _ADDRESS,
    "a cookie": _COOKIE,
    "a query parameter": _QUERY,
    "a request header outside the allowlist": _HEADER,
    "a request body": _BODY,
    "the user agent": _USER_AGENT,
}


def _send_requests_the_hooks_filter(client: TestClient) -> None:
    """Send a request that makes a span and one that makes an error event, then flush."""
    headers = {
        "Origin": _ORIGIN,
        "X-Forwarded-For": _ADDRESS,
        "X-Probe": _HEADER,
        "Cookie": f"theme={_COOKIE}",
        "User-Agent": _USER_AGENT,
    }
    client.get(f"/api/v1/health?probe={_QUERY}", headers=headers)
    client.post(f"{_BODY_PATH}?probe={_QUERY}", json={"field": _BODY}, headers=headers)
    sentry_sdk.flush()


def _wide_open(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, keep: KeepEnvelopes, *, filter_hooks: bool
) -> TestClient:
    """Build the app with the SDK set to collect widely, bodies included.

    Frame variables stay off: they hold the whole request, headers included, and no hook looks
    into them, so only the SDK's own setting keeps them out.
    """
    return _start_app(
        monkeypatch,
        tmp_path,
        keep,
        collect={"stack_frame_variables": False},
        init_overrides={"max_request_body_size": "always"},
        filter_hooks=filter_hooks,
    )


class TestTheHooksAlone:
    """With the SDK set to collect widely, the two hooks keep request data out."""

    def test_the_wide_open_sdk_sends_every_sentinel_the_hooks_remove(
        self, monkeypatch, tmp_path, transport
    ):
        """
        GIVEN the real app with Sentry on, no filter hook, and the SDK's own defaults for what
            it collects, but for frame variables
        WHEN a request makes a span and a failing request makes an event, both carrying a
            client address, a cookie, a query parameter, a custom header, a body and a user
            agent
        THEN every sentinel is in the envelopes (so the check below can fail)
        """
        client = _wide_open(monkeypatch, tmp_path, transport, filter_hooks=False)

        _send_requests_the_hooks_filter(client)

        sent = transport.serialized()
        for kind, sentinel in _HOOK_SENTINELS.items():
            assert sentinel in sent, f"the SDK did not collect {kind}"

    def test_no_sentinel_reaches_an_event_or_a_span(self, monkeypatch, tmp_path, transport):
        """
        GIVEN the real app with Sentry on, the real filter hooks, and the SDK's own defaults
            for what it collects, but for frame variables
        WHEN a request makes a span and a failing request makes an event, both carrying a
            client address, a cookie, a query parameter, a custom header, a body and a user
            agent
        THEN none of them is in any envelope
        AND the headers of the span and of the event are all on the allowlist
        AND the address of the span has no query string
        """
        client = _wide_open(monkeypatch, tmp_path, transport, filter_hooks=True)

        _send_requests_the_hooks_filter(client)

        sent = transport.serialized()
        for kind, sentinel in _HOOK_SENTINELS.items():
            assert sentinel not in sent, f"{kind} reached the tracker"
        spans = transport.spans()
        assert spans
        for span in spans:
            attributes = span["attributes"]
            headers = {
                name.removeprefix("http.request.header.")
                for name in attributes
                if name.startswith("http.request.header.")
            }
            assert {"host"} <= headers <= ALLOWED_REQUEST_HEADERS
            assert "?" not in attributes["url.full"]["value"]
        (event,) = transport.items("event")
        assert not {"data", "cookies", "env", "query_string"} & event["request"].keys()
        assert {name.lower() for name in event["request"]["headers"]} <= ALLOWED_REQUEST_HEADERS


class TestTheDataCollectionOption:
    """``data_collection()`` sets every key the SDK knows, and hands out a new dict each time."""

    def test_sets_every_key_the_sdk_resolves(self):
        """
        GIVEN a client built with no ``data_collection``, which resolves the SDK's own defaults
        WHEN its keys are compared with the keys the app's option sets
        THEN they are the same, so a key a later SDK adds is set on purpose, not by default
        """
        client = sentry_sdk.Client(
            dsn=FAKE_DSN,
            transport=KeepEnvelopes(),
            default_integrations=False,
            auto_enabling_integrations=False,
        )

        assert set(data_collection()) == set(client.options["data_collection"])

    def test_the_header_allowlist_is_the_filter_allowlist(self):
        """
        GIVEN the option the app passes
        WHEN its header allowlist is read
        THEN it names exactly the headers of ``ALLOWED_REQUEST_HEADERS``
        """
        request = data_collection()["http_headers"]["request"]

        assert request["mode"] == "allowlist"
        assert request["terms"] == sorted(ALLOWED_REQUEST_HEADERS)

    def test_the_header_allowlist_is_exactly_four_headers(self):
        """
        GIVEN the header allowlist of the filter
        WHEN it is compared with the four headers the product sends on purpose
        THEN it names those four and no other, so widening or narrowing it fails here
        """
        expected = frozenset({"host", "accept", "content-type", "content-length"})

        assert expected == ALLOWED_REQUEST_HEADERS

    def test_returns_a_new_dict_on_each_call(self):
        """
        GIVEN a caller that changes the option it was given
        WHEN the function is called again
        THEN the second option is as it was, and the two share no nested dict
        """
        first = data_collection()
        first["gen_ai"]["inputs"] = True
        first["http_headers"]["request"]["terms"].append("x-probe")

        second = data_collection()

        assert second["gen_ai"] == {"inputs": False, "outputs": False}
        assert "x-probe" not in second["http_headers"]["request"]["terms"]

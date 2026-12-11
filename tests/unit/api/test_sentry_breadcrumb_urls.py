"""Tests of the address an outgoing request leaves in a breadcrumb, through the envelopes.

The SDK records every outgoing request of the httpx and standard-library integrations as a
breadcrumb that holds its address. It appends the fragment to that address whatever the
``data_collection`` option says, and it keeps the query when ``url_query_params`` allows it. The
filter in ``api/sentry_filter.py`` cuts both, and the credentials of the address. Each test
starts Sentry with the app's own initialisation, hooks included, makes a request to a stub and
reads what reaches the transport. The requests go to a stub on loopback, or to httpx's own
mock transport, so nothing leaves the process.
"""

import http.client
import http.server
import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import patch

import httpx
import httpx2
import pytest
import sentry_sdk

from api.config import get_settings
from api.logging_config import _EXTERNAL_LOG_LEVELS, setup_logging
from api.sentry_filter import data_collection
from tests.shared.sentry_capture import KeepEnvelopes, app_sentry

# Obviously fake values that stand where a fragment, a query value and a password would be.
_FRAGMENT = "fragsentinel"
_QUERY_VALUE = "querysentinel"
_PASSWORD = "pwsentinel"  # pragma: allowlist secret

_PATH = "/probe/path"
# What a request sends after its path: a query with a harmless name, then the fragment.
_TAIL = f"?probe={_QUERY_VALUE}#{_FRAGMENT}"
_HTTPX_HOST = "http://service.example.test"

# A sender takes the stub's port and the tail of the address, and returns the bare address.
Sender = Callable[[int, str], str]
# The loggers whose INFO records carry the full address of a request.
_ADDRESS_LOGGERS = ("httpx", "httpx2", "urllib3")


class _StubHandler(http.server.BaseHTTPRequestHandler):
    """Answer every GET with a short body and keep quiet."""

    def do_GET(self) -> None:
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Write no access log: the base class prints one to stderr."""


@contextmanager
def _loopback_stub() -> Iterator[int]:
    """Serve a stub on ``127.0.0.1`` and yield its port."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def stub_port() -> Iterator[int]:
    """The port of a loopback stub that answers every GET with 200."""
    with _loopback_stub() as port:
        yield port


@pytest.fixture(autouse=True)
def _address_loggers_at_warning() -> Iterator[None]:
    """Keep the HTTP clients from logging each request at INFO, as the app's logging set-up does.

    The application sets these loggers to WARNING. An INFO record of one would become a
    breadcrumb of its own that holds the address, which the filter of the address breadcrumb
    does not cover and which the tests of that filter do not look at.
    """
    loggers = [logging.getLogger(name) for name in _ADDRESS_LOGGERS]
    previous = [logger.level for logger in loggers]
    for logger in loggers:
        logger.setLevel(logging.WARNING)
    try:
        yield
    finally:
        for logger, level in zip(loggers, previous, strict=True):
            logger.setLevel(level)


@pytest.fixture
def _loggers_as_found() -> Iterator[None]:
    """Leave the loggers ``setup_logging`` configures as the test found them."""
    names = ("api", *_EXTERNAL_LOG_LEVELS)
    saved = {
        name: (
            list(logging.getLogger(name).handlers),
            logging.getLogger(name).level,
            logging.getLogger(name).propagate,
        )
        for name in names
    }
    try:
        yield
    finally:
        for name, (handlers, level, propagate) in saved.items():
            logger = logging.getLogger(name)
            logger.handlers[:] = handlers
            logger.setLevel(level)
            logger.propagate = propagate


def _pass_through(item: Any, hint: Any) -> Any:
    return item


def _send_with_httpx(port: int, tail: str) -> str:
    """Send a GET through httpx's mock transport, and return the address without the tail."""
    transport = httpx.MockTransport(lambda request: httpx.Response(200))
    with httpx.Client(transport=transport) as client:
        client.get(f"{_HTTPX_HOST}{_PATH}{tail}")
    return f"{_HTTPX_HOST}{_PATH}"


def _send_with_httpx2(port: int, tail: str) -> str:
    """Send a GET through httpx2's mock transport, and return the address without the tail."""
    transport = httpx2.MockTransport(lambda request: httpx2.Response(200))
    with httpx2.Client(transport=transport) as client:
        client.get(f"{_HTTPX_HOST}{_PATH}{tail}")
    return f"{_HTTPX_HOST}{_PATH}"


def _send_with_http_client(port: int, tail: str) -> str:
    """Send a GET through ``http.client`` to the stub, and return the address without the tail."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", f"{_PATH}{tail}")
        connection.getresponse().read()
    finally:
        connection.close()
    return f"http://127.0.0.1:{port}{_PATH}"


# A sender, and the name of the breadcrumb field that holds the address it writes.
_SENDERS = [
    pytest.param(_send_with_httpx, "url", id="httpx"),
    pytest.param(_send_with_httpx2, "url", id="httpx2"),
    pytest.param(_send_with_http_client, "url.full", id="http-client"),
]


def _event_with_the_request_crumb(keep: KeepEnvelopes) -> dict[str, Any]:
    """Capture a message, flush, and return the one event that reaches the transport."""
    sentry_sdk.capture_message("probe")
    sentry_sdk.flush()
    (event,) = keep.items("event")
    return event


def _request_crumb_data(keep: KeepEnvelopes) -> dict[str, Any]:
    """Return the data of the one breadcrumb that an outgoing request left in the event."""
    event = _event_with_the_request_crumb(keep)
    crumbs = [
        crumb for crumb in event["breadcrumbs"]["values"] if crumb.get("category") == "httplib"
    ]
    assert len(crumbs) == 1
    data: dict[str, Any] = crumbs[0]["data"]
    return data


class TestOutgoingRequestAddress:
    """The breadcrumb of an outgoing request holds the address without query and fragment."""

    def test_an_httpx_request_leaves_its_bare_address(self, stub_port):
        """
        GIVEN Sentry started by the app's own initialisation
        WHEN httpx sends a request whose address has a query and a fragment
        THEN the breadcrumb's ``url`` is the scheme, host and path alone
        AND the breadcrumb has no ``http.query`` or ``http.fragment`` field and keeps its
            method, status code and reason
        AND neither the query value nor the fragment is in any envelope
        """
        with app_sentry() as keep:
            bare = _send_with_httpx(stub_port, _TAIL)

            data = _request_crumb_data(keep)

        assert data["url"] == bare
        assert "http.query" not in data
        assert "http.fragment" not in data
        assert data["http.method"] == "GET"
        assert data["http.response.status_code"] == 200
        assert data["reason"] == "OK"
        assert _QUERY_VALUE not in keep.serialized()
        assert _FRAGMENT not in keep.serialized()

    def test_an_http_client_request_leaves_its_bare_address(self, stub_port):
        """
        GIVEN Sentry started by the app's own initialisation
        WHEN ``http.client`` sends a request whose target has a query and a fragment
        THEN the breadcrumb's ``url.full`` is the scheme, host, port and path alone
        AND the breadcrumb has no ``url.query`` or ``url.fragment`` field and keeps its method
            and status code
        AND neither the query value nor the fragment is in any envelope
        """
        with app_sentry() as keep:
            bare = _send_with_http_client(stub_port, _TAIL)

            data = _request_crumb_data(keep)

        assert data["url.full"] == bare
        assert "url.query" not in data
        assert "url.fragment" not in data
        assert data["http.request.method"] == "GET"
        assert data["http.response.status_code"] == 200
        assert _QUERY_VALUE not in keep.serialized()
        assert _FRAGMENT not in keep.serialized()

    def test_an_httpx2_request_leaves_its_bare_address(self, stub_port):
        """
        GIVEN Sentry started by the app's own initialisation
        WHEN httpx2 sends a request whose address has a query and a fragment
        THEN the breadcrumb's ``url`` is the scheme, host and path alone
        AND the breadcrumb has no ``http.query`` or ``http.fragment`` field and keeps its
            method and status code
        AND neither the query value nor the fragment is in any envelope
        """
        with app_sentry() as keep:
            bare = _send_with_httpx2(stub_port, _TAIL)

            data = _request_crumb_data(keep)

        assert data["url"] == bare
        assert "http.query" not in data
        assert "http.fragment" not in data
        assert data["http.method"] == "GET"
        assert data["http.response.status_code"] == 200
        assert _QUERY_VALUE not in keep.serialized()
        assert _FRAGMENT not in keep.serialized()


class TestClientLogRecords:
    """The log record of an outgoing request is no breadcrumb once ``setup_logging`` has run."""

    @pytest.mark.usefixtures("_loggers_as_found")
    def test_httpx2_logs_no_request_address_after_setup_logging(self, stub_port):
        """
        GIVEN the ``httpx2`` logger at INFO, as a process whose root logger is at INFO leaves it,
            and ``setup_logging`` run on the app's settings
        AND Sentry started by the app's own initialisation
        WHEN httpx2 sends a request whose address has a query and a fragment
        THEN no breadcrumb carries a message that names the host or the path of the address
        AND the request's breadcrumb holds the bare address
        AND neither the query value nor the fragment is in any envelope
        """
        logging.getLogger("httpx2").setLevel(logging.INFO)
        settings = get_settings().model_copy(
            update={
                "log_level": "INFO",
                "log_file": None,
                "betterstack_source_token": None,
                "betterstack_ingesting_host": None,
            }
        )
        setup_logging(settings)
        with app_sentry() as keep:
            bare = _send_with_httpx2(stub_port, _TAIL)

            event = _event_with_the_request_crumb(keep)

        crumbs = event["breadcrumbs"]["values"]
        messages = [str(crumb.get("message", "")) for crumb in crumbs]
        assert not [message for message in messages if "service.example.test" in message]
        assert not [message for message in messages if _PATH in message]
        (request_crumb,) = [crumb for crumb in crumbs if crumb.get("category") == "httplib"]
        assert request_crumb["data"]["url"] == bare
        assert _QUERY_VALUE not in keep.serialized()
        assert _FRAGMENT not in keep.serialized()

    @pytest.mark.parametrize("name", ["urllib3.connectionpool", "urllib3.connection"])
    def test_urllib3_warnings_with_the_request_target_are_no_breadcrumb(self, name):
        """
        GIVEN Sentry started by the app's own initialisation

        These two loggers write the request target, query included, at WARNING
        (``urllib3/connectionpool.py`` retry line, ``urllib3/connection.py`` header-parse
        line), which passes the WARNING pin. The SDK's logging integration ignores both by
        default (``_IGNORED_LOGGERS_EVENTS`` in ``sentry_sdk/integrations/logging.py``), and
        this test notices when that default moves.

        WHEN the logger writes a WARNING record whose message holds a path and a query
        THEN no breadcrumb message holds the path
        AND the query value is in no envelope
        """
        with app_sentry() as keep:
            logging.getLogger(name).warning(
                "Retrying after connection broken: %s", f"{_PATH}?probe={_QUERY_VALUE}"
            )

            event = _event_with_the_request_crumb(keep)

        crumbs = event.get("breadcrumbs", {}).get("values", [])
        assert not [crumb for crumb in crumbs if _PATH in str(crumb.get("message", ""))]
        assert _QUERY_VALUE not in keep.serialized()


class TestQueryTheSdkAllows:
    """The query stays out of the breadcrumb when ``url_query_params`` lets the SDK keep it."""

    @staticmethod
    def _collecting_queries() -> dict[str, Any]:
        """Return the app's ``data_collection`` with every query parameter allowed."""
        return {**data_collection(), "url_query_params": {"mode": "denylist"}}

    @pytest.mark.parametrize(("send", "key"), _SENDERS)
    def test_the_sdk_alone_sends_the_query_when_it_is_allowed(
        self, send: Sender, key: str, stub_port: int
    ) -> None:
        """
        GIVEN the app's initialisation with ``url_query_params`` allowing every parameter and
            both filter hooks replaced by pass-through functions
        WHEN a request goes out to an address with a query
        THEN the breadcrumb holds the query value (so the check below can fail)
        """
        with (
            patch("api.main.data_collection", self._collecting_queries),
            patch("api.main.scrub_request_data", _pass_through),
            patch("api.main.scrub_span", _pass_through),
            app_sentry() as keep,
        ):
            send(stub_port, _TAIL)

            data = _request_crumb_data(keep)

        assert _QUERY_VALUE in data[key]
        assert _QUERY_VALUE in keep.serialized()

    @pytest.mark.parametrize(("send", "key"), _SENDERS)
    def test_the_hook_cuts_the_query_the_sdk_allows(
        self, send: Sender, key: str, stub_port: int
    ) -> None:
        """
        GIVEN the app's initialisation, hooks included, with ``url_query_params`` allowing
            every parameter
        WHEN a request goes out to an address with a query and a fragment
        THEN the breadcrumb's address is the bare one
        AND neither the query value nor the fragment is in any envelope
        """
        with (
            patch("api.main.data_collection", self._collecting_queries),
            app_sentry() as keep,
        ):
            bare = send(stub_port, _TAIL)

            data = _request_crumb_data(keep)

        assert data[key] == bare
        assert _QUERY_VALUE not in keep.serialized()
        assert _FRAGMENT not in keep.serialized()


class TestCredentialsInTheAddress:
    """An address with credentials leaves no credentials in the breadcrumb."""

    def test_an_address_with_credentials_is_dropped(self, stub_port):
        """
        GIVEN Sentry started by the app's own initialisation
        WHEN ``http.client`` sends a request whose absolute-form target holds a user and a
            password
        THEN the breadcrumb has neither ``url`` nor ``url.full``, because the SDK masks the
            credentials in a way the filter cannot parse and drops the address then (an IPv6
            literal host is the exception: its masked form parses, and the address is kept
            without the credentials)
        AND the password is in no envelope
        """
        target = f"http://user:{_PASSWORD}@127.0.0.1:{stub_port}{_PATH}"
        with app_sentry() as keep:
            connection = http.client.HTTPConnection("127.0.0.1", stub_port, timeout=5)
            try:
                connection.request("GET", target)
                connection.getresponse().read()
            finally:
                connection.close()

            data = _request_crumb_data(keep)

        assert "url" not in data
        assert "url.full" not in data
        assert data["http.response.status_code"] == 200
        assert _PASSWORD not in keep.serialized()

"""What the Sentry SDK may collect, and the filters for what it collects anyway.

Two layers keep request data out of the error tracker. :func:`data_collection` is the SDK's own
setting for what it collects at all, and every key in it is set on purpose, because the SDK's
defaults collect widely. Two hooks apply the exact allowlist again on what the SDK produced:
:func:`filter_event` for error events and :func:`scrub_span` for spans, so a setting that
is dropped or a SDK default that moves does not let request data through unnoticed.

A log record of a library keeps the words of its author and loses the values put into them
(:mod:`api.foreign_records`): :func:`filter_event` does that for the event of such a record and
:func:`filter_breadcrumb` for its breadcrumb.

Only the request data listed here reaches the error tracker. Log records the SDK turns into
breadcrumbs or event extras lose their ``ip`` field, which the access, auth, CSRF and
rate-limit records carry. The breadcrumb of an outgoing request keeps its address without
credentials, query and fragment, and loses its query and fragment fields. The message of every
exception in an event is dropped, because the message of any exception can hold what a user
wrote or what a row held; ``type``, ``module`` and the frames stay. Two kinds of message are
kept: the text of a database error, cut to its first line at the first quote mark, because
PostgreSQL's own message can quote row values, and the first line of the message of a class
that marks itself with :func:`api.db.error_text.keeps_its_message`. A failed database
connection also gets the tag ``db.connection_failure``, a fixed reason label, and none of its
names.
"""

import multiprocessing
from typing import TYPE_CHECKING
from urllib.parse import urlsplit, urlunsplit

from api.db.error_text import (
    connection_failure_label,
    database_error_chain,
    exception_chain,
    is_database_module,
    kept_message,
    safe_error_text,
    safe_message_text,
)
from api.error_hooks import LifespanFailedError
from api.foreign_records import message_template, reduce_foreign_record

if TYPE_CHECKING:
    from logging import LogRecord

    from sentry_sdk._types import (
        Breadcrumb,
        BreadcrumbHint,
        DataCollectionUserOptions,
        Event,
        Hint,
        SpanJSON,
    )

# Compared in lower case. Any other header can carry credentials, client addresses or tokens.
ALLOWED_REQUEST_HEADERS = frozenset({"host", "accept", "content-type", "content-length"})

# Request fields the tracker never receives: cookies, the parsed or raw body, the server
# environment (which holds the client address) and the query string.
_DROPPED_REQUEST_KEYS = ("cookies", "data", "env", "query_string")

# Field of a log record's ``extra`` that holds the client address. The SDK copies the
# extra fields of a log record into breadcrumb data and into the extra of an error event.
_LOG_ADDRESS_FIELD = "ip"

# Breadcrumb data that holds the address of an outgoing request: ``url`` in the crumbs of the
# httpx and httpx2 integrations, ``url.full`` in those of the stdlib and boto3 ones. The SDK
# appends the fragment to it whatever ``data_collection`` says, so the credentials, the query
# and the fragment are cut off here.
_BREADCRUMB_URL_KEYS = ("url", "url.full")
# Breadcrumb data that holds the query or the fragment of that address, in either family.
_DROPPED_BREADCRUMB_KEYS = ("http.query", "http.fragment", "url.query", "url.fragment")

# Event tag that holds the reason label of a failed database connection.
CONNECTION_FAILURE_TAG = "db.connection_failure"

# Span attributes the SDK fills from the request. A request header becomes
# ``http.request.header.<lower-case name>``, with the value in a list.
_SPAN_HEADER_PREFIX = "http.request.header."
# The client, user and query data a span carries however ``data_collection`` is set:
# ``user_agent.original`` and ``url.fragment`` no setting covers, and the others are the
# attributes the settings would otherwise let through.
_DROPPED_SPAN_ATTRIBUTES = frozenset(
    {
        "http.request.body.data",
        "user_agent.original",
        "client.address",
        "http.query",
        "url.query",
        "url.fragment",
    }
)
# ``user.id``, ``user.name``, ``user.email`` and ``user.ip_address``.
_SPAN_USER_PREFIX = "user."
# The address of the request or of an outgoing call; the query and fragment are cut off.
_SPAN_URL_ATTRIBUTE = "url.full"


# The logger uvicorn writes the traceback text of a failed or cancelled lifespan to, the last
# lines of that text, and what uvicorn says after it.
_SERVER_LOGGER = "uvicorn.error"
_STAND_IN_LINE = (
    f"{LifespanFailedError.__module__}.{LifespanFailedError.__qualname__}: "
    f"{LifespanFailedError.MESSAGE}"
)
_CANCELLED_LINE = "asyncio.exceptions.CancelledError"
_SERVER_EXIT_LINES = frozenset(
    {"Application startup failed. Exiting.", "Application shutdown failed. Exiting."}
)


def data_collection() -> "DataCollectionUserOptions":
    """Return the ``data_collection`` option for ``sentry_sdk.init``.

    Every key is set here on purpose: the SDK's defaults collect the user, cookies, all request
    headers but the credential-like ones, query parameters, request bodies, model and GraphQL
    data, database query data and local variables. A new dict is returned on each call, so no
    caller can change what another one passes on.

    The header allowlist is the SDK's own, and it matches a header name as a substring and
    replaces a value that is not allowed with ``[Filtered]`` while it keeps the name. Both
    hooks therefore apply the exact allowlist ``ALLOWED_REQUEST_HEADERS`` again.

    :return: The option, to be passed as ``data_collection``.
    """
    return {
        # No user id, name, e-mail or client address on events, spans or Sentry logs.
        "user_info": False,
        # No cookie names or values.
        "cookies": {"mode": "off"},
        # Only the headers named in ALLOWED_REQUEST_HEADERS.
        "http_headers": {
            "request": {"mode": "allowlist", "terms": sorted(ALLOWED_REQUEST_HEADERS)}
        },
        # No body of an incoming request, an outgoing one or a response.
        "http_bodies": [],
        # No query string, on the request of an event or of a span, or on an outgoing call.
        "url_query_params": {"mode": "off"},
        # No GraphQL document and no variables.
        "graphql": {"document": False, "variables": False},
        # No prompts, no completions.
        "gen_ai": {"inputs": False, "outputs": False},
        # No Model Context Protocol inputs or outputs.
        "mcp": {"inputs": False, "outputs": False},
        # No bound parameters in the breadcrumb of a query.
        "database_query_data": False,
        # No message body or message id of a queue.
        "queues": False,
        # No local variable of a frame: the auth handlers bind the parsed body to a local, so
        # a fault anywhere in a request would otherwise ship its plaintext passwords or a
        # still-valid reset token.
        "stack_frame_variables": False,
        # Source lines around every frame, app and libraries alike, as sentry-sdk 2 sent them.
        "frame_context_lines": 5,
    }


def _drop_log_address(fields: object) -> None:
    """Remove the client address from a mapping of log record fields, if it is one."""
    if isinstance(fields, dict):
        fields.pop(_LOG_ADDRESS_FIELD, None)


def _scrub_breadcrumb_data(data: object) -> None:
    """Reduce the data of one breadcrumb, if it is a mapping.

    Removes the client address of a log record, cuts the credentials, the query and the
    fragment off the address of an outgoing request, and drops the query and fragment fields.
    An address that is no string or cannot be parsed is dropped.
    """
    if not isinstance(data, dict):
        return
    _drop_log_address(data)
    for key in _DROPPED_BREADCRUMB_KEYS:
        data.pop(key, None)
    for key in _BREADCRUMB_URL_KEYS:
        if key in data:
            url = _without_credentials_or_query(data[key])
            if url is None:
                del data[key]
            else:
                data[key] = url


def _scrub_breadcrumbs(breadcrumbs: object) -> None:
    """Reduce the data of every breadcrumb with :func:`_scrub_breadcrumb_data`.

    The SDK stores breadcrumbs as ``{"values": [...]}``; a bare list is handled as well.
    Any other shape is left alone.
    """
    if isinstance(breadcrumbs, dict):
        breadcrumbs = breadcrumbs.get("values")
    if isinstance(breadcrumbs, list):
        for crumb in breadcrumbs:
            if isinstance(crumb, dict):
                _scrub_breadcrumb_data(crumb.get("data"))


def _tag_connection_failure(event: "Event", exc: BaseException) -> None:
    """Tag an event with the reason label when ``exc`` is a failed database connection.

    An exception that is no connect failure, or an event whose tags are no dict, is left alone.
    """
    label = connection_failure_label(exc)
    if label is None:
        return
    tags = event.get("tags")
    if tags is None:
        event["tags"] = {CONNECTION_FAILURE_TAG: label}
    elif isinstance(tags, dict):
        tags[CONNECTION_FAILURE_TAG] = label


def _exception_objects(hint: object) -> tuple[list[BaseException], set[int]]:
    """Return the exceptions behind an event and the ids of those whose text must be reduced.

    :param hint: SDK hint for the event; its ``exc_info`` names the exception.
    :return: Every exception reachable from the hint's exception, and the ids of the database
        errors among them. Both are empty when the hint carries no exception or the chain cannot be
        read.
    """
    exc_info = hint.get("exc_info") if isinstance(hint, dict) else None
    top = exc_info[1] if isinstance(exc_info, tuple) and len(exc_info) == 3 else None
    if not isinstance(top, BaseException):
        return [], set()
    try:
        return exception_chain(top), {id(member) for member in database_error_chain(top)}
    except Exception:
        # No entry is paired, so each stays blank unless it names a database module.
        return [], set()


def _matches(exc: BaseException, entry: dict[str, object]) -> bool:
    """Tell whether an event's exception entry describes ``exc``."""
    kind = type(exc)
    # The SDK leaves the module out for builtin exception types.
    module = None if kind.__module__ == "builtins" else kind.__module__
    return module == entry.get("module") and entry.get("type") in (
        kind.__qualname__,
        kind.__name__,
    )


def _reduce_exception_values(event: "Event", hint: "Hint") -> None:
    """Blank the message of every exception in an event, keeping a reduced database error text.

    The ``value`` of each entry of ``exception.values`` is set to the empty string, which is what
    the SDK sends for an exception raised without a message; ``type`` already names the class. The
    blanking does not depend on pairing an entry with an exception object: it is done first, for
    every entry, and what follows only restores a reduced text. An entry is paired with the
    exception it came from through the hint. A database error gets
    :func:`api.db.error_text.safe_error_text`, and the event gets the tag ``db.connection_failure``
    when that error is a failed connection. An entry paired with an exception of a class marked with
    :func:`api.db.error_text.keeps_its_message` gets the first line of that exception's message. An
    entry that cannot be paired but names a SQLAlchemy or driver module keeps the first line of its
    message cut at the first quote mark, and sets no tag. ``type``, ``module``, ``mechanism`` and
    ``stacktrace`` stay as they are. An event without exception data, or with exception data of an
    unexpected shape, is left alone.

    :param event: The event the SDK is about to send, modified in place.
    :param hint: SDK hint for the event.
    """
    exception = event.get("exception")
    entries = exception.get("values") if isinstance(exception, dict) else None
    if not isinstance(entries, list):
        return
    # The SDK lists the root cause first; the objects are listed from the raised error down.
    listed = [entry for entry in reversed(entries) if isinstance(entry, dict)]
    messages = [entry.get("value") for entry in listed]
    for entry in listed:
        entry["value"] = ""
    candidates, reduce = _exception_objects(hint)
    used: set[int] = set()
    for entry, message in zip(listed, messages, strict=True):
        match = next((c for c in candidates if id(c) not in used and _matches(c, entry)), None)
        if match is not None:
            used.add(id(match))
            if id(match) in reduce:
                entry["value"] = safe_error_text(match)
                _tag_connection_failure(event, match)
            else:
                # The SDK's value would append the notes, so the text is computed here.
                entry["value"] = kept_message(match) or ""
        elif is_database_module(entry.get("module")) and isinstance(message, str):
            entry["value"] = safe_message_text(message)


def scrub_request_data(event: "Event", hint: "Hint") -> "Event":
    """Reduce the request data of an event to what the error tracker may receive.

    Called by :func:`filter_event` for every event it keeps, the logging integration's and the
    SDK's unraisable-exception hook's included (that hook handles unraisable exceptions outside
    the app's lifespan; inside it the app's own hook logs them and the logging integration reports
    them). Keeps the request headers named in ``ALLOWED_REQUEST_HEADERS``, drops cookies, body,
    environment and query string, removes the client address from the user, and removes the ``ip``
    field from the data of log breadcrumbs and from the event extras. In the breadcrumb of an
    outgoing request it cuts the credentials, the query and the fragment off ``url`` and
    ``url.full``, drops such an address when it cannot be parsed, and drops ``http.query``,
    ``http.fragment``, ``url.query`` and ``url.fragment``. It also sets the ``value`` of every
    exception in the event to the empty string, except two kinds. A database error keeps the first
    line of the message cut at the first quote mark, plus the SQLSTATE and the constraint, table and
    column names; the ``DETAIL`` line and the SQL statement are dropped. An exception of a class
    marked with :func:`api.db.error_text.keeps_its_message` keeps the first line of its message. A
    failed connection also sets the tag ``db.connection_failure`` to a fixed reason label. An event
    without a request, or with fields of an unexpected type, is passed through otherwise unchanged,
    so the filter never raises and never drops an event.

    :param event: The event the SDK is about to send, modified in place.
    :param hint: SDK hint for the event; its ``exc_info`` is used to find the database errors and
        the exception of a class marked with :func:`api.db.error_text.keeps_its_message`.
    :return: The same event, with its request data and exception messages reduced.
    """
    request = event.get("request")
    if isinstance(request, dict):
        for key in _DROPPED_REQUEST_KEYS:
            request.pop(key, None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            request["headers"] = {
                name: value
                for name, value in headers.items()
                if isinstance(name, str) and name.lower() in ALLOWED_REQUEST_HEADERS
            }
        elif headers is not None:
            # A shape this filter cannot inspect is not sent.
            del request["headers"]
    user = event.get("user")
    if isinstance(user, dict):
        user.pop("ip_address", None)
    _scrub_breadcrumbs(event.get("breadcrumbs"))
    _drop_log_address(event.get("extra"))
    _reduce_exception_values(event, hint)
    return event


def _repeats_a_reported_failure(hint: "Hint") -> bool:
    """Tell whether an event repeats a failed start or stop that has an event of its own.

    The lifespan logs such a failure with its original exception, and that record is the event
    to keep. Three more would follow it: the SDK's middleware captures the exception raised in
    its place, uvicorn logs that exception's traceback as text, and then a line that it is
    exiting. That line names no failure and always follows a record that does.

    When an exception ends the server, uvicorn logs the traceback of the cancelled lifespan the
    same way. Only a lifespan cancelled while it serves lets the cancellation out: during the
    start and the stop it is logged as the failure. The exception that ended the server is
    captured on its way out of the process, so the cancellation is a repeat too, but not in a
    worker process of a server with several workers: ``multiprocessing`` prints the exception
    there and nothing captures it.

    :param hint: SDK hint for the event.
    :return: ``True`` for one of those events; ``False`` for any other, whatever it holds.
    """
    exc_info = hint.get("exc_info")
    if exc_info and isinstance(exc_info[1], LifespanFailedError):
        return True
    record = hint.get("log_record")
    if record is None or record.name != _SERVER_LOGGER or record.exc_info:
        return False
    text = record.getMessage().rstrip()
    if text in _SERVER_EXIT_LINES:
        return True
    last_line = text.rpartition("\n")[2]
    if last_line == _STAND_IN_LINE:
        return True
    cancelled = last_line.partition(": ")[0] == _CANCELLED_LINE
    return cancelled and multiprocessing.parent_process() is None


def _reduced_record(hint: "Hint | BreadcrumbHint") -> "LogRecord | None":
    """Return the reduced copy of the library record behind an event or a breadcrumb.

    :param hint: SDK hint, which names the record the logging integration read.
    :return: The copy, or ``None`` for a record that is sent as it is and when there is none.
    """
    record = hint.get("log_record")
    if record is None:
        return None
    reduced = reduce_foreign_record(record)
    return None if reduced is record else reduced


def _keep_fields_of(record: "LogRecord", fields: object) -> dict[str, object]:
    """Return the entries of ``fields`` that ``record`` still has as attributes."""
    if not isinstance(fields, dict):
        return {}
    return {name: value for name, value in fields.items() if name in vars(record)}


def filter_breadcrumb(crumb: "Breadcrumb", hint: "BreadcrumbHint") -> "Breadcrumb":
    """Reduce the breadcrumb of a library's log record as the log handlers reduce the record.

    Used as ``before_breadcrumb``, because only here is the record at hand: an event holds the
    finished text of its breadcrumbs.

    :param crumb: The breadcrumb the SDK is about to keep, modified in place.
    :param hint: SDK hint for the breadcrumb.
    :return: The same breadcrumb.
    """
    record = _reduced_record(hint)
    if record is not None:
        crumb["message"] = record.getMessage()
        crumb["data"] = _keep_fields_of(record, crumb.get("data"))
    return crumb


def _reduce_library_event(event: "Event", hint: "Hint") -> None:
    """Reduce the event of a library's log record as the log handlers reduce the record.

    The tracker groups events without a stack trace by ``logentry.message``. So that field is the
    template after the logger's name when there is one: with the line number in it, an update of
    the library would start a new issue, and without the name two libraries could share one.
    """
    record = _reduced_record(hint)
    if record is not None:
        text = record.getMessage()
        template = message_template(hint["log_record"])
        title = text if template is None else f"{record.name}: {template}"
        event["logentry"] = {"message": title, "formatted": text, "params": []}
        event["extra"] = _keep_fields_of(record, event.get("extra"))


def filter_event(event: "Event", hint: "Hint") -> "Event | None":
    """Reduce an event to what the error tracker may receive, or drop a repeat.

    Used as ``before_send``, the hook every event of the SDK passes.

    :param event: The event the SDK is about to send, modified in place.
    :param hint: SDK hint for the event.
    :return: The event, reduced by :func:`scrub_request_data` and, when a library logged it, to
        the library's own words; or ``None`` when it repeats a failed start or stop that is
        already reported.
    """
    if _repeats_a_reported_failure(hint):
        return None
    _reduce_library_event(event, hint)
    return scrub_request_data(event, hint)


def _without_credentials_or_query(url: object) -> str | None:
    """Return a URL without credentials, query string and fragment, or ``None`` when unreadable.

    :param url: The ``url.full`` attribute of a span, or the ``url`` or ``url.full`` field of
        the breadcrumb of an outgoing request.
    :return: The URL without user and password, cut after the path, or ``None`` for a value
        that is no string or no URL.
    """
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
        netloc = parts.netloc
        if "@" in netloc:
            host = parts.hostname or ""
            if ":" in host:
                host = f"[{host}]"
            port = parts.port
            netloc = host if port is None else f"{host}:{port}"
    except ValueError:
        return None
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def _span_attribute_is_dropped(name: object) -> bool:
    """Tell whether a span attribute may not be sent, whatever its value.

    :param name: The name of the attribute.
    :return: ``True`` for a request header outside ``ALLOWED_REQUEST_HEADERS``, for a body,
        client, user or query attribute, and for a name that is no string.
    """
    if not isinstance(name, str):
        return True
    if name.startswith(_SPAN_HEADER_PREFIX):
        return name.removeprefix(_SPAN_HEADER_PREFIX) not in ALLOWED_REQUEST_HEADERS
    return name in _DROPPED_SPAN_ATTRIBUTES or name.startswith(_SPAN_USER_PREFIX)


def scrub_span(span: "SpanJSON", hint: "Hint") -> "SpanJSON":
    """Reduce the attributes of a span to what the error tracker may receive.

    Used as ``before_send_span``. Keeps the ``http.request.header.<name>`` attributes whose name
    is in ``ALLOWED_REQUEST_HEADERS``, drops the request body, the user agent, the client
    address, every ``user.*`` attribute and the query and fragment attributes, and cuts the
    credentials, the query and the fragment off ``url.full``. A ``url.full`` that is no string
    or cannot be parsed is dropped. A span without attributes, or with attributes of an
    unexpected type, is passed through unchanged.

    The function never raises: the SDK sends the original span, with every attribute, when a
    ``before_send_span`` hook raises or returns something without a ``name``, and a span cannot
    be dropped here. So an input of any shape is answered with a span.

    :param span: The span the SDK is about to send, modified in place.
    :param hint: SDK hint for the span; unused.
    :return: The same span, with its attributes reduced.
    """
    attributes = span.get("attributes") if isinstance(span, dict) else None
    if not isinstance(attributes, dict):
        return span
    kept = {
        name: value for name, value in attributes.items() if not _span_attribute_is_dropped(name)
    }
    if _SPAN_URL_ATTRIBUTE in kept:
        url = _without_credentials_or_query(kept[_SPAN_URL_ATTRIBUTE])
        if url is None:
            del kept[_SPAN_URL_ATTRIBUTE]
        else:
            kept[_SPAN_URL_ATTRIBUTE] = url
    span["attributes"] = kept
    return span

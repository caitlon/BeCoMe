"""Filter for the request data attached to error events and sampled transactions.

Only the request data listed here reaches the error tracker. Log records the SDK turns into
breadcrumbs or event extras lose their ``ip`` field, which the access, auth, CSRF and
rate-limit records carry. The message of every exception in an event is dropped, because the
message of any exception can hold what a user wrote or what a row held; ``type``, ``module``
and the frames stay. Two kinds of message are kept: the text of a database error, cut to its
first line at the first quote mark, because PostgreSQL's own message can quote row values, and
the first line of the message of a class that marks itself with
:func:`api.db.error_text.keeps_its_message`. A failed database connection also gets the tag
``db.connection_failure``, a fixed reason label, and none of its names.
"""

from typing import TYPE_CHECKING

from api.db.error_text import (
    connection_failure_label,
    database_error_chain,
    exception_chain,
    is_database_module,
    kept_message,
    safe_error_text,
    safe_message_text,
)

if TYPE_CHECKING:
    from sentry_sdk._types import Event, Hint

# Compared in lower case. Any other header can carry credentials, client addresses or tokens.
ALLOWED_REQUEST_HEADERS = frozenset({"host", "accept", "content-type", "content-length"})

# Request fields the tracker never receives: cookies, the parsed or raw body, the server
# environment (which holds the client address) and the query string.
_DROPPED_REQUEST_KEYS = ("cookies", "data", "env", "query_string")

# Field of a log record's ``extra`` that holds the client address. The SDK copies the
# extra fields of a log record into breadcrumb data and into the extra of an error event.
_LOG_ADDRESS_FIELD = "ip"

# Event tag that holds the reason label of a failed database connection.
CONNECTION_FAILURE_TAG = "db.connection_failure"


def _drop_log_address(fields: object) -> None:
    """Remove the client address from a mapping of log record fields, if it is one."""
    if isinstance(fields, dict):
        fields.pop(_LOG_ADDRESS_FIELD, None)


def _drop_breadcrumb_addresses(breadcrumbs: object) -> None:
    """Remove the client address from the data of every breadcrumb.

    The SDK stores breadcrumbs as ``{"values": [...]}``; a bare list is handled as well.
    Any other shape is left alone.
    """
    if isinstance(breadcrumbs, dict):
        breadcrumbs = breadcrumbs.get("values")
    if isinstance(breadcrumbs, list):
        for crumb in breadcrumbs:
            if isinstance(crumb, dict):
                _drop_log_address(crumb.get("data"))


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

    Used as both ``before_send`` and ``before_send_transaction``. Keeps the request headers
    named in ``ALLOWED_REQUEST_HEADERS``, drops cookies, body, environment and query string,
    removes the client address from the user, and removes the ``ip`` field from the data of log
    breadcrumbs and from the event extras. It also sets the ``value`` of every exception in the
    event to the empty string, except two kinds. A database error keeps the first line of the
    message cut at the first quote mark, plus the SQLSTATE and the constraint, table and column
    names; the ``DETAIL`` line and the SQL statement are dropped. An exception of a class marked
    with :func:`api.db.error_text.keeps_its_message` keeps the first line of its message. A
    failed connection also sets the tag ``db.connection_failure`` to a fixed reason label. An
    event without a request, or with fields of an unexpected type, is passed through otherwise
    unchanged, so the filter never raises and never drops an event.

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
    _drop_breadcrumb_addresses(event.get("breadcrumbs"))
    _drop_log_address(event.get("extra"))
    _reduce_exception_values(event, hint)
    return event

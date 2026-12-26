"""Reduce what a log record of a library says to what the library's author wrote.

The rules for ``api.*`` keep user text out of the application's own log calls. A library follows
none of them: it formats the exception it caught, a request target or the ``repr()`` of a task
into the message, and by the time a handler sees the record that text is finished. So a record of
any logger outside ``api`` keeps its level, its logger, its place in the library and the template
its author wrote, and loses the values that were put into it. A library that nobody has listed is
reduced; :data:`READABLE_LOGGERS` names the exceptions.

The reduction works on the record, not on the formatted line, because a handler writes the extra
fields of a record as well. :func:`reduce_foreign_record` is a filter for a handler, and the Sentry
hooks in :mod:`api.observability.sentry_filter` call it on the record behind an event or a
breadcrumb.
"""

import copy
import logging
from collections.abc import Mapping

_OWN_TREE = "api"

# Loggers of libraries whose records are written as they are, with the reason for each. A child
# of a listed logger is readable too.
READABLE_LOGGERS = {
    "uvicorn.error": (
        "The address and process id of a start, a port in use and a module that cannot be "
        "imported explain a service that never came up. The one text of an exception it writes "
        "is that of the lifespan, which raises an exception with a fixed message. A record about "
        "a client's connection is not readable, because it holds the target of the request."
    ),
    "sqlalchemy.engine": (
        "It writes the SQL echo, which only a debug run on a laptop switches on: a deployed "
        "service refuses to start with debug. The echo holds no bound value."
    ),
}

# The fields the application's own filter adds to a record.
_CONTEXT_FIELDS = frozenset({"request_id", "user_id"})
# What ``logging`` itself puts on every record; anything else came from ``extra`` or a filter.
STANDARD_FIELDS = frozenset(vars(logging.makeLogRecord({})))

_WITHHELD = "Library message withheld"

# Where uvicorn logs about one client's connection.
_SERVER_PROTOCOLS = "/uvicorn/protocols/"


def _is_in(name: str, parent: str) -> bool:
    """Tell whether a logger is ``parent`` or below it."""
    return name == parent or name.startswith(f"{parent}.")


def _is_written_as_it_is(record: logging.LogRecord) -> bool:
    """Tell whether a record is the application's own or a readable one."""
    if _is_in(record.name, _OWN_TREE):
        return True
    if record.args and _SERVER_PROTOCOLS in record.pathname:
        return False
    return any(_is_in(record.name, name) for name in READABLE_LOGGERS)


def message_template(record: logging.LogRecord) -> str | None:
    """Return the first line of what the author of a log call wrote, when it can be told.

    Only a message that still has its arguments apart is a template. Without them the text may
    have been built from anything, and it cannot be told from a constant.

    :param record: The record as it was logged.
    :return: The line, or ``None`` when the message is finished text or the line is blank.
    """
    lines = record.msg.splitlines() if record.args and isinstance(record.msg, str) else []
    return lines[0] if lines and lines[0].strip() else None


def _exception_types(record: logging.LogRecord) -> str:
    """Return the names of the exceptions a log call was given, in brackets, or nothing."""
    values = record.args.values() if isinstance(record.args, Mapping) else record.args or ()
    names = [type(v).__name__ for v in (record.msg, *values) if isinstance(v, BaseException)]
    return f" ({', '.join(names)})" if names else ""


def reduce_foreign_record(record: logging.LogRecord) -> logging.LogRecord:
    """Return a record a handler may write, as a filter of that handler.

    A record of ``api`` and of a readable logger is returned as it is. For any other a copy is
    returned, because the handlers of other code receive the same object. Its message is the
    template, the place in the library and the type of each exception among the arguments. It has
    no arguments and no extra field but the request context, and ``exc_info`` stays for the
    formatter to reduce.

    :param record: The record about to be handled.
    :return: The same record, or its reduced copy.
    """
    if _is_written_as_it_is(record):
        return record
    reduced = copy.copy(record)
    for name in vars(record).keys() - STANDARD_FIELDS - _CONTEXT_FIELDS:
        delattr(reduced, name)
    text = message_template(record) or _WITHHELD
    reduced.msg = f"{text} [{record.module}:{record.lineno}]{_exception_types(record)}"
    reduced.args = None
    reduced.exc_text = None
    return reduced

"""Reduce what a log record of a library says to what the library's author wrote.

The rules for ``api.*`` keep user text out of the application's own log calls. A library follows
none of them: it formats the exception it caught, a request target or the ``repr()`` of a task
into the message, and by the time a handler sees the record that text is finished. So a record of
any logger outside ``api`` keeps its level, its logger, its place in the library and the template
its author wrote, and loses the values that were put into it. A library that nobody has listed is
reduced; :data:`READABLE_LOGGERS` names the exceptions.

The reduction works on the record, not on the formatted line, because a handler writes the extra
fields of a record as well. :func:`reduce_foreign_record` is a filter for a handler, and the
Sentry hooks in :mod:`api.sentry_filter` call it on the record behind an event or a breadcrumb.
"""

import copy
import logging

_OWN_TREE = "api"

# Loggers of libraries whose records are written as they are, with the reason for each. A child
# of a listed logger is readable too.
READABLE_LOGGERS = {
    "uvicorn.error": (
        "The address and process id of a start, a port in use and a module that cannot be "
        "imported explain a service that never came up. The one text of an exception it writes "
        "is that of the lifespan, which raises an exception with a fixed message."
    ),
    "sqlalchemy.engine": (
        "It writes the SQL echo, which only a debug run on a laptop switches on: a deployed "
        "service refuses to start with debug. The echo holds no bound value."
    ),
}

# The fields the application's own filter adds to a record.
_CONTEXT_FIELDS = frozenset({"request_id", "user_id"})
_STANDARD_FIELDS = frozenset(vars(logging.makeLogRecord({})))

_WITHHELD = "Library message withheld"


def _is_in(name: str, parent: str) -> bool:
    """Tell whether a logger is ``parent`` or below it."""
    return name == parent or name.startswith(f"{parent}.")


def _template(record: logging.LogRecord) -> str:
    """Return the first line of what the library's author wrote, or a literal in its place.

    Only a message that still has its arguments apart is a template. Without them the text may
    have been built from anything, and it cannot be told from a constant.
    """
    lines = record.msg.splitlines() if record.args and isinstance(record.msg, str) else []
    return lines[0] if lines and lines[0].strip() else _WITHHELD


def reduce_foreign_record(record: logging.LogRecord) -> logging.LogRecord:
    """Return a record a handler may write, as a filter of that handler.

    A record of ``api`` and of a readable logger is returned as it is. For any other a copy is
    returned, because the handlers of other code receive the same object. It has no arguments and
    no extra field but the request context, and ``exc_info`` stays for the formatter to reduce.

    :param record: The record about to be handled.
    :return: The same record, or its reduced copy.
    """
    if _is_in(record.name, _OWN_TREE) or any(_is_in(record.name, n) for n in READABLE_LOGGERS):
        return record
    reduced = copy.copy(record)
    for name in vars(record).keys() - _STANDARD_FIELDS - _CONTEXT_FIELDS:
        delattr(reduced, name)
    reduced.msg = f"{_template(record)} [{record.module}:{record.lineno}]"
    reduced.args = None
    reduced.exc_text = None
    return reduced

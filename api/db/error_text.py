"""Reduce the text of exceptions to what may leave the process.

PostgreSQL's own error text can quote row values: the ``DETAIL`` line of a unique, NOT NULL or
check violation does, and the first line of a type error does (``invalid input syntax for type
uuid: "..."``). SQLAlchemy's wrapper repeats the driver's text and adds the statement. The Sentry
filter and the log formatters call the functions here so that only the exception type, the
first line of the message cut at its first quote mark, the SQLSTATE and the schema identifiers
(constraint, table and column names) are sent. A failed connection also carries one fixed reason
label, because the cut leaves only "connection to server at"; its host, address, port, user and
database name never leave.

The text of any other exception is not sent at all. The message of an exception can hold what a
user wrote or what a row held, wherever it was raised, so a printed traceback names every
exception by its type only and keeps the frames. Nothing decides by the content of a message
which exceptions are safe: what is not a database error is reduced as well. The one way to keep a
message is for a class to mark itself with :func:`keeps_its_message`, which is only for a class
whose message is built from type names, code places and the names an operator chose.
"""

import re
import traceback
from contextlib import suppress
from types import TracebackType

import psycopg2  # type: ignore[import-untyped]  # no stubs ship with psycopg2
from sqlalchemy.exc import StatementError

# The logging tuple ``(type, value, traceback)``; each member is None outside an exception.
ExcInfo = tuple[type[BaseException] | None, BaseException | None, TracebackType | None]

# The driver errors a failed connection can raise. psycopg 3 belongs to the ``assistant`` extra,
# so an API image built without it must still import this module.
_OPERATIONAL_ERRORS: tuple[type[BaseException], ...] = (psycopg2.OperationalError,)
_CONNECTION_TIMEOUTS: tuple[type[BaseException], ...] = ()
try:
    import psycopg
    from psycopg.errors import ConnectionTimeout
except ImportError:
    pass
else:
    _OPERATIONAL_ERRORS += (psycopg.OperationalError,)
    _CONNECTION_TIMEOUTS += (ConnectionTimeout,)

# ``psycopg`` also matches ``psycopg2``.
_DATABASE_MODULE_PREFIXES = ("sqlalchemy", "psycopg")

_QUOTES = "\"'"
_MASK = "***"

# The first line of a failed connection starts with one of these, in lower case. Anything else
# (``server closed the connection unexpectedly`` in a query) keeps the plain reduced text.
_CONNECT_FAILURE_PREFIXES = (
    "connection to server at ",
    "connection to server on socket ",
    "could not connect to server",
    "could not translate host name",
    "connection failed:",
    "connection is bad:",
    "failed to resolve host",
)

# A quoted span of the first line (host, address, user, role and database names); an unclosed
# one runs to the end of the line.
_QUOTED_SPAN = re.compile(r"\"[^\"]*\"?|'[^']*'?")


def _any_of(*phrases: str) -> re.Pattern[str]:
    return re.compile("|".join(re.escape(phrase) for phrase in phrases))


# The server messages that end with a quoted name. PostgreSQL does not escape a quote mark inside
# a name, so blanking the spans would leave ``database ""ssl"`` for a database ``a"ssl``. These
# are matched on the raw line first, with a greedy name that runs to the closing mark at the
# end of the line, so an embedded mark cannot end the name early.
_NAME_LAST_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("authentication", re.compile(r'fatal:\s+role ".*" does not exist$')),
    ("unknown_database", re.compile(r'fatal:\s+database ".*" does not exist$')),
    ("authentication", re.compile(r'password authentication failed for user ".*"$')),
    ("too_many_connections", re.compile(r'too many connections for (?:role|database) ".*"$')),
)

# The first match wins. ``authentication`` precedes ``ssl`` because a pg_hba rejection ends with
# "SSL encryption"; ``ssl`` precedes ``closed`` because of "SSL connection has been closed
# unexpectedly". Names are blanked first (:func:`_classify`), so a host ``ssl-db`` or a role
# ``timed out`` cannot pick the label.
_CONNECTION_FAILURE_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "authentication",
        _any_of(
            "authentication failed",
            "no pg_hba.conf entry",
            "pg_hba.conf rejects connection",
            "fe_sendauth",
            'role "" does not exist',
        ),
    ),
    ("unknown_database", _any_of('database "" does not exist')),
    (
        "too_many_connections",
        _any_of(
            "too many clients", "too many connections", "remaining connection slots are reserved"
        ),
    ),
    (
        "unavailable",
        _any_of(
            "the database system is starting up",
            "the database system is shutting down",
            "the database system is in recovery mode",
            "the database system is not yet accepting connections",
            "the database system is not accepting connections",
            "terminating connection due to administrator command",
        ),
    ),
    ("ssl", re.compile(r"\bssl\b|certificate")),
    ("refused", _any_of("connection refused")),
    ("timeout", _any_of("timeout expired", "timed out")),
    ("dns", _any_of("could not translate host name", "failed to resolve host")),
    ("unreachable", _any_of("network is unreachable", "no route to host")),
    (
        "closed",
        _any_of(
            "server closed the connection unexpectedly",
            "connection reset by peer",
            "connection socket closed",
        ),
    ),
)

# Every value ``connection_failure_label`` can return.
CONNECTION_FAILURE_LABELS = (*(label for label, _ in _CONNECTION_FAILURE_RULES), "other")

# The exception classes that keep the first line of their message in a traceback and in an
# error event. Membership is exact: a subclass is not in it unless it is marked itself.
_KEEPING_THEIR_MESSAGE: set[type[BaseException]] = set()

_CAUSE_SEPARATOR = "\nThe above exception was the direct cause of the following exception:\n\n"
_CONTEXT_SEPARATOR = "\nDuring handling of the above exception, another exception occurred:\n\n"


def keeps_its_message[T: type[BaseException]](kind: T) -> T:
    """Mark an exception class whose message may leave the process, as a class decorator.

    Only for a class whose message is built from type names, code places, counts and the names
    of settings, files and command arguments, never from the text of another exception, a
    request, a user's input, the content of a file or a row. A traceback then prints the
    first line of the message after the type, and an error event carries it as the entry's
    value when the filter can pair the entry with the exception; an entry it cannot pair is
    blanked. The notes of the exception are still dropped. Only the marked class itself keeps its
    message: a subclass is reduced to its type unless it is marked too. A class nothing has
    imported cannot be raised, so marking is a decision made where the class is defined.

    :param kind: The exception class.
    :return: The same class.
    """
    _KEEPING_THEIR_MESSAGE.add(kind)
    return kind


def kept_message(exc: BaseException) -> str | None:
    """Return the first line of the message of a marked exception.

    :param exc: Any exception.
    :return: The first line of ``str(exc)`` when the exact class of ``exc`` is marked with
        :func:`keeps_its_message`; None for any other exception, for an empty message and when
        ``str(exc)`` raises. Never raises.
    """
    if type(exc) not in _KEEPING_THEIR_MESSAGE:
        return None
    try:
        lines = str(exc).splitlines()
    except Exception:
        return None
    return lines[0] if lines and lines[0] else None


def _earlier_exception(exc: BaseException) -> tuple[BaseException, str] | None:
    """Return the exception a traceback prints before ``exc``, with the line that joins them.

    That is the cause, else the context unless it is suppressed (``raise ... from None``).

    :param exc: The exception to look behind.
    :return: The earlier exception and the separator line between the two, or None.
    """
    if exc.__cause__ is not None:
        return exc.__cause__, _CAUSE_SEPARATOR
    if exc.__context__ is not None and not exc.__suppress_context__:
        return exc.__context__, _CONTEXT_SEPARATOR
    return None


def first_exception(exc: BaseException) -> BaseException:
    """Return the exception a traceback of ``exc`` prints first.

    The walk goes through :func:`_earlier_exception` until there is none or it would return to an
    exception it has seen, as the printing does for a cycle. Never raises: when reading the cause
    or the context of an exception fails, the walk ends at the exception reached so far.

    :param exc: The exception whose chain to walk.
    :return: The exception reached when the walk ended: ``exc`` itself when it has no earlier
        exception or the first read of its chain fails, otherwise the last exception read.
    """
    seen = {id(exc)}
    current = exc
    with suppress(Exception):  # a chain that cannot be read ends the walk where it is
        while (earlier := _earlier_exception(current)) is not None and id(earlier[0]) not in seen:
            current = earlier[0]
            seen.add(id(current))
    return current


def is_database_module(module: object) -> bool:
    """Tell whether a module name belongs to SQLAlchemy or a PostgreSQL driver.

    :param module: A module name, as in ``type(exc).__module__``.
    :return: True for a string starting with ``sqlalchemy`` or ``psycopg``.
    """
    return isinstance(module, str) and module.startswith(_DATABASE_MODULE_PREFIXES)


def safe_message_text(text: str) -> str:
    """Keep the first line of an error message, cut at its first quote mark.

    PostgreSQL does not escape a quote mark inside a value, so a value can hold either mark or
    an odd number of them. Cutting at the first mark and dropping the rest is the only rule that
    never keeps part of a value; the SQLSTATE and schema names that
    :func:`safe_error_text` appends keep the error identifiable.

    A client-side error, such as a failed connection, has no SQLSTATE, so it keeps only the text
    before the first quote mark.

    :param text: The message of a database error.
    :return: The first line up to and including its first quote mark, followed by ``***``; the
        line unchanged when it has no quote mark.
    """
    lines = text.splitlines()
    line = lines[0] if lines else ""
    marks = [i for i in (line.find(mark) for mark in _QUOTES) if i != -1]
    if not marks:
        return line
    first = min(marks)
    return f"{line[: first + 1]}{_MASK}"


def _driver_error(exc: BaseException) -> BaseException | None:
    """Return the driver's own error: ``exc`` itself, or what SQLAlchemy wrapped."""
    if type(exc).__module__.startswith("psycopg"):
        return exc
    if isinstance(exc, StatementError):
        return exc.orig
    return None


def _identifier_suffix(exc: BaseException) -> str:
    """Describe the SQLSTATE and the schema identifiers a driver error carries.

    :param exc: Any exception.
    :return: ``" (SQLSTATE ...; constraint ...; table ...; column ...)"`` with the known parts
        only, or an empty string when the exception is no driver error or none is known.
    """
    err = _driver_error(exc)
    if err is None:
        return ""
    diag = getattr(err, "diag", None)
    parts: list[str] = []
    # ``sqlstate`` is psycopg 3, ``pgcode`` psycopg2.
    state = getattr(err, "sqlstate", None) or getattr(err, "pgcode", None)
    if isinstance(state, str) and state:
        parts.append(f"SQLSTATE {state}")
    for label, attribute in (
        ("constraint", "constraint_name"),
        ("table", "table_name"),
        ("column", "column_name"),
    ):
        name = getattr(diag, attribute, None)
        if isinstance(name, str) and name:
            parts.append(f"{label} {name}")
    return f" ({'; '.join(parts)})" if parts else ""


def _blank_span(span: re.Match[str]) -> str:
    """Turn a closed quoted span into an empty pair of its marks and drop an unclosed one."""
    text = span.group()
    return text[0] * 2 if len(text) > 1 and text[-1] == text[0] else ""


def _classify(line: str) -> str:
    """Pick the reason label for the first line of a connect failure message."""
    for label, pattern in _NAME_LAST_RULES:
        if pattern.search(line.rstrip().lower()):
            return label
    lowered = _QUOTED_SPAN.sub(_blank_span, line).lower()
    for label, pattern in _CONNECTION_FAILURE_RULES:
        if pattern.search(lowered):
            return label
    return "other"


def connection_failure_label(exc: BaseException) -> str | None:
    """Name the reason a database connection could not be made, from a fixed set of labels.

    The message of a failed connection names the host, address, port, user and database, so only
    the label leaves the process. A server error with a SQLSTATE, and a client error that does
    not start like a connect failure (a connection dropped mid-query), get no label. Only the
    first line is read: for libpq trying several addresses that is the first attempt, for
    psycopg 3's multi-attempt text the last one.

    :param exc: A driver error, or a SQLAlchemy error wrapping one.
    :return: One of :data:`CONNECTION_FAILURE_LABELS`, or None when ``exc`` is no connect
        failure. Never raises.
    """
    try:
        err = _driver_error(exc)
        if not isinstance(err, _OPERATIONAL_ERRORS):
            return None
        if getattr(err, "pgcode", None) or getattr(err, "sqlstate", None):
            return None
        lines = str(err).splitlines()
        line = lines[0] if lines else ""
        if not (
            isinstance(err, _CONNECTION_TIMEOUTS)
            or line.strip().lower().startswith(_CONNECT_FAILURE_PREFIXES)
        ):
            return None
        return _classify(line)
    except Exception:
        return None


def safe_error_text(exc: BaseException) -> str:
    """Return the text of a database error that may leave the process.

    :param exc: A driver error, or a SQLAlchemy error wrapping one.
    :return: The first line of its message cut at the first quote mark, followed by the SQLSTATE
        and the constraint, table and column names when the driver reports them, and
        ``(connection failure: <label>)`` when the connection could not be made (see
        :func:`connection_failure_label`). Never raises.
    """
    try:
        text = str(exc)
    except Exception:
        text = type(exc).__name__
    try:
        reduced = safe_message_text(text) + _identifier_suffix(exc)
        label = connection_failure_label(exc)
        return reduced if label is None else f"{reduced} (connection failure: {label})"
    except Exception:
        return type(exc).__name__


def exception_chain(exc: BaseException) -> list[BaseException]:
    """List ``exc`` and every exception reachable from it.

    Reachable means through ``__cause__``, ``__context__`` and the members of an exception group.

    :param exc: The exception to start from.
    :return: The exceptions in depth-first order, each once.
    """
    chain: list[BaseException] = []
    seen: set[int] = set()
    pending = [exc]
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        chain.append(current)
        links = [link for link in (current.__cause__, current.__context__) if link is not None]
        if isinstance(current, BaseExceptionGroup):
            links.extend(current.exceptions)
        pending.extend(reversed(links))
    return chain


def database_error_chain(exc: BaseException) -> list[BaseException]:
    """List the exceptions of a chain whose text has to be reduced.

    That is every exception whose type comes from SQLAlchemy or a PostgreSQL driver, and the
    ``orig`` of every SQLAlchemy statement error, which can be a builtin error such as the
    ``TypeError`` of a bind processor.

    :param exc: The exception to start from.
    :return: The exceptions to reduce, each once; empty when the chain holds no database error.
    """
    members: list[BaseException] = []
    seen: set[int] = set()
    for link in exception_chain(exc):
        candidates = [link] if is_database_module(type(link).__module__) else []
        if isinstance(link, StatementError) and link.orig is not None:
            candidates.append(link.orig)
        for candidate in candidates:
            if id(candidate) not in seen:
                seen.add(id(candidate))
                members.append(candidate)
    return members


# The bounds ``traceback.TracebackException`` applies to an exception group.
_MAX_GROUP_WIDTH = 15
_MAX_GROUP_DEPTH = 10

_UNPRINTABLE_NOTE = "(the traceback of this error could not be printed)"


def _type_name(kind: type) -> str:
    """Return the name of a type as the standard library prints it: ``module.QualName``.

    The module is left out for ``builtins`` and ``__main__``.
    """
    name = kind.__qualname__
    module = kind.__module__
    return name if module in ("builtins", "__main__") else f"{module}.{name}"


def _last_line(exc: BaseException, database_errors: set[int]) -> list[str]:
    """Return the closing line of one exception in a printed traceback.

    A database error keeps :func:`safe_error_text` and an exception of a marked class keeps the
    first line of its message. Any other exception prints its type only: no message, arguments,
    notes or source line.
    """
    name = _type_name(type(exc))
    text = safe_error_text(exc) if id(exc) in database_errors else kept_message(exc)
    return [f"{name}: {text}\n" if text else f"{name}\n"]


def _render(
    exc: BaseException,
    tb: TracebackType | None,
    database_errors: set[int],
    printed: set[int],
    parts: list[str],
    group_level: int = 0,
) -> None:
    """Append the printed form of ``exc`` and of what it links to, root cause first.

    The members of an exception group follow the group, each as a section of its own; the standard
    library nests them in a tree instead. :func:`_render_members` holds the bounds on their number
    and depth.

    :param group_level: How many exception groups enclose ``exc``.
    """
    printed.add(id(exc))
    earlier = _earlier_exception(exc)
    if earlier is not None and id(earlier[0]) not in printed:
        _render(earlier[0], earlier[0].__traceback__, database_errors, printed, parts, group_level)
        parts.append(earlier[1])
    if tb is not None:
        parts.append("Traceback (most recent call last):\n")
        parts.extend(traceback.format_tb(tb))
    parts.extend(_last_line(exc, database_errors))
    if isinstance(exc, BaseExceptionGroup):
        _render_members(exc, database_errors, printed, parts, group_level)


def _render_members(
    group: BaseExceptionGroup[BaseException],
    database_errors: set[int],
    printed: set[int],
    parts: list[str],
    group_level: int,
) -> None:
    """Append the members of an exception group, each as a section of its own.

    At most ``_MAX_GROUP_WIDTH`` members are shown and groups nest at most ``_MAX_GROUP_DEPTH``
    levels, as the standard library does; one line says how many members were left out.

    :param group_level: How many exception groups enclose ``group``.
    """
    members = group.exceptions
    shown = members[:_MAX_GROUP_WIDTH] if group_level < _MAX_GROUP_DEPTH - 1 else ()
    for number, member in enumerate(shown, start=1):
        if id(member) not in printed:
            parts.append(f"\nSub-exception {number} of {len(members)}:\n\n")
            _render(member, member.__traceback__, database_errors, printed, parts, group_level + 1)
    if len(shown) < len(members):
        left = len(members) - len(shown)
        parts.append(f"\n... {left} more sub-exception{'' if left == 1 else 's'} not shown\n")


def _unprintable(value: object) -> str:
    """Return text that names only the type of ``value``, for a traceback that failed to print."""
    try:
        name = _type_name(type(value))
    except Exception:
        name = "BaseException"
    return f"{name}\n{_UNPRINTABLE_NOTE}"


def format_exception_safely(exc_info: ExcInfo) -> str | None:
    """Format an exception chain like ``traceback`` does, reducing the text of every exception.

    The chain is the cause, the unsuppressed context and the members of exception groups.
    The frames and the separators between the exceptions are as ``traceback`` prints them. The
    closing line of a database error is reduced by :func:`safe_error_text`; the closing line of
    an exception of a class marked with :func:`keeps_its_message` holds the first line of its
    message; the closing line of every other exception is its type, module-qualified, and
    nothing else. Never raises: when the chain cannot be printed (a recursion limit, an error in
    a type's own attributes), the result names the type of the top exception and says the
    traceback could not be printed. It never falls back to the standard library's text of the
    exception.

    :param exc_info: The logging tuple ``(type, value, traceback)``.
    :return: The traceback text without a trailing newline; None when the tuple holds no
        exception, so the caller keeps its default formatting.
    """
    value = exc_info[1]
    if value is None:
        return None
    try:
        if not isinstance(value, BaseException):
            return _unprintable(value)
        members = database_error_chain(value)
        parts: list[str] = []
        tb = exc_info[2] if exc_info[2] is not None else value.__traceback__
        _render(value, tb, {id(member) for member in members}, set(), parts)
        return "".join(parts).removesuffix("\n")
    except Exception:
        return _unprintable(value)

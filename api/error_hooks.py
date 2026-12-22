"""Process-wide handlers for failures that no ``try`` caught, so their text stays out of every sink.

The log formatters reduce an exception to its type name and Sentry's ``before_send`` blanks its
value, but both act on a logged exception only. Three interpreter and event-loop hooks print the
message of an exception on their own, past the formatters, to stderr, which the platform keeps:

* the event loop's default handler (a task or future whose exception nobody retrieved, a callback
  that raised) puts ``repr()`` of the context into a log message, and the ``task`` or ``future``
  there holds ``exception=<Type('the message')>``;
* ``threading.excepthook`` prints the traceback of a thread that raised;
* ``sys.unraisablehook`` prints an exception raised where it cannot propagate (``__del__``, a
  callback) and the ``repr()`` of the object involved.

:func:`install_error_hooks` replaces all three with the functions below, which log a literal
message with the exception type and the traceback as ``exc_info``, and nothing else from the
event. A logged ``exc_info`` is reduced by the formatters and by ``before_send``. The context of
the loop and the unraisable object are never logged, because their text is built from ``repr()``
of values that can hold user text.

Two more paths end in stderr, and neither can use a hook that lives as long as the lifespan:

* ``sys.excepthook`` prints the traceback of the exception that ends the process. Under uvicorn it
  runs after the lifespan has restored the hooks above, so :func:`install_process_hook` replaces it
  once for the life of the process, before ``api.main`` imports the rest of the application;
* a failed start or stop. Starlette formats the traceback of whatever leaves the lifespan into a
  string, and uvicorn logs that string as a message, which no formatter can reduce. The lifespan
  therefore logs the failure through :func:`log_lifespan_failure` and raises
  :class:`LifespanFailedError` in its place, whose message is fixed.

None of the hooks calls the one it replaced. The previous hooks end in the interpreter's
defaults, which print the message to stderr. Two kinds of exception that end the process still
print: an error in the settings, which names the setting and not its value, and an interrupt, with
its traceback reduced. Once Sentry is set up it still gets the failure: each hook logs at ERROR and
the logging integration turns that record into an event whose values ``before_send`` blanks. For a
thread, and for an exception that ends the process, the SDK's own integration has captured the
exception before this hook runs, and the dedupe integration drops the repeat.
"""

import asyncio
import logging
import sys
import threading
from collections.abc import Callable
from types import TracebackType
from typing import Any, Literal

from pydantic import ValidationError
from pydantic_settings import SettingsError

from api.config import Settings
from api.db.error_text import format_exception_safely
from api.logging_config import use_safe_last_resort

logger = logging.getLogger("api.runtime")


def loop_exception_handler(loop: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
    """Log an error the event loop caught, without the text of its context.

    The loop's default handler writes ``context["message"]`` and the ``repr()`` of every other
    entry (the task, the future, the handle) into the message. For an exception nobody
    retrieved, that ``repr()`` holds the exception's message. This handler reads the exception
    only, and logs the key names of the context, which asyncio and its libraries choose and
    which never hold a value.

    :param loop: The event loop that caught the error; unused.
    :param context: The context asyncio built for the error.
    """
    exc = context.get("exception")
    keys = sorted(context)
    if exc is None:
        logger.warning(
            "Event loop error without an exception",
            extra={"event": "event_loop_error", "context_keys": keys},
        )
        return
    logger.error(
        "Unhandled exception in the event loop",
        # exc_info: the formatters print the type and the frames, never the message. A tuple, not
        # the bare exception: Logger._log tests ``if exc_info``, which a class with a falsy
        # __bool__ or __len__ would fail, and the traceback would be lost.
        exc_info=(type(exc), exc, exc.__traceback__),
        extra={
            "event": "event_loop_exception",
            "exception_type": type(exc).__name__,
            "context_keys": keys,
        },
    )


def _log_failure(
    message: str,
    event: str,
    exc_type: type[BaseException],
    exc_value: BaseException | None,
    exc_traceback: TracebackType | None,
) -> None:
    """Log one failure with its type and traceback, and nothing else from the hook's arguments.

    :param message: The literal log message.
    :param event: The ``event`` field of the record.
    :param exc_type: Class of the exception.
    :param exc_value: The exception, or ``None`` when the interpreter gave none.
    :param exc_traceback: The traceback of the exception, or ``None``.
    """
    logger.error(
        message,
        # exc_info: the formatters print the type and the frames, never the message; a tuple for
        # the reason given in loop_exception_handler
        exc_info=None if exc_value is None else (exc_type, exc_value, exc_traceback),
        extra={"event": event, "exception_type": exc_type.__name__},
    )


def thread_excepthook(args: threading.ExceptHookArgs) -> None:
    """Log an exception that ended a thread, without reading the thread.

    The hook never reads ``args.thread``, but the record is created in the failing thread, so the
    drain's standard thread-name field carries that thread's name, as it does for every other
    record from that thread. Thread names are set by code. ``SystemExit`` is ignored, as the
    default hook does.

    :param args: The exception, its traceback and the thread.
    """
    if args.exc_type is SystemExit:
        return
    _log_failure(
        "Unhandled exception in a thread",
        "thread_exception",
        args.exc_type,
        args.exc_value,
        args.exc_traceback,
    )


def unraisable_hook(unraisable: "sys.UnraisableHookArgs") -> None:
    """Log an exception raised where it could not propagate, without the object or the note.

    :param unraisable: The exception and the object and message the interpreter attached.
    """
    _log_failure(
        "Unraisable exception",
        "unraisable_exception",
        unraisable.exc_type,
        unraisable.exc_value,
        unraisable.exc_traceback,
    )


def install_error_hooks(loop: asyncio.AbstractEventLoop) -> Callable[[], None]:
    """Replace the loop's exception handler and the two interpreter hooks with this module's.

    :param loop: The running event loop of the application.
    :return: A function that puts the three previous handlers back.
    """
    previous_loop_handler = loop.get_exception_handler()
    previous_thread_hook = threading.excepthook
    previous_unraisable_hook = sys.unraisablehook

    loop.set_exception_handler(loop_exception_handler)
    threading.excepthook = thread_excepthook
    sys.unraisablehook = unraisable_hook

    def restore() -> None:
        loop.set_exception_handler(previous_loop_handler)
        threading.excepthook = previous_thread_hook
        sys.unraisablehook = previous_unraisable_hook

    return restore


def _is_settings_error(exc: BaseException) -> bool:
    """Tell whether ``exc`` says that a setting is missing or invalid.

    Its message names the field and the rule, which is what an operator needs when the process
    does not start, and ``Settings`` keeps the rejected value out of it.
    """
    return isinstance(exc, SettingsError) or (
        isinstance(exc, ValidationError) and exc.title == Settings.__name__
    )


def process_excepthook(
    exc_type: type[BaseException],
    exc_value: BaseException,
    exc_traceback: TracebackType | None,
) -> None:
    """Log the exception that ends the process, without its message.

    An error in the settings goes to the interpreter's own hook, which prints it. An interrupt is
    no failure, so it is printed and not logged, with the text of the exceptions behind it reduced.

    :param exc_type: Class of the exception.
    :param exc_value: The exception.
    :param exc_traceback: The traceback of the exception, or ``None``.
    """
    if _is_settings_error(exc_value):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return
    if issubclass(exc_type, KeyboardInterrupt):
        sys.stderr.write(f"{format_exception_safely((exc_type, exc_value, exc_traceback))}\n")
        return
    _log_failure(
        "Unhandled exception ended the process",
        "process_exception",
        exc_type,
        exc_value,
        exc_traceback,
    )


def install_process_hook() -> None:
    """Replace ``sys.excepthook`` for the life of the process.

    The last-resort handler gets the reducing formatter first, because the hook can run before
    ``setup_logging`` has given the ``api`` loggers their handlers. Call it before
    ``sentry_sdk.init``: the SDK wraps the hook it finds, captures the exception and then calls it.
    """
    use_safe_last_resort()
    sys.excepthook = process_excepthook


class LifespanFailedError(Exception):
    """Stands in for the exception that failed the start or the stop of the application.

    :cvar MESSAGE: The whole message, fixed so that a traceback printed as text holds nothing of
        the failure itself.
    """

    MESSAGE = "the application failed to start or stop, see the record logged before this one"

    def __init__(self) -> None:
        super().__init__(self.MESSAGE)


def log_lifespan_failure(phase: Literal["startup", "shutdown"], exc: BaseException) -> None:
    """Log the exception that failed the start or the stop, without its message.

    :param phase: The part of the lifespan that failed.
    :param exc: The exception.
    """
    _log_failure(
        f"Application {phase} failed",
        f"app_{phase}_failed",
        type(exc),
        exc,
        exc.__traceback__,
    )

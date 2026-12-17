"""Process-wide handlers for failures that no ``try`` caught, so their text stays out of every sink.

The log formatters reduce an exception to its type name and Sentry's ``before_send`` blanks its
value, but both act on a logged exception only. Four interpreter and event-loop hooks print the
message of an exception on their own, past the formatters, to stderr, which the platform keeps:

* the event loop's default handler (a task or future whose exception nobody retrieved, a callback
  that raised) puts ``repr()`` of the context into a log message, and the ``task`` or ``future``
  there holds ``exception=<Type('the message')>``;
* ``threading.excepthook`` prints the traceback of a thread that raised;
* ``sys.unraisablehook`` prints an exception raised where it cannot propagate (``__del__``, a
  callback) and the ``repr()`` of the object involved;
* ``sys.excepthook`` prints the traceback of an exception that reached the top of the main
  thread.

:func:`install_error_hooks` replaces all four with the functions below, which log a literal
message with the exception type and the traceback as ``exc_info``, and nothing else from the
event. A logged ``exc_info`` is reduced by the formatters and by ``before_send``. The context of
the loop, the thread and the unraisable object are never logged, because their text is built
from ``repr()`` of values that can hold user text.

None of the hooks calls the one it replaced. The previous hooks end in the interpreter's
defaults, which print the message to stderr. Sentry still gets the failure: each hook logs at
ERROR and the logging integration turns that record into an event whose values ``before_send``
blanks. For a thread the threading integration has captured the exception before this hook runs,
and the dedupe integration drops the repeat.
"""

import asyncio
import logging
import sys
import threading
from collections.abc import Callable
from typing import Any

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
        # exc_info: the formatters print the type and the frames, never the message
        exc_info=exc,
        extra={
            "event": "event_loop_exception",
            "exception_type": type(exc).__name__,
            "context_keys": keys,
        },
    )


def _log_failure(
    message: str, event: str, exc_type: type[BaseException], exc_value: BaseException | None
) -> None:
    """Log one failure with its type and traceback, and nothing else from the hook's arguments.

    :param message: The literal log message.
    :param event: The ``event`` field of the record.
    :param exc_type: Class of the exception.
    :param exc_value: The exception, or ``None`` when the interpreter gave none.
    """
    logger.error(
        message,
        # exc_info: the formatters print the type and the frames, never the message
        exc_info=exc_value,
        extra={"event": event, "exception_type": exc_type.__name__},
    )


def thread_excepthook(args: threading.ExceptHookArgs) -> None:
    """Log an exception that ended a thread, without reading the thread.

    The hook never reads ``args.thread``, because thread names are chosen by code and may hold
    text. ``SystemExit`` is ignored, as the default hook does.

    :param args: The exception, its traceback and the thread.
    """
    if args.exc_type is SystemExit:
        return
    _log_failure(
        "Unhandled exception in a thread", "thread_exception", args.exc_type, args.exc_value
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
    )


def uncaught_excepthook(
    exc_type: type[BaseException], exc_value: BaseException, exc_traceback: Any
) -> None:
    """Log an exception that reached the top of the main thread.

    :param exc_type: Class of the exception.
    :param exc_value: The exception.
    :param exc_traceback: Its traceback; the exception carries it too.
    """
    _log_failure("Uncaught exception", "uncaught_exception", exc_type, exc_value)


def install_error_hooks(loop: asyncio.AbstractEventLoop) -> Callable[[], None]:
    """Replace the loop's exception handler and the three interpreter hooks with this module's.

    :param loop: The running event loop of the application.
    :return: A function that puts the four previous handlers back.
    """
    previous_loop_handler = loop.get_exception_handler()
    previous_thread_hook = threading.excepthook
    previous_excepthook = sys.excepthook
    previous_unraisable_hook = sys.unraisablehook

    loop.set_exception_handler(loop_exception_handler)
    threading.excepthook = thread_excepthook
    sys.excepthook = uncaught_excepthook
    sys.unraisablehook = unraisable_hook

    def restore() -> None:
        loop.set_exception_handler(previous_loop_handler)
        threading.excepthook = previous_thread_hook
        sys.excepthook = previous_excepthook
        sys.unraisablehook = previous_unraisable_hook

    return restore

"""Exceptions raised by the assistant while it acts on a user's behalf."""

from typing import Literal

from api.db.error_text import keeps_its_message
from api.exceptions import BeCoMeAPIError


class AssistantError(BeCoMeAPIError):
    """Base exception for the assistant feature."""


class AssistantNotFoundError(AssistantError):
    """Raised when the caller cannot see the requested project.

    Covers both a missing project and one the caller is not a member of: the
    underlying API answers the same 404 for either, exactly as it does for the UI,
    so this exception draws no distinction between them either. A project id that
    is not a UUID at all is refused the same way, before any request is sent.
    """


class AssistantUpstreamError(AssistantError):
    """Raised when the underlying API answers with any other non-2xx status."""


class AssistantUnavailableError(AssistantError):
    """Raised when the local LLM, embedding, or rerank server cannot be reached.

    It is also raised when the throttle store of the hourly caps cannot be reached.
    """


class AssistantBusyError(AssistantError):
    """Raised when a turn is refused for load: no free slot, or the global hourly ceiling.

    The cause is load, not the caller: it is answered 503, never 429.

    :param message: Description for the log; never shown to the caller.
    :param retry_after: Whole seconds the caller should wait, sent as ``Retry-After``.
    :param reason: The limit that refused the turn: ``"process"`` for the whole process,
        ``"user"`` for this caller's own share of its slots, ``"global"`` for the hourly
        ceiling on all users together. It goes into the one log record.
    """

    def __init__(
        self, message: str, *, retry_after: int, reason: Literal["process", "user", "global"]
    ) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.reason = reason


class AssistantRateLimitedError(AssistantError):
    """Raised when a user or a client address has spent its per-hour assistant message budget.

    :param message: Description for the log; never shown to the caller.
    :param retry_after: Whole seconds until the window closes, sent as ``Retry-After``.
    :param reason: Whose budget is spent: ``"user"`` for the caller's own, ``"address"`` for the
        client address's. It picks the log event; it is never shown to the caller.
    """

    def __init__(
        self, message: str, *, retry_after: int, reason: Literal["user", "address"] = "user"
    ) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.reason = reason


@keeps_its_message
class AssistantTurnFailedError(AssistantError):
    """Raised in place of an exception no handler maps that ended a chat turn.

    The original exception stays out of the way on purpose: its message can hold the user's
    question or the model's words, and whatever walks the exception chain (the error tracker,
    a traceback in a log record) would carry it. This one names only the type and the place,
    in its attributes and in its own message. The message matters once a stream's response has
    started: no handler can answer then, Starlette raises its own ``RuntimeError`` from this
    error, and the traceback and the error report show this message and not the attributes.

    :param failed_type: The class name of the exception that ended the turn.
    :param where: ``file:line`` where that exception was raised, without its message.
    """

    def __init__(self, failed_type: str, where: str) -> None:
        super().__init__(f"a chat turn failed on {failed_type} raised at {where}")
        self.failed_type = failed_type
        self.where = where


@keeps_its_message
class SetupError(ValueError):
    """Raised when a run cannot start or go on because of how it was set up.

    The message is for the operator who has to put it right, so it stays in a traceback and in
    an error report. It names settings, files, modes, counts and the arguments of the command,
    never what a file or a row holds and never the text of a caught exception.
    """


@keeps_its_message
class MissingFileError(SetupError, FileNotFoundError):
    """Raised when a file that a setting or an argument names does not exist."""

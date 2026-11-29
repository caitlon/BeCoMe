"""Log records read at the moment they are emitted, for tests of what a record says.

A record formatted after the test has run can show an error the code had already cleaned up,
so each record is rendered by the handler itself, the way an application handler would write it.
"""

import logging
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from typing import NamedTuple

from tests.shared.helpers import captured_log_records
from tests.shared.resp_stub import RespStub

# The attributes every record has, which a ``record.__dict__`` holds besides its extra fields.
_STANDARD_ATTRIBUTES = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


class Emitted(NamedTuple):
    """A record and everything it said at the moment it was emitted."""

    record: logging.LogRecord
    text: str


class SayAtEmit(logging.Handler):
    """Render each record as it is emitted, before anything can change the error it holds.

    By default the text holds the formatted message and traceback, with the chain of causes,
    the arguments and the attributes, the last as ``repr(record.__dict__)``, which shows the
    live ``exc_info`` object as well. With ``formatters`` the text holds only what an
    application handler writes: the output of each formatter, then the cached ``exc_text``
    those formatters left on the record, the message, the arguments and the extra fields.
    A record is kept once: when the handler sits on a logger and on one of its parents, the
    record reaches it twice while ``propagate`` is still on.

    :param formatters: The formatters of the handlers whose output the text should be, or
        None for the default text.
    """

    def __init__(self, formatters: Sequence[logging.Formatter] | None = None) -> None:
        super().__init__(level=logging.NOTSET)
        self.seen: list[Emitted] = []
        self._ids: set[int] = set()
        self._formatters = formatters
        self._formatter = logging.Formatter("%(name)s %(levelname)s %(message)s")

    def emit(self, record: logging.LogRecord) -> None:
        if id(record) in self._ids:
            return
        self._ids.add(id(record))
        text = self._written(record) if self._formatters else self._everything(record)
        self.seen.append(Emitted(record, text))

    def _everything(self, record: logging.LogRecord) -> str:
        """Return the formatted record, its arguments and all of its attributes."""
        return "\n".join(
            [
                self._formatter.format(record),
                repr(record.args),
                repr(record.__dict__),
                record.stack_info or "",
            ]
        )

    def _written(self, record: logging.LogRecord) -> str:
        """Return what the given formatters write for the record, and the fields behind it."""
        assert self._formatters is not None
        rendered = [formatter.format(record) for formatter in self._formatters]
        extras = {
            name: value
            for name, value in record.__dict__.items()
            if name not in _STANDARD_ATTRIBUTES
        }
        return "\n".join(
            [
                *rendered,
                record.exc_text or "",
                record.getMessage(),
                repr(record.args),
                repr(extras),
                record.stack_info or "",
            ]
        )


@contextmanager
def emitted_records(
    logger_names: Iterable[str], formatters: Sequence[logging.Formatter] | None = None
) -> Iterator[Callable[[], list[Emitted]]]:
    """Collect, with their text at emit time, the records of the named loggers.

    :param logger_names: Dotted names of the loggers to read.
    :param formatters: The formatters whose output the text should hold, as for
        :class:`SayAtEmit`; None for the default text.
    :return: A callable that returns the records emitted so far.
    """
    handler = SayAtEmit(formatters)
    with ExitStack() as stack:
        for name in logger_names:
            stack.enter_context(captured_log_records(name))
            logging.getLogger(name).addHandler(handler)
            stack.callback(logging.getLogger(name).removeHandler, handler)
        yield lambda: list(handler.seen)


def event_of(emitted: Emitted) -> str | None:
    """Return the ``event`` field of a record, or None."""
    return getattr(emitted.record, "event", None)


def the_record(records: list[Emitted], event: str) -> Emitted:
    """Return the one record of an event, with its text at emit time."""
    found = [record for record in records if event_of(record) == event]
    assert len(found) == 1, [event_of(record) for record in records]
    return found[0]


def assert_no_record_holds(records: list[Emitted], needles: list[str], stub: RespStub) -> None:
    """Fail when a record says one of the needles, or when the stub never saw the first one.

    The second check keeps the first honest: a key the stub never received could not have
    been in an error, so the test would pass on any code.
    """
    assert stub.received(needles[0]), "the stub never received the key"
    assert records, "no record was written"
    for emitted in records:
        for needle in needles:
            assert needle not in emitted.text, (
                f"{emitted.record.name} logged {needle!r}: {emitted.record.getMessage()}"
            )

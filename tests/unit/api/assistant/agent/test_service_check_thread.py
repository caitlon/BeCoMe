"""Tests for where the check of a finished answer runs, and what that must not change.

The check is pure Python and can take more than a second, so the service runs it in the one
thread of its own executor. The tests hold the number check inside that thread and watch what
the event loop does meanwhile.
"""

import asyncio
import gc
import logging
import re
import threading
from collections.abc import Callable, Coroutine
from typing import Any
from unittest.mock import patch

import pytest

from api.assistant.agent import service as service_module
from api.assistant.agent.checks import NumberCheck
from api.assistant.agent.context import AssistantContext
from api.assistant.agent.service import AssistantService
from api.logging_config import ContextFilter
from api.logging_context import set_request_id, set_user_id
from api.schemas.assistant import AssistantChatResponse
from tests.shared.helpers import captured_log_records
from tests.unit.api.assistant.agent.test_service import (
    SERVICE_LOGGER,
    _ctx,
    _drain,
    _FakeRun,
    _model,
    _request,
    _say,
    _settings,
)

# How long a held check waits to be let go. A check that runs on the event loop holds up the
# coroutine that would let it go, so it waits this long and the test fails instead of hanging.
# A passing test never waits it out.
_HOLD_SECONDS = 20.0
_CHECK_NUMBERS = service_module._check_numbers
_BARE_RECORD = frozenset(vars(logging.makeLogRecord({})))
_COST = ("input_tokens", "output_tokens", "total_tokens", "llm_calls", "usage_complete")


@pytest.fixture(autouse=True)
def _no_dotenv(monkeypatch, tmp_path):
    """Keep Settings away from the repository's own .env file."""
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def run():
    """Hand the service a fake root run in place of the one tracing would open."""
    fake = _FakeRun()
    with patch.object(service_module, "start_turn", return_value=fake):
        yield fake


@pytest.fixture
def context_filter():
    """Put the request's ids on the service's records, as the app's log handlers do."""
    added = ContextFilter()
    service_module.logger.addFilter(added)
    yield
    service_module.logger.removeFilter(added)


class _HeldCheck:
    """Stands in for the number check and waits, in the thread that runs it, to be let go.

    :ivar entered: Set when the check has begun.
    :ivar release: Set by the test to let the check go on.
    :ivar left: Set when the check has ended.
    :ivar released: For each call, whether it was let go before its wait ran out.
    :ivar failure: What the check raises once it is let go, or None to answer as the real one.
    """

    def __init__(self, failure: Exception | None = None) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.left = threading.Event()
        self.released: list[bool] = []
        self.failure = failure

    def __call__(self, text: str, grounds: list[str], ctx: AssistantContext) -> NumberCheck:
        self.entered.set()
        self.released.append(self.release.wait(_HOLD_SECONDS))
        try:
            if self.failure is not None:
                raise self.failure
            return _CHECK_NUMBERS(text, grounds, ctx)
        finally:
            self.left.set()


@pytest.fixture
def hold():
    """Build held checks, and leave the check's one thread idle when the test ends.

    A test that fails with its check still held would otherwise make the next one wait behind it.
    """
    built: list[_HeldCheck] = []

    def build(failure: Exception | None = None) -> _HeldCheck:
        built.append(_HeldCheck(failure))
        return built[-1]

    yield build
    for held in built:
        held.release.set()
    service_module._CHECK_EXECUTOR.submit(lambda: None).result(_HOLD_SECONDS)


async def _until(flag: threading.Event) -> None:
    async with asyncio.timeout(_HOLD_SECONDS * 2):
        while not flag.is_set():
            await asyncio.sleep(0.005)


async def _release_after(held: _HeldCheck, seconds: float = 0.0) -> None:
    """Let a held check go from the event loop, ``seconds`` after it has begun."""
    await _until(held.entered)
    await asyncio.sleep(seconds)
    held.release.set()


async def _answered(service: AssistantService) -> AssistantChatResponse:
    return await service.answer(_request(), _ctx())


async def _streamed(service: AssistantService) -> AssistantChatResponse:
    _pieces, response = await _drain(service, _request(), _ctx())
    return response


_BOTH_WAYS = pytest.mark.parametrize("read", [_answered, _streamed], ids=["answer", "stream"])
_Read = Callable[[AssistantService], Coroutine[Any, Any, AssistantChatResponse]]


async def _as_a_request(read: _Read, service: AssistantService) -> AssistantChatResponse:
    """Read a turn inside a request that has an id and a signed-in user."""
    set_request_id("request-1")
    set_user_id("user-1")
    return await read(service)


async def _leave_during_check(read: _Read, service: AssistantService, held: _HeldCheck) -> None:
    """Cancel the task that reads a turn while its check is held."""
    reader = asyncio.create_task(_as_a_request(read, service))
    await _until(held.entered)
    reader.cancel()
    with pytest.raises(asyncio.CancelledError):
        await reader
    assert not held.left.is_set(), "the cancellation waited for the check"


async def _let_the_check_end(held: _HeldCheck) -> None:
    """Let a held check go and return once the loop has dealt with its end."""
    held.release.set()
    await _until(held.left)
    # The executor has one thread, so this runs after the check has handed its result over.
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(service_module._CHECK_EXECUTOR, lambda: None)
    await asyncio.sleep(0)
    gc.collect()


def _turn_records(records: list[logging.LogRecord]) -> list[logging.LogRecord]:
    return [each for each in records if getattr(each, "event", "") == "assistant_turn"]


@pytest.mark.asyncio
class TestCheckOffTheLoop:
    """The event loop goes on serving while the check of an answer runs."""

    @_BOTH_WAYS
    async def test_another_coroutine_runs_while_the_check_does(self, hold, read):
        """
        GIVEN a number check that waits to be let go by another coroutine
        WHEN the turn is answered or streamed
        THEN that coroutine runs and lets it go, and the answer comes with its checks
        """
        held = hold()
        service = AssistantService(_settings(), _model(_say("It is 42.")))

        with patch.object(service_module, "_check_numbers", held):
            response, _ = await asyncio.gather(read(service), _release_after(held))

        assert held.released == [True]
        assert response.answer == "It is 42."
        assert response.checks.ungrounded_numbers == ["42"]

    async def test_two_checks_never_overlap_and_each_answers_its_own_turn(self):
        """
        GIVEN two turns, and a first number check that waits a moment for a second to join it
        WHEN one is answered and the other streamed at the same time
        THEN the second check starts only after the first has ended, both run in the check's
            own thread, and each response holds its own answer and its own checks
        """
        events: list[str] = []
        names: list[str] = []
        joined = threading.Event()

        def alone(text: str, grounds: list[str], ctx: AssistantContext) -> NumberCheck:
            events.append("start")
            names.append(threading.current_thread().name)
            if events.count("start") == 1:
                joined.wait(0.5)  # A second worker would start the other check meanwhile.
            else:
                joined.set()
            events.append("end")
            return _CHECK_NUMBERS(text, grounds, ctx)

        first = AssistantService(_settings(), _model(_say("It is 41.")))
        second = AssistantService(_settings(), _model(_say("It is 42 [9].")))

        with patch.object(service_module, "_check_numbers", alone):
            one, other = await asyncio.gather(_answered(first), _streamed(second))

        assert events == ["start", "end", "start", "end"]
        assert len(set(names)) == 1
        assert names[0].startswith("answer-check")
        assert (one.answer, one.checks.ungrounded_numbers) == ("It is 41.", ["41"])
        assert (one.checks.citations_valid, one.checks.unknown_citations) == (True, [])
        assert (other.answer, other.checks.ungrounded_numbers) == ("It is 42 [9].", ["42"])
        assert (other.checks.citations_valid, other.checks.unknown_citations) == (False, ["[9]"])

    @_BOTH_WAYS
    async def test_a_turn_whose_deadline_passes_during_the_check_is_still_answered(
        self, hold, read
    ):
        """
        GIVEN a turn with one second to run, and a number check let go only after that
        WHEN the turn is answered or streamed
        THEN it is answered, as the check has no deadline
        """
        held = hold()
        settings = _settings(assistant_turn_timeout_seconds=1.0)
        service = AssistantService(settings, _model(_say("It is the midpoint.")))

        with patch.object(service_module, "_check_numbers", held):
            response, _ = await asyncio.gather(read(service), _release_after(held, 1.1))

        assert held.released == [True]
        assert response.answer == "It is the midpoint."

    async def test_a_record_written_during_the_check_names_the_request_and_the_user(
        self, context_filter
    ):
        """
        GIVEN a request with an id and a user bound to its logging context
        WHEN the number check writes a log record
        THEN it is written in the check's thread and carries both
        """
        names: list[str] = []

        def logs(text: str, grounds: list[str], ctx: AssistantContext) -> NumberCheck:
            names.append(threading.current_thread().name)
            service_module.logger.warning("inside the check", extra={"event": "inside_check"})
            return _CHECK_NUMBERS(text, grounds, ctx)

        with (
            captured_log_records(SERVICE_LOGGER) as records,
            patch.object(service_module, "_check_numbers", logs),
        ):
            await asyncio.create_task(
                _as_a_request(_answered, AssistantService(_settings(), _model(_say("Yes."))))
            )

        (record,) = [r for r in records if getattr(r, "event", "") == "inside_check"]
        assert [name.startswith("answer-check") for name in names] == [True]
        assert (record.request_id, record.user_id) == ("request-1", "user-1")


@pytest.mark.asyncio
class TestTurnRecord:
    """A turn nobody leaves is recorded once."""

    @_BOTH_WAYS
    async def test_a_finished_turn_is_recorded_once_before_it_is_handed_over(self, read):
        """
        GIVEN a turn that nobody leaves
        WHEN its response arrives
        THEN its assistant_turn record is there already, and no second one follows
        """
        with captured_log_records(SERVICE_LOGGER) as records:
            await read(AssistantService(_settings(), _model(_say("Yes."))))
            assert len(_turn_records(records)) == 1
            await asyncio.sleep(0.05)

        assert len(_turn_records(records)) == 1


@pytest.mark.asyncio
class TestCallerLeavesDuringCheck:
    """A turn cancelled while its answer is checked gets no response and keeps its record."""

    @_BOTH_WAYS
    async def test_the_record_is_written_once_when_the_check_ends(
        self, hold, read, run, context_filter
    ):
        """
        GIVEN a turn whose number check is held, and the record of a turn that finished
        WHEN the task that reads the held turn is cancelled, and the check ends later
        THEN the cancellation is raised at once and the trace root run is closed with it, no
            record is written before the check ends, and then one with the fields and the cost
            of a finished turn, the request's id and user, and a duration up to that end
        """
        held = hold()
        with captured_log_records(SERVICE_LOGGER) as records:
            finished = AssistantService(_settings(), _model(_say("One two.")))
            await asyncio.create_task(_as_a_request(read, finished))
            (normal,) = _turn_records(records)
            records.clear()
            run.end_time, run.patched = None, 0  # The same fake run serves the next turn.

            with patch.object(service_module, "_check_numbers", held):
                left = AssistantService(_settings(), _model(_say("One two.")))
                await _leave_during_check(read, left, held)
                assert (run.error, run.outputs, run.patched) == ("CancelledError", None, 1)
                await asyncio.sleep(0.3)
                assert _turn_records(records) == []
                await _let_the_check_end(held)

        (late,) = _turn_records(records)
        assert held.released == [True]
        assert set(vars(late)) - _BARE_RECORD == set(vars(normal)) - _BARE_RECORD
        assert [getattr(late, key) for key in _COST] == [getattr(normal, key) for key in _COST]
        assert normal.total_tokens > 0
        assert late.streamed == normal.streamed
        assert type(late.ttft_ms) is type(normal.ttft_ms)
        assert (late.request_id, late.user_id) == ("request-1", "user-1")
        assert late.duration_ms >= 300
        assert run.patched == 1

    @_BOTH_WAYS
    async def test_a_check_that_fails_after_the_caller_left_is_logged_once(
        self, hold, read, caplog
    ):
        """
        GIVEN a turn whose number check is held and then raises
        WHEN the task that reads the turn is cancelled, and the check then ends
        THEN there is no turn record, one error names the failure's type and place and not its
            text, and nothing is reported to the event loop
        """
        held = hold(RuntimeError("late failure"))
        service = AssistantService(_settings(), _model(_say("One two.")))
        reported: list[dict[str, Any]] = []
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _loop, context: reported.append(context))

        with (
            captured_log_records(SERVICE_LOGGER) as records,
            patch.object(service_module, "_check_numbers", held),
        ):
            await _leave_during_check(read, service, held)
            caplog.clear()
            await _let_the_check_end(held)

        assert held.released == [True]
        (record,) = records
        assert record.levelname == "ERROR"
        assert (record.event, record.reason) == ("assistant_abandoned_check_failed", "RuntimeError")
        assert re.fullmatch(r"\S+\.py:\d+", record.where)
        assert "late failure" not in record.getMessage()
        assert record.exc_info is None
        assert [r for r in caplog.records if r.name != SERVICE_LOGGER] == []
        assert reported == []

    async def test_the_next_turn_is_checked_after_the_abandoned_one(self, hold):
        """
        GIVEN a turn cancelled while its check is held, and no other check held
        WHEN another turn is answered
        THEN its check waits for the abandoned one, it gets its own answer, and both turns
            are recorded
        """
        held = hold()
        first = AssistantService(_settings(), _model(_say("It is 41.")))
        second = AssistantService(_settings(), _model(_say("It is 42.")))
        calls: list[str] = []

        def first_held(text: str, grounds: list[str], ctx: AssistantContext) -> NumberCheck:
            calls.append(text)
            check = held if len(calls) == 1 else _CHECK_NUMBERS
            return check(text, grounds, ctx)

        with (
            captured_log_records(SERVICE_LOGGER) as records,
            patch.object(service_module, "_check_numbers", first_held),
        ):
            await _leave_during_check(_answered, first, held)
            following = asyncio.create_task(_answered(second))
            await asyncio.sleep(0.2)  # Time enough to be checked, were there a second worker.
            assert not following.done()
            held.release.set()
            response = await following

        assert response.answer == "It is 42."
        assert response.checks.ungrounded_numbers == ["42"]
        assert held.released == [True]
        assert len(_turn_records(records)) == 2


@pytest.mark.parametrize("failure", [None, RuntimeError("late failure")], ids=["returns", "raises"])
def test_a_loop_closed_before_the_check_ends_raises_nothing(hold, failure, caplog):
    """
    GIVEN a turn cancelled while its check is held, on a loop that is then closed
    WHEN the check ends
    THEN nothing is raised or logged
    """
    held = hold(failure)
    service = AssistantService(_settings(), _model(_say("One two.")))
    loop = asyncio.new_event_loop()

    with patch.object(service_module, "_check_numbers", held):
        try:
            loop.run_until_complete(_leave_during_check(_streamed, service, held))
        finally:
            loop.close()
        caplog.clear()
        held.release.set()
        assert held.left.wait(_HOLD_SECONDS)
        # One thread, so this returns once the check has handed its result over.
        service_module._CHECK_EXECUTOR.submit(lambda: None).result(_HOLD_SECONDS)

    assert held.released == [True]
    assert caplog.records == []

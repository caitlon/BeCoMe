"""Tests for where the check of a finished answer runs, and what that must not change.

The check is pure Python and can take more than a second, so the service runs it in a worker
thread. The tests hold the number check inside that thread and watch what the event loop does
meanwhile.
"""

import asyncio
import gc
import json
import os
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from api.assistant.agent import service as service_module
from api.assistant.agent.checks import NumberCheck
from api.assistant.agent.context import AssistantContext
from api.assistant.agent.service import AssistantService
from api.logging_config import ContextFilter
from api.logging_context import reset_request_id, set_request_id, set_user_id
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

_ROOT = Path(__file__).resolve().parents[5]
# How long a held check waits to be let go. A check that runs on the event loop holds up the
# coroutine that would let it go, so it waits this long and the test fails instead of hanging.
_HOLD_SECONDS = 5.0
_CHECK_NUMBERS = service_module._check_numbers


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


@pytest.mark.asyncio
class TestCheckOffTheLoop:
    """The event loop goes on serving while the check of an answer runs."""

    @_BOTH_WAYS
    async def test_another_coroutine_runs_while_the_check_does(self, read):
        """
        GIVEN a number check that waits to be let go by another coroutine
        WHEN the turn is answered or streamed
        THEN that coroutine runs and lets it go, and the answer comes with its checks
        """
        held = _HeldCheck()
        service = AssistantService(_settings(), _model(_say("It is 42.")))

        with patch.object(service_module, "_check_numbers", held):
            response, _ = await asyncio.gather(read(service), _release_after(held))

        assert held.released == [True]
        assert response.answer == "It is 42."
        assert response.checks.ungrounded_numbers == ["42"]

    async def test_two_checks_that_overlap_each_answer_their_own_turn(self):
        """
        GIVEN two turns, and a number check that goes on only once both are inside it
        WHEN one is answered and the other streamed at the same time
        THEN each response holds its own answer and its own checks
        """
        both = threading.Barrier(2, timeout=_HOLD_SECONDS)

        def meet(text: str, grounds: list[str], ctx: AssistantContext) -> NumberCheck:
            both.wait()
            return _CHECK_NUMBERS(text, grounds, ctx)

        first = AssistantService(_settings(), _model(_say("It is 41.")))
        second = AssistantService(_settings(), _model(_say("It is 42 [9].")))

        with patch.object(service_module, "_check_numbers", meet):
            one, other = await asyncio.gather(_answered(first), _streamed(second))

        assert (one.answer, one.checks.ungrounded_numbers) == ("It is 41.", ["41"])
        assert (one.checks.citations_valid, one.checks.unknown_citations) == (True, [])
        assert (other.answer, other.checks.ungrounded_numbers) == ("It is 42 [9].", ["42"])
        assert (other.checks.citations_valid, other.checks.unknown_citations) == (False, ["[9]"])

    @_BOTH_WAYS
    async def test_a_turn_whose_deadline_passes_during_the_check_is_still_answered(self, read):
        """
        GIVEN a turn with one second to run, and a number check let go only after that
        WHEN the turn is answered or streamed
        THEN it is answered, as the check has no deadline
        """
        held = _HeldCheck()
        settings = _settings(assistant_turn_timeout_seconds=1.0)
        service = AssistantService(settings, _model(_say("It is the midpoint.")))

        with patch.object(service_module, "_check_numbers", held):
            response, _ = await asyncio.gather(read(service), _release_after(held, 1.1))

        assert held.released == [True]
        assert response.answer == "It is the midpoint."

    async def test_a_record_written_during_the_check_names_the_request_and_the_user(self):
        """
        GIVEN a request with an id and a user bound to its logging context
        WHEN the number check writes a log record
        THEN it is written outside the event loop's thread and carries both
        """
        threads: list[threading.Thread] = []

        def logs(text: str, grounds: list[str], ctx: AssistantContext) -> NumberCheck:
            threads.append(threading.current_thread())
            service_module.logger.warning("inside the check", extra={"event": "inside_check"})
            return _CHECK_NUMBERS(text, grounds, ctx)

        context_filter = ContextFilter()
        service_module.logger.addFilter(context_filter)
        token = set_request_id("request-1")
        set_user_id("user-1")
        try:
            with (
                captured_log_records(SERVICE_LOGGER) as records,
                patch.object(service_module, "_check_numbers", logs),
            ):
                await _answered(AssistantService(_settings(), _model(_say("Yes."))))
        finally:
            reset_request_id(token)
            service_module.logger.removeFilter(context_filter)

        (record,) = [r for r in records if getattr(r, "event", "") == "inside_check"]
        assert threads != [threading.current_thread()]
        assert (record.request_id, record.user_id) == ("request-1", "user-1")


@pytest.mark.asyncio
class TestCallerLeavesDuringCheck:
    """A turn cancelled while its answer is checked ends like any other left in the middle."""

    @_BOTH_WAYS
    @pytest.mark.parametrize(
        "failure", [None, RuntimeError("late failure")], ids=["returns", "raises"]
    )
    async def test_it_gets_nothing_and_the_late_result_is_dropped_silently(
        self, read, failure, run, caplog
    ):
        """
        GIVEN a turn whose number check is held
        WHEN the task that reads the turn is cancelled, and the check then ends, with a
            result or with an exception
        THEN the cancellation is raised, the trace root run is closed with it, there is no
            assistant_turn record, and nothing is logged or reported to the loop afterwards
        """
        held = _HeldCheck(failure)
        service = AssistantService(_settings(), _model(_say("One two.")))
        loop = asyncio.get_running_loop()
        reported: list[dict[str, Any]] = []
        loop.set_exception_handler(lambda _loop, context: reported.append(context))

        with (
            captured_log_records(SERVICE_LOGGER) as records,
            patch.object(service_module, "_check_numbers", held),
        ):
            reader = asyncio.create_task(read(service))
            await _until(held.entered)
            reader.cancel()
            with pytest.raises(asyncio.CancelledError):
                await reader
            assert (run.error, run.outputs, run.patched) == ("CancelledError", None, 1)

            caplog.clear()
            held.release.set()
            await loop.shutdown_default_executor()  # Returns once the thread has ended.
            await asyncio.sleep(0)
            gc.collect()

        assert held.left.is_set()
        assert held.released == [True]
        assert records == []
        assert caplog.records == []
        assert reported == []
        assert run.patched == 1


# Run in a process of its own, where nothing has used the parsers before the import.
_CACHES_AFTER_IMPORT = """
import json

from mdurl import _decode, _encode

import api.assistant.agent.service
from api.assistant.agent import list_numbering
from api.assistant.agent.checks import find_ungrounded_numbers

blocks, inline = list_numbering._BLOCKS, list_numbering._MARKDOWN
rulers = [blocks.core.ruler, blocks.block.ruler, inline.core.ruler, inline.inline.ruler]
rulers.append(inline.inline.ruler2)


def state():
    return {
        "rulers": [ruler.__cache__ is not None for ruler in rulers],
        "encode": {key: len(table) for key, table in _encode.encode_cache.items()},
        "decode": {key: len(table) for key, table in _decode.decode_cache.items()},
    }


imported = state()
find_ungrounded_numbers(
    "# 2. **Plan** <http://a.example/%C3%A9?q=1>\\n\\n**3. [b](http://b.example/x y)**\\n\\n"
    "> 4. ![i](<c d>) <e@f.example>\\n\\n[r]: http://g.example/%20 'T'\\n",
    [],
)
print(json.dumps([imported, state()]))
"""


def test_the_import_fills_the_library_caches_that_two_threads_could_fill_at_once(tmp_path):
    """
    GIVEN a fresh process
    WHEN the service module is imported
    THEN the rule chains of both parsers and the encode and decode tables of mdurl are
        filled, and a check of an answer with links adds no table
    """
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell; sys.executable is trusted
        [sys.executable, "-c", _CACHES_AFTER_IMPORT],
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "PYTHONPATH": str(_ROOT),
            "SECRET_KEY": uuid.uuid4().hex,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    imported, used = json.loads(result.stdout)
    assert imported["rulers"] == [True] * 5
    for tables in (imported["encode"], imported["decode"]):
        assert tables, "no table"
        assert set(tables.values()) == {128}
    assert used == imported

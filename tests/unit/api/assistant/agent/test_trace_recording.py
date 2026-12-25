"""Tests for what a chat turn records in LangSmith, and how the runs are sent."""

import asyncio
import contextlib
import functools
import json
import threading
import time
import uuid
from unittest.mock import MagicMock, patch

import httpx
import langsmith as ls
import pytest
import requests
from langchain_core.messages import AIMessage
from langsmith.run_helpers import get_tracing_context

from api.assistant.agent import tracing
from api.assistant.agent.service import AssistantService
from api.assistant.errors import (
    AssistantNotFoundError,
    AssistantUnavailableError,
    AssistantUpstreamError,
)
from api.config import Settings
from api.exceptions import ProjectNotFoundError
from api.schemas.assistant import AssistantChatRequest, ChatTurn
from tests.shared.assistant_fakes import NoNetworkAdapter, ScriptedToolCallingModel
from tests.unit.api.assistant.agent import test_service as turns

_ENDPOINT = "https://eu.api.smith.langchain.com"
_API_KEY = "lsv2_test"  # pragma: allowlist secret
_AMBIENT_TRACING_VARIABLES = ["LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"]
# A turn that names no project, which is the only kind the rule records.
_start = functools.partial(tracing.start_turn, project_ids=())
# The client factory as the application has it, before a test replaces it.
_REAL_NEW_CLIENT = tracing._new_client


class _CapturingClient(ls.Client):
    """A real LangSmith client that keeps what it would send, as text, and sends nothing.

    It sends on the calling thread (``auto_batch_tracing=False``), so a body is there as soon
    as the call that made it returns. The session is closed to the network, so a request that
    slipped past ``request_with_retries`` would fail rather than leave the machine.

    :ivar bodies: The body of every request the client made, as text.
    """

    def __init__(self, **kwargs):
        super().__init__(auto_batch_tracing=False, **kwargs)
        self.bodies: list[str] = []
        self.session.mount("http://", NoNetworkAdapter())
        self.session.mount("https://", NoNetworkAdapter())

    def request_with_retries(self, method, pathname, **kwargs):
        data = (kwargs.get("request_kwargs") or {}).get("data")
        if data is not None:
            self.bodies.append(data.decode() if isinstance(data, bytes) else str(data))
        return requests.Response()


class _QueuedClient(ls.Client):
    """The library's client as the application builds it, which queues and sends on a thread.

    Every request but the library's ``/info`` waits for ``gate`` and, with ``failing`` set,
    then raises. Nothing leaves the machine.

    :ivar gate: Requests wait for it to be set; set when the client is built.
    :ivar asked: Set once a request has been made.
    :ivar request_threads: The name of the thread that made each request.
    :ivar sent: The address of each request that went through.
    :ivar failing: Whether requests raise instead.
    """

    def __init__(self, **kwargs):
        # The library starts its thread inside its constructor, so these come first.
        self.gate = threading.Event()
        self.gate.set()
        self.asked = threading.Event()
        self.request_threads: list[str] = []
        self.sent: list[str] = []
        self.failing = False
        super().__init__(**kwargs)
        self.session.mount("http://", NoNetworkAdapter())
        self.session.mount("https://", NoNetworkAdapter())

    def request_with_retries(self, method, pathname, **kwargs):
        if pathname.endswith("/info"):
            return requests.Response()
        self.request_threads.append(threading.current_thread().name)
        self.asked.set()
        self.gate.wait(10)
        if self.failing:
            raise ls.utils.LangSmithConnectionError("LangSmith is down")
        self.sent.append(pathname)
        return requests.Response()


@pytest.fixture(autouse=True)
def _isolated_tracing(monkeypatch, tmp_path):
    """Keep every test away from the repository's .env, the shell and the shared client.

    The library reads its environment variables through a cache, so it is cleared
    before and after each test: a value set by one test must not outlive it. A client
    the code under test builds is the offline one; a test that patches ``_new_client``
    itself replaces it.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tracing, "_new_client", _CapturingClient)
    for name in (
        "ASSISTANT_LANGSMITH_ENABLED",
        "ASSISTANT_LANGSMITH_API_KEY",
        "ASSISTANT_LANGSMITH_ENDPOINT",
        "ASSISTANT_LANGSMITH_PROJECT",
        *_AMBIENT_TRACING_VARIABLES,
        "LANGSMITH_TRACING_V2",
        "LANGCHAIN_TRACING",
        "LANGSMITH_ENDPOINT",
        "LANGSMITH_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    tracing.shutdown_tracing()
    ls.utils.get_env_var.cache_clear()
    yield
    tracing.shutdown_tracing()
    ls.utils.get_env_var.cache_clear()


def _settings(**overrides) -> Settings:
    base = {
        "secret_key": "test-secret-key-for-ci",  # pragma: allowlist secret
        "assistant_langsmith_enabled": False,
        "assistant_langsmith_api_key": None,
        "assistant_langsmith_endpoint": _ENDPOINT,
        "assistant_langsmith_project": "become-assistant-local",
    }
    base.update(overrides)
    return Settings(**base)


def _enabled_settings(**overrides) -> Settings:
    return _settings(
        assistant_langsmith_enabled=True, assistant_langsmith_api_key=_API_KEY, **overrides
    )


@pytest.fixture
def asked(monkeypatch) -> list[str]:
    """Note every run any LangSmith client is asked for, before it can be queued or sent."""
    calls: list[str] = []

    def noting(method):
        def noted(self, *args, **kwargs):
            calls.append(method.__name__)
            return method(self, *args, **kwargs)

        return noted

    for name in ("create_run", "update_run"):
        monkeypatch.setattr(ls.Client, name, noting(getattr(ls.Client, name)))
    return calls


class TestDisabledScope:
    """With the setting off, nothing is traced, whatever the environment says."""

    def test_builds_no_client(self):
        """
        GIVEN tracing switched off in the settings
        WHEN a scope is entered
        THEN no LangSmith client is built
        """
        with patch.object(tracing, "_new_client") as client_cls, tracing.tracing_scope(_settings()):
            pass

        client_cls.assert_not_called()

    @pytest.mark.parametrize("variable", _AMBIENT_TRACING_VARIABLES)
    def test_traces_nothing_even_when_the_environment_switches_tracing_on(
        self, variable, monkeypatch
    ):
        """
        GIVEN the process environment carries a tracing switch set to true, and the
            setting is off
        WHEN the library is asked inside the scope whether tracing is enabled
        THEN it says no, though it says yes outside the scope
        """
        monkeypatch.setenv(variable, "true")
        ls.utils.get_env_var.cache_clear()
        assert ls.utils.tracing_is_enabled() is True

        with tracing.tracing_scope(_settings()):
            inside = ls.utils.tracing_is_enabled()

        assert inside is False
        assert ls.utils.tracing_is_enabled() is True

    def test_an_error_inside_the_scope_propagates(self):
        """
        GIVEN a scope with tracing off
        WHEN the body raises
        THEN the error reaches the caller
        """
        with pytest.raises(RuntimeError, match="boom"), tracing.tracing_scope(_settings()):
            raise RuntimeError("boom")


class TestEnabledScope:
    """With the setting on, a recorded turn's scope runs against the configured endpoint."""

    def test_turns_tracing_on_inside_the_scope_only(self):
        """
        GIVEN a recorded turn
        WHEN the library is asked whether tracing is enabled, inside and outside its scope
        THEN it says yes inside and no outside
        """
        settings = _enabled_settings()
        turn = _start(settings, "q")

        with tracing.tracing_scope(settings, parent=turn):
            inside = ls.utils.tracing_is_enabled()

        assert inside is True
        assert ls.utils.tracing_is_enabled() is False

    @pytest.mark.parametrize("variable", _AMBIENT_TRACING_VARIABLES)
    def test_a_scope_without_a_recorded_turn_records_nothing(self, variable, monkeypatch, asked):
        """
        GIVEN the setting on, a tracing switch set to true in the process environment, and no
            recorded turn
        WHEN a traced block and a chat model run inside a scope
        THEN no LangSmith client is asked to create or update a run
        """
        monkeypatch.setenv(variable, "true")
        ls.utils.get_env_var.cache_clear()

        with tracing.tracing_scope(_enabled_settings()):
            with ls.trace("child", inputs={"a": "typed text"}):
                pass
            ScriptedToolCallingModel(responses=[AIMessage(content="a")]).invoke("typed text")

        assert asked == []

    def test_uses_the_settings_and_not_the_ambient_environment(self, monkeypatch):
        """
        GIVEN an environment that names another LangSmith endpoint and key
        WHEN the scope of a recorded turn is entered
        THEN the client in the tracing context carries the endpoint and key of the
            settings, and the project is the configured one
        """
        monkeypatch.setenv("LANGSMITH_ENDPOINT", "https://ambient.example")
        monkeypatch.setenv("LANGSMITH_API_KEY", "ambient-key")
        ls.utils.get_env_var.cache_clear()
        settings = _enabled_settings(assistant_langsmith_project="local-proj")
        turn = _start(settings, "q")

        with tracing.tracing_scope(settings, parent=turn):
            context = get_tracing_context()

        assert context["client"].api_url == _ENDPOINT
        assert context["client"].api_key == _API_KEY
        assert context["project_name"] == "local-proj"

    def test_builds_one_client_for_the_whole_process(self):
        """
        GIVEN tracing switched on
        WHEN the scopes of a recorded turn are entered one after the other
        THEN one client was built and both scopes used it
        """
        fake_client = MagicMock()
        clients = []
        settings = _enabled_settings()
        with patch.object(tracing, "_new_client", return_value=fake_client) as client_cls:
            turn = _start(settings, "q")
            for _ in range(2):
                with tracing.tracing_scope(settings, parent=turn):
                    clients.append(get_tracing_context()["client"])

        client_cls.assert_called_once()
        assert clients == [fake_client, fake_client]

    def test_an_error_inside_the_scope_propagates(self):
        """
        GIVEN the scope of a recorded turn
        WHEN the body raises
        THEN the error reaches the caller
        """
        settings = _enabled_settings()
        turn = _start(settings, "q")

        with (
            pytest.raises(RuntimeError, match="boom"),
            tracing.tracing_scope(settings, parent=turn),
        ):
            raise RuntimeError("boom")


class TestSharedClient:
    """The client is the library's own, built from the key and the endpoint of the settings."""

    def test_is_the_librarys_client_with_the_key_and_the_endpoint_only(self, monkeypatch):
        """
        GIVEN tracing switched on
        WHEN the shared client is built
        THEN it is a langsmith.Client given the key and the endpoint of the settings and
            nothing else, so it keeps the library's queue and background thread
        """
        monkeypatch.setattr(tracing, "_new_client", _REAL_NEW_CLIENT)

        with patch.object(ls, "Client") as client_cls:
            client = tracing._shared_client(_enabled_settings())

        client_cls.assert_called_once_with(api_key=_API_KEY, api_url=_ENDPOINT)
        assert client is client_cls.return_value


class TestTurnRun:
    """The root run of a turn exists only with tracing on, and is closed once."""

    def test_no_run_is_opened_with_tracing_off(self):
        """
        GIVEN tracing switched off in the settings
        WHEN a turn is started
        THEN there is no run and no client was built
        """
        with patch.object(tracing, "_new_client") as client_cls:
            run = _start(_settings(), "question")

        assert run is None
        client_cls.assert_not_called()

    def test_the_run_is_posted_with_the_question_in_the_configured_project(self):
        """
        GIVEN tracing switched on for a project
        WHEN a turn is started
        THEN the shared client was asked to create a root run named assistant_turn with the
            question as input, in that project
        """
        client = MagicMock()
        with patch.object(tracing, "_new_client", return_value=client):
            run = _start(_enabled_settings(assistant_langsmith_project="p"), "why?")

        assert run is not None
        (call,) = client.create_run.call_args_list
        assert call.kwargs["name"] == "assistant_turn"
        assert call.kwargs["inputs"] == {"question": "why?"}
        assert call.kwargs["session_name"] == "p"
        assert "parent_run_id" not in call.kwargs

    def test_a_run_is_closed_once(self):
        """
        GIVEN a started turn that was closed with an answer
        WHEN it is closed again with an error
        THEN it was patched once and kept the answer
        """
        client = MagicMock()
        with patch.object(tracing, "_new_client", return_value=client):
            run = _start(_enabled_settings(), "q")
            tracing.end_turn(run, outputs={"answer": "a"})
            tracing.end_turn(run, error="Late")

        assert run.outputs == {"answer": "a"}
        assert run.error is None
        client.update_run.assert_called_once()

    def test_closing_no_run_does_nothing(self):
        """
        GIVEN a turn with tracing off, so no run
        WHEN it is closed
        THEN nothing happens
        """
        tracing.end_turn(None, error="Boom")

    @pytest.mark.parametrize(
        "project_ids",
        [
            (uuid.UUID(turns.PROJECT_ID), None),
            (None, turns.PROJECT_ID),
            (uuid.UUID(turns.PROJECT_ID), turns.PROJECT_ID),
            (None, ""),
        ],
        ids=["in the request", "in the context", "in both", "blank"],
    )
    def test_a_turn_that_names_a_project_opens_no_run(self, project_ids, asked):
        """
        GIVEN tracing switched on in the workflow mode
        WHEN a turn is started whose request or context names a project
        THEN there is no run and no client was asked for one
        """
        run = tracing.start_turn(_enabled_settings(), "question", project_ids=project_ids)

        assert run is None
        assert asked == []

    @pytest.mark.parametrize("mode", ["hybrid", "agent"])
    def test_a_turn_in_a_mode_with_tools_opens_no_run(self, mode, asked):
        """
        GIVEN tracing switched on in a mode whose tools may read a project
        WHEN a turn that names no project is started
        THEN there is no run and no client was asked for one
        """
        run = _start(_enabled_settings(assistant_mode=mode), "question")

        assert run is None
        assert asked == []

    def test_a_block_that_ends_without_closing_the_run_closes_it(self):
        """
        GIVEN a started turn
        WHEN its block ends without an error and without a call of end_turn
        THEN the run was patched once, with no outputs and no error
        """
        client = MagicMock()
        with patch.object(tracing, "_new_client", return_value=client):
            run = _start(_enabled_settings(), "q")

        with tracing.ending_turn(run):
            pass

        assert run.end_time is not None
        assert not run.outputs
        assert run.error is None
        client.update_run.assert_called_once()

    @pytest.mark.parametrize("error", [GeneratorExit, asyncio.CancelledError, RuntimeError])
    def test_a_block_that_ends_with_an_error_closes_the_run_with_its_name_once(self, error):
        """
        GIVEN a started turn
        WHEN its block is left by a closed generator, a cancellation or an ordinary error
        THEN the run was patched once, with the exception's name, and the exception goes on
        """
        client = MagicMock()
        with patch.object(tracing, "_new_client", return_value=client):
            run = _start(_enabled_settings(), "q")

        with pytest.raises(error), tracing.ending_turn(run):
            raise error()

        assert run.error == error.__name__
        client.update_run.assert_called_once()


class TestSending:
    """The library sends the runs from its own thread: no turn waits for it or fails with it."""

    @pytest.fixture
    def queued(self):
        """Build the shared client as a queued one and list the clients built."""
        clients: list[_QueuedClient] = []

        def build(**kwargs):
            clients.append(_QueuedClient(**kwargs))
            return clients[-1]

        with patch.object(tracing, "_new_client", build):
            yield clients
            for client in clients:
                client.gate.set()
            tracing.shutdown_tracing()

    def test_a_run_goes_out_while_the_turn_is_still_running(self, queued):
        """
        GIVEN a recorded turn
        WHEN it has started and not ended
        THEN the library's thread has already made a request for it
        """
        run = _start(_enabled_settings(), "q")

        (client,) = queued
        assert client.asked.wait(10)
        assert run.end_time is None
        assert threading.current_thread().name not in client.request_threads

    def test_a_slow_langsmith_holds_up_neither_the_turn_nor_its_end(self, queued):
        """
        GIVEN a client whose requests do not return for ten seconds
        WHEN a turn is started, runs a step and ends
        THEN every call returned long before that, with no request finished and none made on
            the caller's thread
        """
        settings = _enabled_settings()
        tracing._shared_client(settings)
        (client,) = queued
        client.gate.clear()
        started = time.monotonic()

        run = _start(settings, "q")
        with tracing.tracing_scope(settings, parent=run), ls.trace("child", inputs={"a": 1}):
            pass
        tracing.end_turn(run, outputs={"answer": "a"})

        assert time.monotonic() - started < 3
        assert run.end_time is not None
        assert client.sent == []
        assert threading.current_thread().name not in client.request_threads

    @pytest.mark.asyncio
    @pytest.mark.parametrize("how", ["answer", "stream"])
    async def test_a_failing_send_never_reaches_the_turn(self, how, queued):
        """
        GIVEN a LangSmith that refuses every request
        WHEN a recorded turn is answered and tracing is shut down
        THEN the turn and the shutdown raise nothing, and requests were tried
        """
        model = ScriptedToolCallingModel(responses=[AIMessage(content="One two three.")])
        service = AssistantService(_recorded_settings(), model)
        tracing._shared_client(_enabled_settings())
        (client,) = queued
        client.failing = True

        await _take_turn(
            how, service, _chat_request("q", project=False), _turn_context(project=False)
        )
        tracing.shutdown_tracing()

        assert client.request_threads
        assert client.sent == []


class TestShutdownTracing:
    """The application flushes the shared client on the way down."""

    def test_flushes_and_drops_the_shared_client(self):
        """
        GIVEN a recorded turn that built the shared client
        WHEN tracing is shut down and another turn is recorded
        THEN the first client was flushed once, and the new turn built a second client
        """
        first, second = MagicMock(), MagicMock()
        with patch.object(tracing, "_new_client", side_effect=[first, second]) as client_cls:
            _start(_enabled_settings(), "q")

            tracing.shutdown_tracing()

            first.cleanup.assert_called_once_with(timeout=tracing._FLUSH_TIMEOUT_SECONDS)
            turn = _start(_enabled_settings(), "q")
            with tracing.tracing_scope(_enabled_settings(), parent=turn):
                assert get_tracing_context()["client"] is second

        assert client_cls.call_count == 2

    def test_does_nothing_when_no_client_was_built(self):
        """
        GIVEN a process that never traced
        WHEN tracing is shut down, twice
        THEN nothing is built and nothing fails
        """
        with patch.object(tracing, "_new_client") as client_cls:
            tracing.shutdown_tracing()
            tracing.shutdown_tracing()

        client_cls.assert_not_called()

    def test_flushes_a_client_only_once(self):
        """
        GIVEN a recorded turn that built the shared client
        WHEN tracing is shut down twice
        THEN the client was flushed once
        """
        client = MagicMock()
        with patch.object(tracing, "_new_client", return_value=client):
            _start(_enabled_settings(), "q")

            tracing.shutdown_tracing()
            tracing.shutdown_tracing()

        client.cleanup.assert_called_once()

    @staticmethod
    def _queued_turn() -> _QueuedClient:
        """Record a whole turn with a queued client whose requests are held, and return it."""
        built: list[_QueuedClient] = []

        def build(**kwargs):
            built.append(_QueuedClient(**kwargs))
            built[-1].gate.clear()
            return built[-1]

        with patch.object(tracing, "_new_client", build):
            run = _start(_enabled_settings(), "q")
            tracing.end_turn(run, outputs={"answer": "a"})
        return built[0]

    def test_sends_what_is_queued_before_it_returns(self):
        """
        GIVEN a turn whose runs are still queued
        WHEN tracing is shut down, with the requests let through a moment later
        THEN nothing of the turn is left unsent when the shutdown returns
        """
        client = self._queued_turn()
        threading.Timer(0.2, client.gate.set).start()

        tracing.shutdown_tracing()

        assert client.sent
        assert client.tracing_queue.unfinished_tasks == 0

    def test_waits_no_longer_than_the_flush_timeout(self, monkeypatch):
        """
        GIVEN a turn whose requests do not return, and a short flush timeout
        WHEN tracing is shut down
        THEN the shutdown returns with the runs unsent
        """
        monkeypatch.setattr(tracing, "_FLUSH_TIMEOUT_SECONDS", 0.2)
        client = self._queued_turn()
        started = time.monotonic()

        tracing.shutdown_tracing()

        waited = time.monotonic() - started
        sent = list(client.sent)
        client.gate.set()
        assert waited < 5
        assert sent == []


class _DownModel(ScriptedToolCallingModel):
    """A chat model whose server is down."""

    def _generate(self, messages, *args, **kwargs):
        raise httpx.ConnectError("the model server went away")

    async def _astream(self, messages, *args, **kwargs):
        raise httpx.ConnectError("the model server went away")
        yield  # pragma: no cover


class _HangingModel(ScriptedToolCallingModel):
    """A chat model that never replies; ``entered`` is set when a call has reached it."""

    entered: asyncio.Event

    async def _agenerate(self, messages, *args, **kwargs):
        self.entered.set()
        await asyncio.sleep(30)

    async def _astream(self, messages, *args, **kwargs):
        self.entered.set()
        await asyncio.sleep(30)
        yield  # pragma: no cover


def _turn_context(
    *,
    project: bool,
    search_failure: Exception | None = None,
    barrier: asyncio.Barrier | None = None,
):
    """Build a turn's context whose search asks a chat model first, as query translation does."""
    ctx = turns._ctx(
        project_id=turns.PROJECT_ID if project else None,
        result=turns._result(),
        opinions=[turns._opinion()],
    )

    async def search(query: str):
        if barrier is not None:
            await asyncio.wait_for(barrier.wait(), 10)
        await ScriptedToolCallingModel(responses=[AIMessage(content="translated")]).ainvoke(query)
        if search_failure is not None:
            raise search_failure
        return [turns._chunk()]

    ctx.retriever.search.side_effect = search
    return ctx


def _chat_request(
    message: str, *, project: bool, history: list[ChatTurn] | None = None
) -> AssistantChatRequest:
    return AssistantChatRequest(
        message=message,
        history=history or [],
        project_id=turns.PROJECT_ID if project else None,
    )


async def _take_turn(how: str, service: AssistantService, request, ctx) -> None:
    """Answer one turn as ``/chat`` does (``answer``) or as ``/chat/stream`` does."""
    if how == "answer":
        await service.answer(request, ctx)
        return
    turn = await service.prepare(request, ctx)
    async for _ in service.stream(turn):
        pass


def _recorded_settings(mode: str = "workflow", **overrides) -> Settings:
    return turns._settings(
        mode,
        assistant_langsmith_enabled=True,
        assistant_langsmith_api_key=_API_KEY,
        **overrides,
    )


@pytest.fixture
def capturing():
    """List the capturing clients the turns build."""
    clients: list[_CapturingClient] = []

    def build(**kwargs):
        clients.append(_CapturingClient(**kwargs))
        return clients[-1]

    with patch.object(tracing, "_new_client", build):
        yield clients


@pytest.mark.asyncio
class TestWhatATurnRecords:
    """Only a workflow turn that names no project reaches LangSmith."""

    @pytest.mark.parametrize("how", ["answer", "stream"])
    @pytest.mark.parametrize(
        ("ending", "raised"),
        [
            ("answers", None),
            ("search fails", AssistantUnavailableError),
            ("project fetch fails", AssistantUpstreamError),
            ("model fails", AssistantUnavailableError),
            ("times out", AssistantUnavailableError),
            ("project refused", ProjectNotFoundError),
        ],
    )
    async def test_a_project_turn_makes_no_run_however_it_ends(self, how, ending, raised, asked):
        """
        GIVEN tracing on in the workflow mode, a turn that names a project, and a search that
            asks a chat model for a translation
        WHEN the turn answers, fails, times out or is refused
        THEN no LangSmith client is asked to create or update a run, for the translation and
            the search included
        """
        # GIVEN
        overrides = {"assistant_turn_timeout_seconds": 0.2} if ending == "times out" else {}
        ctx = _turn_context(
            project=True,
            search_failure=httpx.ConnectError("refused") if ending == "search fails" else None,
        )
        if ending == "project fetch fails":
            ctx.client.get_project.side_effect = AssistantUpstreamError("bad")
        if ending == "project refused":
            ctx.client.get_project.side_effect = AssistantNotFoundError("gone")
        model: ScriptedToolCallingModel = ScriptedToolCallingModel(
            responses=[AIMessage(content="One two three.")]
        )
        if ending == "model fails":
            model = _DownModel(responses=[])
        if ending == "times out":
            model = _HangingModel(responses=[], entered=asyncio.Event())
        service = AssistantService(_recorded_settings(**overrides), model)

        # WHEN
        outcome = pytest.raises(raised) if raised else contextlib.nullcontext()
        with outcome:
            await _take_turn(how, service, _chat_request("ALPHA question", project=True), ctx)

        # THEN
        assert asked == []

    @pytest.mark.parametrize(
        ("in_request", "in_context"), [(True, False), (False, True)], ids=["request", "context"]
    )
    async def test_a_project_named_in_one_place_is_enough(self, in_request, in_context, asked):
        """
        GIVEN a turn whose project stands only in the request, or only in the context
        WHEN it is answered
        THEN no LangSmith client is asked to create or update a run
        """
        model = ScriptedToolCallingModel(responses=[AIMessage(content="One two three.")])
        service = AssistantService(_recorded_settings(), model)

        await service.answer(
            _chat_request("ALPHA question", project=in_request),
            _turn_context(project=in_context),
        )

        assert asked == []

    @pytest.mark.parametrize("how", ["answer", "stream"])
    async def test_a_cancelled_project_turn_makes_no_run(self, how, asked):
        """
        GIVEN a project turn that is waiting for the model
        WHEN its task is cancelled
        THEN no LangSmith client is asked to create or update a run
        """
        model = _HangingModel(responses=[], entered=asyncio.Event())
        service = AssistantService(_recorded_settings(), model)
        task = asyncio.create_task(
            _take_turn(
                how,
                service,
                _chat_request("ALPHA question", project=True),
                _turn_context(project=True),
            )
        )
        await asyncio.wait_for(model.entered.wait(), 10)

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert asked == []

    async def test_a_project_stream_closed_in_the_middle_makes_no_run(self, asked):
        """
        GIVEN a project turn streamed up to its first piece
        WHEN the consumer closes the stream, as a dropped connection does
        THEN no LangSmith client is asked to create or update a run
        """
        model = ScriptedToolCallingModel(responses=[AIMessage(content="One two three.")])
        service = AssistantService(_recorded_settings(), model)
        turn = await service.prepare(
            _chat_request("ALPHA question", project=True), _turn_context(project=True)
        )
        items = service.stream(turn)
        first = await anext(items)

        await items.aclose()

        assert first.startswith("One")
        assert model.closed_early
        assert asked == []

    @pytest.mark.parametrize("how", ["answer", "stream"])
    @pytest.mark.parametrize("project", [True, False], ids=["project", "no project"])
    @pytest.mark.parametrize("mode", ["hybrid", "agent"])
    async def test_a_turn_in_a_mode_with_tools_makes_no_run(self, mode, project, how, asked):
        """
        GIVEN tracing on in a mode with tools, and a model that reads a project's opinions
            through the tool, whether the turn names the project or not
        WHEN the turn is answered
        THEN the opinions were read and no LangSmith client was asked for a run
        """
        model = turns._model(
            turns._call("get_project_opinions", project_id=turns.PROJECT_ID),
            turns._say("Done."),
        )
        ctx = _turn_context(project=project)
        service = AssistantService(_recorded_settings(mode), model)

        await _take_turn(how, service, _chat_request("ALPHA question", project=project), ctx)

        ctx.client.get_opinions.assert_awaited_once()
        assert asked == []

    @pytest.mark.parametrize("how", ["answer", "stream"])
    @pytest.mark.parametrize(
        ("question", "earlier", "answer"),
        [
            ("What is the compromise?", "What is the median?", "It is the midpoint."),
            ("Что такое компромисс?", "Что такое медиана?", "Это середина."),
        ],
        ids=["latin", "cyrillic"],
    )
    async def test_a_turn_without_a_project_is_recorded_whole(
        self, how, question, earlier, answer, capturing
    ):
        """
        GIVEN tracing on in the workflow mode and a turn that names no project, with an
            earlier question in its history
        WHEN it is answered
        THEN LangSmith gets the question, the history, the documents, the model calls and the
            answer
        """
        # GIVEN
        model = ScriptedToolCallingModel(responses=[AIMessage(content=answer)])
        history = [ChatTurn(role="user", content=earlier)]
        request = _chat_request(question, project=False, history=history)

        # WHEN
        await _take_turn(
            how,
            AssistantService(_recorded_settings(), model),
            request,
            _turn_context(project=False),
        )

        # THEN
        (client,) = capturing
        runs = [json.loads(body) for body in client.bodies]
        root = next(run for run in runs if run.get("name") == "assistant_turn")
        assert root["inputs"] == {"question": question}
        llm = [run for run in runs if run.get("run_type") == "llm" and "inputs" in run]
        assert len({run["id"] for run in llm}) == 2  # the translation and the answer
        assert earlier in json.dumps([run["inputs"] for run in llm], ensure_ascii=False)
        assert any(run.get("name") == "docs_search" for run in runs)
        assert turns._chunk().text.splitlines()[-1] in "\n".join(client.bodies)
        assert [
            run["outputs"]["answer"] for run in runs if "answer" in (run.get("outputs") or {})
        ] == [answer]

    @pytest.mark.parametrize("how", ["answer", "stream"])
    async def test_a_failed_turn_without_a_project_is_recorded_with_its_error(self, how, capturing):
        """
        GIVEN a turn that names no project and a model server that is down
        WHEN it is answered
        THEN LangSmith gets the question and the root run's error
        """
        service = AssistantService(_recorded_settings(), _DownModel(responses=[]))

        with pytest.raises(AssistantUnavailableError):
            await _take_turn(
                how,
                service,
                _chat_request("BRAVO question", project=False),
                _turn_context(project=False),
            )

        (client,) = capturing
        runs = [json.loads(body) for body in client.bodies]
        root = next(run for run in runs if run.get("name") == "assistant_turn")
        assert root["inputs"] == {"question": "BRAVO question"}
        assert any(
            run.get("id") == root["id"] and run.get("error") == "AssistantUnavailableError"
            for run in runs
        )

    async def test_only_the_turn_without_a_project_is_recorded_after_a_project_turn(
        self, capturing
    ):
        """
        GIVEN a process that has answered a project turn
        WHEN it then answers a turn that names no project
        THEN LangSmith got the second turn and nothing of the first
        """
        # A model each: a trace records the model's configuration, which for a scripted one
        # holds every reply it was given.
        for marker, project in (("ALPHA", True), ("BRAVO", False)):
            model = ScriptedToolCallingModel(responses=[AIMessage(content=f"{marker} answer.")])
            await AssistantService(_recorded_settings(), model).answer(
                _chat_request(f"{marker} question", project=project),
                _turn_context(project=project),
            )

        (client,) = capturing
        payload = "\n".join(client.bodies)
        assert "BRAVO question" in payload
        assert "BRAVO answer." in payload
        for part in ("ALPHA", "Novakova", "Hydrologist"):
            assert part not in payload

    async def test_of_two_turns_at_once_only_the_one_without_a_project_is_recorded(self, capturing):
        """
        GIVEN a project turn and a turn that names no project, both inside their search at
            the same moment
        WHEN both are answered
        THEN LangSmith got one trace, of the turn without a project
        """
        # GIVEN
        barrier = asyncio.Barrier(2)
        answered = [
            AssistantService(
                _recorded_settings(),
                ScriptedToolCallingModel(responses=[AIMessage(content=f"{marker} answer.")]),
            ).answer(
                _chat_request(f"{marker} question", project=project),
                _turn_context(project=project, barrier=barrier),
            )
            for marker, project in (("ALPHA", True), ("BRAVO", False))
        ]

        # WHEN
        await asyncio.gather(*answered)

        # THEN
        (client,) = capturing
        runs = [json.loads(body) for body in client.bodies]
        assert len({run["trace_id"] for run in runs if "trace_id" in run}) == 1
        payload = "\n".join(client.bodies)
        assert "BRAVO question" in payload
        for part in ("ALPHA", "Novakova", "Hydrologist"):
            assert part not in payload


@pytest.mark.asyncio
class TestTheRunsOfARecordedTurn:
    """The runs of a turn close with it, and streamed tokens travel in none of them."""

    @staticmethod
    def _root_ends(client: _CapturingClient) -> list[dict]:
        """The bodies that closed the root run."""
        runs = [json.loads(body) for body in client.bodies]
        root = next(run for run in runs if run.get("name") == "assistant_turn")
        return [run for run in runs if run["id"] == root["id"] and run is not root]

    @pytest.mark.parametrize("how", ["answer", "stream"])
    async def test_a_cancelled_turn_closes_its_root_run_once(self, how, capturing):
        """
        GIVEN a turn that names no project and is waiting for the model
        WHEN its task is cancelled
        THEN the root run was closed once, with CancelledError as its error
        """
        model = _HangingModel(responses=[], entered=asyncio.Event())
        service = AssistantService(_recorded_settings(), model)
        task = asyncio.create_task(
            _take_turn(
                how, service, _chat_request("q", project=False), _turn_context(project=False)
            )
        )
        await asyncio.wait_for(model.entered.wait(), 10)

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        (client,) = capturing
        assert [end.get("error") for end in self._root_ends(client)] == ["CancelledError"]

    async def test_a_turn_cancelled_while_it_is_prepared_closes_its_root_run(self, capturing):
        """
        GIVEN a turn that names no project and is waiting for its search
        WHEN its task is cancelled
        THEN the root run was closed once, with CancelledError as its error
        """
        entered = asyncio.Event()

        async def search(query: str):
            entered.set()
            await asyncio.sleep(30)

        ctx = _turn_context(project=False)
        ctx.retriever.search.side_effect = search
        service = AssistantService(_recorded_settings(), ScriptedToolCallingModel(responses=[]))
        task = asyncio.create_task(service.prepare(_chat_request("q", project=False), ctx))
        await asyncio.wait_for(entered.wait(), 10)

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        (client,) = capturing
        assert [end.get("error") for end in self._root_ends(client)] == ["CancelledError"]

    async def test_a_stream_closed_in_the_middle_closes_its_root_run_once(self, capturing):
        """
        GIVEN a turn that names no project, streamed up to its first piece
        WHEN the consumer closes the stream, as a dropped connection does
        THEN the root run was closed once, with GeneratorExit as its error
        """
        model = ScriptedToolCallingModel(responses=[AIMessage(content="One two three.")])
        service = AssistantService(_recorded_settings(), model)
        turn = await service.prepare(
            _chat_request("q", project=False), _turn_context(project=False)
        )
        items = service.stream(turn)
        await anext(items)

        await items.aclose()

        (client,) = capturing
        assert [end.get("error") for end in self._root_ends(client)] == ["GeneratorExit"]

    async def test_the_events_of_a_streamed_answer_carry_no_token_text(self, capturing):
        """
        GIVEN a recorded turn whose answer is streamed
        WHEN it has been sent
        THEN its runs hold events of new tokens, and none of them holds the token
        """
        model = ScriptedToolCallingModel(responses=[AIMessage(content="One two three.")])

        await _take_turn(
            "stream",
            AssistantService(_recorded_settings(), model),
            _chat_request("q", project=False),
            _turn_context(project=False),
        )

        (client,) = capturing
        tokens = [
            event
            for body in client.bodies
            for event in json.loads(body).get("events") or []
            if event.get("name") == "new_token"
        ]
        assert tokens
        assert all("kwargs" not in event for event in tokens)

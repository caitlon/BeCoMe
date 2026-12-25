"""Tests for the LangSmith tracing scope, a no-op unless explicitly enabled."""

import asyncio
import contextlib
import functools
import json
import logging
import threading
import uuid
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import httpx
import langsmith as ls
import pytest
import requests
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from langsmith.run_helpers import get_tracing_context

from api.assistant.agent import tracing
from api.assistant.agent.masking import TurnRoster
from api.assistant.agent.service import AssistantService
from api.assistant.agent.tools import render_opinions
from api.assistant.errors import (
    AssistantNotFoundError,
    AssistantUnavailableError,
    AssistantUpstreamError,
)
from api.assistant.views import OpinionView
from api.config import Settings
from api.exceptions import ProjectNotFoundError
from api.schemas.assistant import AssistantChatRequest, ChatTurn
from tests.shared.assistant_fakes import NoNetworkAdapter, ScriptedToolCallingModel
from tests.shared.helpers import captured_log_records
from tests.shared.timing import assert_linear_time
from tests.unit.api.assistant.agent import test_service as turns

_ENDPOINT = "https://eu.api.smith.langchain.com"
_API_KEY = "lsv2_test"  # pragma: allowlist secret
_AMBIENT_TRACING_VARIABLES = ["LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"]
# A turn that names no project, which is the only kind the rule records.
_start = functools.partial(tracing.start_turn, project_ids=())


@pytest.fixture(autouse=True)
def _isolated_tracing(monkeypatch, tmp_path):
    """Keep every test away from the repository's .env, the shell and the shared client.

    The library reads its environment variables through a cache, so it is cleared
    before and after each test: a value set by one test must not outlive it. A client
    the code under test builds is the offline one; a test that patches ``_new_client``
    itself replaces it.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tracing, "_new_client", _offline_client)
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


def _offline_client(**kwargs) -> tracing.MaskingClient:
    """Build a real client that cannot reach LangSmith, with no background batch thread.

    The library asks its endpoint for ``/info`` the first time it needs it, and sends
    batches from a thread, so a real client built from the settings would look the host
    up during some later test. The adapter fails such a request before it leaves.
    """
    session = requests.Session()
    session.mount("http://", NoNetworkAdapter())
    session.mount("https://", NoNetworkAdapter())
    return tracing.MaskingClient(session=session, auto_batch_tracing=False, **kwargs)


def _opinion(name: str) -> OpinionView:
    return OpinionView(
        expert_name=name,
        position="Hydrologist",
        lower_bound=37.0,
        peak=42.0,
        upper_bound=47.0,
        centroid=42.0,
    )


def _enabled_settings(**overrides) -> Settings:
    return _settings(
        assistant_langsmith_enabled=True, assistant_langsmith_api_key=_API_KEY, **overrides
    )


@pytest.fixture
def asked(monkeypatch) -> list[str]:
    """Note every run any LangSmith client is asked for, before it can be held or dropped."""
    calls: list[str] = []

    def noting(method):
        def noted(self, *args, **kwargs):
            calls.append(method.__name__)
            return method(self, *args, **kwargs)

        return noted

    for client_class in (ls.Client, tracing.MaskingClient):
        for name in ("create_run", "update_run"):
            monkeypatch.setattr(client_class, name, noting(getattr(client_class, name)))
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
        turn = _start(settings, "q", TurnRoster())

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
        turn = _start(settings, "q", TurnRoster())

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
            turn = _start(settings, "q", TurnRoster())
            for _ in range(2):
                with tracing.tracing_scope(settings, parent=turn):
                    clients.append(get_tracing_context()["client"])

        client_cls.assert_called_once()
        assert client_cls.call_args.kwargs["api_key"] == _API_KEY
        assert client_cls.call_args.kwargs["api_url"] == _ENDPOINT
        assert clients == [fake_client, fake_client]

    def test_an_error_inside_the_scope_propagates(self):
        """
        GIVEN the scope of a recorded turn
        WHEN the body raises
        THEN the error reaches the caller
        """
        settings = _enabled_settings()
        turn = _start(settings, "q", TurnRoster())

        with (
            pytest.raises(RuntimeError, match="boom"),
            tracing.tracing_scope(settings, parent=turn),
        ):
            raise RuntimeError("boom")


class TestAnonymizer:
    """The shared client masks expert names in opinion blocks, wherever they sit in a run."""

    @staticmethod
    def _anonymizer():
        """Build the shared client with the library's class patched and return its anonymizer."""
        with patch.object(tracing, "_new_client") as client_cls:
            tracing._shared_client(_enabled_settings())
        return client_cls.call_args.kwargs["anonymizer"]

    def test_masks_a_block_nested_in_lists_and_dicts(self):
        """
        GIVEN a run payload that holds an opinions block three levels down, in a list of
            messages, next to a question that names the same person
        WHEN the client's anonymizer is applied
        THEN the block's names are replaced, the question and the numbers are not
        """
        block = render_opinions([_opinion("Alice Novak"), _opinion("Bob Dvorak")])
        payload = {
            "messages": [
                [{"kwargs": {"content": "Why is Alice Novak far from the rest?"}}],
                [{"kwargs": {"content": f"Context:\n{block}"}}],
            ],
            "metadata": {"note": "plain"},
        }

        masked = self._anonymizer()(payload)

        assert (
            masked["messages"][0][0]["kwargs"]["content"] == "Why is Alice Novak far from the rest?"
        )
        content = masked["messages"][1][0]["kwargs"]["content"]
        assert "Alice" not in content
        assert "Bob" not in content
        assert "- Expert 1: lower=37.00" in content
        assert "- Expert 2: lower=37.00" in content
        assert masked["metadata"] == {"note": "plain"}

    def test_masks_a_block_deeper_than_the_librarys_default_depth(self):
        """
        GIVEN a block eleven levels down, below the depth the library searches by default
        WHEN the client's anonymizer is applied
        THEN the block's names are replaced all the same
        """
        payload: object = render_opinions([_opinion("Alice Novak")])
        for _ in range(11):
            payload = {"inner": payload}

        masked = self._anonymizer()(payload)

        assert "Alice" not in str(masked)

    def test_leaves_a_payload_without_a_block_as_it_is(self):
        """
        GIVEN a payload with no opinions block
        WHEN the client's anonymizer is applied
        THEN it comes back equal
        """
        payload = {"question": "Why?", "items": ["a", 1, None]}

        assert self._anonymizer()(payload) == payload


class _CapturingClient(tracing.MaskingClient):
    """A real LangSmith client, anonymizer included, that keeps what it would send as text.

    The client sends on a worker thread, so ``bodies`` waits for the worker to go idle first.
    A test can close ``gate`` to hold every request until it opens it again.

    :ivar request_threads: The name of the thread that made each request, in order.
    :ivar gate: Requests wait for it to be set.
    """

    def __init__(self, **kwargs):
        super().__init__(auto_batch_tracing=False, **kwargs)
        self._bodies: list[str] = []
        self.request_threads: list[str] = []
        self.gate = threading.Event()
        self.gate.set()
        self.session.mount("http://", NoNetworkAdapter())
        self.session.mount("https://", NoNetworkAdapter())

    @property
    def bodies(self) -> list[str]:
        self.wait_idle(10)
        return self._bodies

    def request_with_retries(self, method, pathname, **kwargs):
        self.gate.wait(10)
        data = (kwargs.get("request_kwargs") or {}).get("data")
        if data is not None:
            self._bodies.append(data.decode() if isinstance(data, bytes) else str(data))
            self.request_threads.append(threading.current_thread().name)
        return requests.Response()


class TestErrorsAreMasked:
    """A name in the message of an exception that ends a run does not reach LangSmith."""

    def test_a_tool_that_raises_an_opinions_block_sends_no_name(self):
        """
        GIVEN the real anonymizing client and a tool that raises a ValueError whose message
            is a rendered opinions block, which LangChain stores in the run as repr(exc)
        WHEN the tool is invoked inside a turn's tracing scope, the error is raised, and the
            turn ends with a roster that never met the two experts
        THEN the run was sent with an error, and nothing sent, the error included, holds a
            name, while the placeholders and the numbers are there
        """
        block = render_opinions([_opinion("Alice Novak"), _opinion("Bob Dvorak")])

        @tool
        def failing_tool() -> str:
            """Fail with the opinions of a project."""
            raise ValueError(block)

        captured: list[_CapturingClient] = []

        def build(**kwargs):
            captured.append(_CapturingClient(**kwargs))
            return captured[-1]

        settings = _enabled_settings()
        with patch.object(tracing, "_new_client", build):
            turn = _start(settings, "q", TurnRoster())
            with (
                pytest.raises(ValueError, match="Number of opinions"),
                tracing.tracing_scope(settings, parent=turn),
            ):
                failing_tool.invoke({})
            tracing.end_turn(turn)
            tracing.shutdown_tracing()

        (client,) = captured
        runs = [json.loads(body) for body in client.bodies]
        errors = [run["error"] for run in runs if run.get("error")]
        assert errors
        payload = "\n".join(client.bodies)
        for name in ("Alice", "Novak", "Bob", "Dvorak"):
            assert name not in payload
        assert "Expert 1" in "\n".join(errors)
        assert "37.00" in payload


class TestTurnRun:
    """The root run of a turn exists only with tracing on, and is closed once."""

    def test_no_run_is_opened_with_tracing_off(self):
        """
        GIVEN tracing switched off in the settings
        WHEN a turn is started
        THEN there is no run and no client was built
        """
        with patch.object(tracing, "_new_client") as client_cls:
            run = _start(_settings(), "question", TurnRoster())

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
            run = _start(_enabled_settings(assistant_langsmith_project="p"), "why?", TurnRoster())

        assert run is not None
        (call,) = client.create_run.call_args_list
        assert call.kwargs["name"] == "assistant_turn"
        assert call.kwargs["inputs"] == {"question": "why?"}
        assert call.kwargs["session_name"] == "p"
        assert "parent_run_id" not in call.kwargs

    def test_the_trace_is_held_before_its_first_run_is_posted(self):
        """
        GIVEN tracing switched on
        WHEN a turn is started
        THEN the client was told to hold the root run's trace before it was asked to create
            the run, with the turn's roster
        """
        client = MagicMock()
        roster = TurnRoster()
        with patch.object(tracing, "_new_client", return_value=client):
            run = _start(_enabled_settings(), "q", roster)

        calls = [call[0] for call in client.method_calls]
        assert calls.index("hold") < calls.index("create_run")
        client.hold.assert_called_once_with(str(run.trace_id), roster)

    def test_a_run_is_closed_once(self):
        """
        GIVEN a started turn that was closed with an answer
        WHEN it is closed again with an error
        THEN it was patched once and kept the answer
        """
        client = MagicMock()
        with patch.object(tracing, "_new_client", return_value=client):
            run = _start(_enabled_settings(), "q", TurnRoster())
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
        run = tracing.start_turn(
            _enabled_settings(), "question", TurnRoster(), project_ids=project_ids
        )

        assert run is None
        assert asked == []

    @pytest.mark.parametrize("mode", ["hybrid", "agent"])
    def test_a_turn_in_a_mode_with_tools_opens_no_run(self, mode, asked):
        """
        GIVEN tracing switched on in a mode whose tools may read a project
        WHEN a turn that names no project is started
        THEN there is no run and no client was asked for one
        """
        run = _start(_enabled_settings(assistant_mode=mode), "question", TurnRoster())

        assert run is None
        assert asked == []


class TestHeldTurn:
    """The runs of a turn are kept until it ends, then sent masked with the roster it gathered."""

    @pytest.fixture
    def built(self):
        """Build the shared client as a capturing one and list the clients built."""
        clients: list[_CapturingClient] = []

        def build(**kwargs):
            clients.append(_CapturingClient(**kwargs))
            return clients[-1]

        with patch.object(tracing, "_new_client", build):
            yield clients

    @staticmethod
    def _payload(client: _CapturingClient) -> str:
        return "\n".join(client.bodies)

    def test_nothing_is_sent_before_the_turn_ends_and_the_late_roster_masks_it_all(self, built):
        """
        GIVEN a turn whose question and a child run name a person, started with an empty
            roster that learns the person only afterwards
        WHEN the turn ends
        THEN nothing was sent before it ended, and what is sent then holds the label and
            the person's position as a placeholder, and neither the name, in any case, nor
            the position
        """
        settings = _enabled_settings()
        roster = TurnRoster()
        run = _start(settings, "What does Alice Novak think?", roster)
        with (
            tracing.tracing_scope(settings, parent=run),
            ls.trace("child", inputs={"note": "Novakovi said: Hydrologist"}) as span,
        ):
            span.end(outputs={"text": "Alice Novak agrees"})
        (client,) = built
        assert client.bodies == []

        roster.add([_opinion("Alice Novak")])
        tracing.end_turn(run, outputs={"answer": "Alice Novak, the Hydrologist, is far off"})

        payload = self._payload(client)
        assert client.bodies
        for text in ("Alice", "Novak", "Novakovi", "Hydrologist"):
            assert text not in payload
        assert "What does Expert 1 think?" in payload
        assert "[position of Expert 1]" in payload

    def test_every_kind_of_run_of_the_turn_is_held(self, built):
        """
        GIVEN a turn with a child run below its root
        WHEN the child run ends, before the turn does
        THEN neither the create nor the update of any run was sent
        """
        settings = _enabled_settings()
        run = _start(settings, "q", TurnRoster())
        with tracing.tracing_scope(settings, parent=run), ls.trace("child", inputs={"a": 1}):
            pass

        (client,) = built
        assert client.bodies == []
        tracing.end_turn(run, outputs={"answer": "a"})
        names = {json.loads(body).get("name") for body in client.bodies}
        assert {"assistant_turn", "child"} <= names

    @pytest.mark.parametrize(
        "ids",
        [
            lambda run: {},
            lambda run: {"trace_id": uuid.uuid4()},
            lambda run: {"dotted_order": run.dotted_order},
        ],
        ids=["no id", "no turn", "dotted order only"],
    )
    def test_a_call_that_belongs_to_no_turn_is_dropped(self, built, ids):
        """
        GIVEN a client that holds a turn
        WHEN a call arrives with no trace id (a dotted order does not stand in for one), or
            with the id of a trace no turn owns
        THEN it is dropped, and the turn's own runs are not affected
        """
        run = _start(_enabled_settings(), "q", TurnRoster())
        (client,) = built

        client.update_run(run.id, outputs={"x": "Alice Novak"}, **ids(run))
        tracing.end_turn(run, outputs={"answer": "a"})

        assert "Alice" not in "\n".join(client.bodies)
        assert json.loads(client.bodies[0])["name"] == "assistant_turn"

    def test_a_call_with_no_trace_id_is_logged_once_at_warning(self, built):
        """
        GIVEN a client that holds a turn, and no such warning yet in this process
        WHEN two calls arrive with no trace id and one with the id of an unknown trace
        THEN one WARNING says so, and the unknown trace is logged below it
        """
        tracing._warn_no_trace_id.cache_clear()
        run = _start(_enabled_settings(), "q", TurnRoster())

        with captured_log_records("api.assistant.agent.tracing") as records:
            for ids in ({}, {}, {"trace_id": uuid.uuid4()}):
                built[0].update_run(run.id, **ids)
            tracing.end_turn(run)

        warnings = [r for r in records if r.levelno >= logging.WARNING]
        assert [r.__dict__.get("event") for r in warnings] == ["assistant_trace_no_trace_id"]

    def test_a_turn_whose_roster_cannot_be_complete_is_dropped_with_one_info_record(self, built):
        """
        GIVEN a turn whose roster is incomplete, with a child run
        WHEN it ends, and a late call for one of its runs arrives
        THEN nothing is sent, one INFO record names the event and the reason, and the late
            call is logged at DEBUG with the same reason
        """
        settings = _enabled_settings()
        roster = TurnRoster()
        roster.incomplete = True
        run = _start(settings, "q", roster)
        (client,) = built
        with tracing.tracing_scope(settings, parent=run), ls.trace("child", inputs={}):
            pass

        with captured_log_records("api.assistant.agent.tracing") as records:
            tracing.end_turn(run, outputs={"answer": "a"})
            client.update_run(run.id, trace_id=run.trace_id, outputs={"late": "x"})
            client.wait_idle(10)

        assert client.bodies == []
        (info,) = [r for r in records if r.levelno == logging.INFO]
        assert (info.__dict__["event"], info.__dict__["reason"]) == (
            "assistant_trace_dropped",
            "roster_incomplete",
        )
        (late,) = [r for r in records if r.levelno == logging.DEBUG]
        assert late.__dict__["reason"] == "roster_incomplete"

    def test_a_name_met_only_in_a_later_run_is_masked_in_the_earlier_ones(self, built):
        """
        GIVEN a turn whose question names a stranger, whom only a later run's opinions block
            introduces to the roster
        WHEN the turn ends
        THEN the question, in the root run, is masked too
        """
        settings = _enabled_settings()
        run = _start(settings, "What does Stranger Unknown think?", TurnRoster())
        block = render_opinions([_opinion("Stranger Unknown")])
        with tracing.tracing_scope(settings, parent=run), ls.trace("child", inputs={}) as span:
            span.end(outputs={"block": block})

        tracing.end_turn(run, outputs={"answer": "a"})

        question = json.loads(built[0].bodies[0])["inputs"]["question"]
        assert question == "What does Expert 1 think?"
        assert "Stranger" not in "\n".join(built[0].bodies)

    def test_a_trace_id_in_another_spelling_finds_the_held_turn_and_the_call_is_copied(self, built):
        """
        GIVEN a held turn
        WHEN a call names its trace in upper case, as text, and its caller changes the inputs
            after the call
        THEN the call is held with the turn, and what is sent is masked and is the inputs as
            they were when the call was made
        """
        roster = TurnRoster()
        roster.add([_opinion("Alice Novak")])
        run = _start(_enabled_settings(), "q", roster)
        (client,) = built
        inputs = {"q": "Alice Novak"}

        client.create_run(
            name="spelled",
            inputs=inputs,
            run_type="chain",
            id=uuid.uuid4(),
            trace_id=str(run.trace_id).upper(),
        )
        inputs["q"] = "changed after the call"
        assert client.bodies == []
        tracing.end_turn(run, outputs={"answer": "a"})

        payload = "\n".join(client.bodies)
        assert "spelled" in payload
        assert "Expert 1" in payload
        assert "Alice" not in payload
        assert "changed after" not in payload

    def test_a_turn_is_sent_once(self, built):
        """
        GIVEN a turn that ended
        WHEN it is ended again, and its trace released again
        THEN nothing more is sent
        """
        run = _start(_enabled_settings(), "q", TurnRoster())
        tracing.end_turn(run, outputs={"answer": "a"})
        (client,) = built
        sent = len(client.bodies)

        tracing.end_turn(run, error="Late")
        client.release(str(run.trace_id))

        assert len(client.bodies) == sent

    def test_the_oldest_turn_past_the_bound_is_dropped_unsent_and_later_runs_are_masked(
        self, built
    ):
        """
        GIVEN a bound of one held turn and two turns started
        WHEN the first turn ends
        THEN the runs it held were dropped, the end that arrives is masked and sent, and the
            first turn's roster keeps no built pattern
        """
        roster = TurnRoster()
        roster.add([_opinion("Alice Novak")])
        with patch.object(tracing, "_MAX_HELD_TRACES", 1):
            first = _start(_enabled_settings(), "Alice Novak asks", roster)
            second = _start(_enabled_settings(), "other", TurnRoster())
        (client,) = built

        tracing.end_turn(first, outputs={"answer": "Alice Novak answers"})

        payload = self._payload(client)
        assert "asks" not in payload
        assert "Expert 1 answers" in payload
        assert "Alice" not in payload
        client.wait_idle(10)
        assert roster._matcher is None
        tracing.end_turn(second)

    def test_a_refused_run_does_not_stop_the_others(self, built):
        """
        GIVEN a held turn whose first run the library refuses to send
        WHEN the turn ends
        THEN the other runs are still sent and no error reaches the caller
        """
        settings = _enabled_settings()
        run = _start(settings, "q", TurnRoster())
        with tracing.tracing_scope(settings, parent=run), ls.trace("child", inputs={"a": 1}):
            pass
        (client,) = built
        real = ls.Client.create_run
        calls = []

        def flaky(self, *args, **kwargs):
            calls.append(kwargs.get("name"))
            if len(calls) == 1:
                raise RuntimeError("refused")
            return real(self, *args, **kwargs)

        with patch.object(ls.Client, "create_run", flaky):
            tracing.end_turn(run, outputs={"answer": "a"})
            client.wait_idle(10)

        assert calls == ["assistant_turn", "child"]
        assert "child" in self._payload(client)


class TestReleaseWorker:
    """A turn's trace is masked and sent on the client's own thread, in order."""

    @pytest.fixture
    def built(self):
        clients: list[_CapturingClient] = []

        def build(**kwargs):
            clients.append(_CapturingClient(**kwargs))
            return clients[-1]

        with patch.object(tracing, "_new_client", build):
            yield clients

    @staticmethod
    def _kinds(client: _CapturingClient) -> list[str]:
        """The sequence of calls the client sent, as create/update and the run's name."""
        names: dict[str, str] = {}
        sequence = []
        for body in client.bodies:
            run = json.loads(body)
            if run["id"] in names:
                sequence.append(f"update:{names[run['id']]}")
            else:
                names[run["id"]] = run["name"]
                sequence.append(f"create:{run['name']}")
        return sequence

    def test_ending_a_turn_returns_before_anything_is_masked_or_sent(self, built):
        """
        GIVEN a turn with a child run and a client whose requests are held shut
        WHEN the turn ends
        THEN end_turn returned with nothing sent, and once the requests are let through every
            call arrives in the order it was made, on a thread other than the caller's, masked
        """
        settings = _enabled_settings()
        roster = TurnRoster()
        roster.add([_opinion("Alice Novak")])
        run = _start(settings, "Alice Novak asks", roster)
        (client,) = built
        client.gate.clear()
        with tracing.tracing_scope(settings, parent=run), ls.trace("child", inputs={"a": "Alice"}):
            pass

        tracing.end_turn(run, outputs={"answer": "Alice Novak answers"})

        assert client._bodies == []
        client.gate.set()
        assert self._kinds(client) == [
            "create:assistant_turn",
            "create:child",
            "update:child",
            "update:assistant_turn",
        ]
        assert client.request_threads
        assert threading.current_thread().name not in client.request_threads
        assert set(client.request_threads) == {client.request_threads[0]}
        payload = "\n".join(client.bodies)
        assert "Alice" not in payload
        assert "Expert 1 answers" in payload

    def test_a_late_call_keeps_its_place_behind_the_release(self, built):
        """
        GIVEN a turn that ended while the client's requests were held shut
        WHEN two calls for its runs arrive afterwards
        THEN they are sent after every held call, in their own order, masked, on the worker
        """
        roster = TurnRoster()
        roster.add([_opinion("Alice Novak")])
        run = _start(_enabled_settings(), "q", roster)
        (client,) = built
        client.gate.clear()
        tracing.end_turn(run, outputs={"answer": "a"})

        for index in (1, 2):
            client.update_run(
                run.id,
                trace_id=run.trace_id,
                dotted_order=run.dotted_order,
                outputs={"late": f"{index} Alice Novak"},
            )
        client.gate.set()

        bodies = client.bodies
        assert len(bodies) == 4
        assert [json.loads(body).get("outputs") for body in bodies[2:]] == [
            {"late": "1 Expert 1"},
            {"late": "2 Expert 1"},
        ]
        assert threading.current_thread().name not in client.request_threads

    def test_a_late_call_from_another_thread_cannot_overtake_the_flush(self, built):
        """
        GIVEN a turn that is ending, and a thread that makes a late call at the moment the
            flush is handed to the worker
        WHEN the turn ends
        THEN the late call is sent after every held call
        """
        run = _start(_enabled_settings(), "q", TurnRoster())
        (client,) = built
        late = threading.Thread(
            target=client.update_run,
            args=(run.id,),
            kwargs={"trace_id": run.trace_id, "outputs": {"late": "x"}},
        )
        real_submit = client._submit

        def racing(job, *args):
            if getattr(job, "__name__", "") == "_flush":
                late.start()
                late.join(0.3)  # the late call gets its chance to reach the worker first
            return real_submit(job, *args)

        client._submit = racing
        tracing.end_turn(run, outputs={"answer": "a"})
        late.join()

        outputs = [json.loads(body).get("outputs") for body in client.bodies]
        assert outputs[-2:] == [{"answer": "a"}, {"late": "x"}]

    def test_a_released_roster_does_not_keep_its_pattern(self, built):
        """
        GIVEN a turn that has ended and sent its runs
        WHEN a late call arrives
        THEN the call is masked, and the roster holds no built pattern before or after
        """
        roster = TurnRoster()
        roster.add([_opinion("Alice Novak")])
        run = _start(_enabled_settings(), "q", roster)
        (client,) = built
        tracing.end_turn(run)
        client.wait_idle(10)
        assert roster._matcher is None

        client.update_run(run.id, trace_id=run.trace_id, outputs={"late": "Alice Novak"})

        assert "Expert 1" in "\n".join(client.bodies)
        assert roster._matcher is None

    def test_a_call_whose_turn_left_the_released_list_is_dropped(self, built):
        """
        GIVEN a bound of one remembered turn and two turns that ended
        WHEN a call arrives for the first
        THEN it is dropped rather than sent as it is
        """
        roster = TurnRoster()
        roster.add([_opinion("Alice Novak")])
        with patch.object(tracing, "_MAX_RELEASED_TRACES", 1):
            first = _start(_enabled_settings(), "q", roster)
            second = _start(_enabled_settings(), "q", TurnRoster())
            tracing.end_turn(first)
            tracing.end_turn(second)
        (client,) = built
        sent = len(client.bodies)

        client.update_run(
            first.id,
            trace_id=first.trace_id,
            dotted_order=first.dotted_order,
            outputs={"late": "Alice Novak"},
        )

        assert len(client.bodies) == sent

    def test_a_call_that_cannot_be_masked_is_dropped_and_logged_without_its_text(self, built):
        """
        GIVEN a turn whose child run makes the mask raise an error that quotes the text
        WHEN the turn ends
        THEN the create of that run is dropped, the other calls are sent, and one record names the event and
            the exception class and carries none of the text
        """
        settings = _enabled_settings()
        run = _start(settings, "q", TurnRoster())
        (client,) = built
        with tracing.tracing_scope(settings, parent=run), ls.trace("bad", inputs={"a": "BOOM"}):
            pass
        real = tracing.mask_as_shown

        def failing(text, roster, rows):
            if "BOOM" in text:
                raise ValueError(f"cannot read {text}")
            return real(text, roster, rows)

        with (
            patch.object(tracing, "mask_as_shown", failing),
            captured_log_records("api.assistant.agent.tracing") as records,
        ):
            tracing.end_turn(run, outputs={"answer": "a"})
            client.wait_idle(10)

        names = [json.loads(body).get("name") for body in client._bodies]
        assert "BOOM" not in "".join(client._bodies)
        assert names.count("bad") == 1
        assert names.count("assistant_turn") == 2
        (record,) = [r for r in records if r.__dict__.get("event") == "assistant_trace_mask_failed"]
        assert record.__dict__["reason"] == "ValueError"
        assert "BOOM" not in record.getMessage() + str(record.__dict__)

    def test_the_masked_fields_are_these_nine(self):
        """
        GIVEN the fields of a run that the client masks
        WHEN they are listed
        THEN they are these nine, so that dropping one fails a test of its own
        """
        assert set(tracing._MASKED_FIELDS) == {
            *("name", "inputs", "outputs", "error", "extra"),
            *("events", "tags", "serialized", "attachments"),
        }

    @pytest.mark.parametrize("field", tracing._MASKED_FIELDS)
    def test_every_masked_field_hides_a_name_and_a_strangers_row(self, field):
        """
        GIVEN a roster that met Alice, and a call that holds, in one field, her name and an
            opinions block of an expert the roster never met (the library's anonymizer reads
            only some of these fields)
        WHEN the call is masked
        THEN neither name is left in that field
        """
        roster = TurnRoster()
        roster.add([_opinion("Alice Novak")])
        text = "Alice Novak\n" + render_opinions([_opinion("Stranger Unknown")])
        wrapped = {
            "name": text,
            "error": text,
            "tags": [text],
            "events": [{"message": text}],
        }.get(field, {"note": text})

        masked = tracing._masked(tracing._Op("create", {field: wrapped}), roster)

        assert "Alice" not in json.dumps(masked.kwargs)
        assert "Stranger" not in json.dumps(masked.kwargs)

    def test_a_strangers_row_does_not_take_a_label_the_roster_gave_or_break_the_layout(self):
        """
        GIVEN a roster that met an expert named lower, then Alice, and a call whose outputs
            hold a block of lower, Alice and a stranger, and the stranger's name again after it
        WHEN the call is masked
        THEN the rows keep their labels, the stranger gets the next free one in the block
            and outside it, and the layout word in the name does not hide the stranger's row
        """
        alice = _opinion("Alice Novak")
        roster = TurnRoster()
        roster.add([_opinion("lower"), alice])
        rows = [_opinion("lower"), alice, _opinion("Stranger Unknown")]
        text = render_opinions(rows) + "\nStranger spoke"

        masked = tracing._masked(tracing._Op("update", {"outputs": {"text": text}}), roster)

        out = masked.kwargs["outputs"]["text"]
        for number in (1, 2, 3):
            assert f"- Expert {number}: " in out
        assert out.endswith("\nExpert 3 spoke")

    def test_a_date_is_written_in_iso_form(self):
        """
        GIVEN an event whose time is a datetime
        WHEN the call is masked
        THEN the time reads as LangSmith writes it, with a T between date and time
        """
        when = datetime(2026, 10, 14, 22, 24, 14, tzinfo=UTC)

        masked = tracing._masked(tracing._Op("update", {"events": [{"time": when}]}), TurnRoster())

        assert masked.kwargs["events"] == [{"time": "2026-10-14T22:24:14+00:00"}]

    def test_a_message_object_in_a_run_is_masked_like_text(self):
        """
        GIVEN outputs that hold a LangChain message object rather than a dict
        WHEN the call is masked
        THEN the object's text is masked and it stays a structure with its content
        """
        roster = TurnRoster()
        roster.add([_opinion("Alice Novak")])
        op = tracing._Op(
            "update", {"outputs": {"output": ToolMessage(content="Alice Novak", tool_call_id="1")}}
        )

        masked = tracing._masked(op, roster)

        assert masked.kwargs["outputs"]["output"]["content"] == "Expert 1"

    def test_a_trace_id_that_is_not_a_uuid_cannot_be_held(self):
        """
        GIVEN a client
        WHEN it is asked to hold a trace whose id is not a UUID
        THEN it refuses
        """
        client = _offline_client(api_key=_API_KEY, api_url=_ENDPOINT)

        with pytest.raises(ValueError, match="badly formed"):
            client.hold("not-a-uuid", TurnRoster())
        client.drain(1)


@pytest.fixture
def clients():
    """Build the shared client as a capturing one and list the clients built."""
    built: list[_CapturingClient] = []

    def build(**kwargs):
        built.append(_CapturingClient(**kwargs))
        return built[-1]

    with patch.object(tracing, "_new_client", build):
        yield built


class TestOtherScript:
    """A turn with participants whose trace holds a letter of another script is not sent."""

    @staticmethod
    def _roster(name: str = "Karel Beneš") -> TurnRoster:
        roster = TurnRoster()
        roster.add([_opinion(name)])
        return roster

    @staticmethod
    def _reasons(records: list[logging.LogRecord], level: int) -> list[tuple[str, str]]:
        return [(r.__dict__["event"], r.__dict__["reason"]) for r in records if r.levelno == level]

    @pytest.mark.parametrize(
        ("name", "question", "history", "answer", "secret"),
        [
            pytest.param("Karel Beneš", "Кто это?", "q", "a", "Кто", id="question"),
            pytest.param("Karel Beneš", "q", {"history": ["Карел"]}, "a", "Карел", id="history"),
            pytest.param("Karel Beneš", "q", "q", "Карел Бенеш", "Карел", id="answer"),
            pytest.param("Карел Бенеш", "q", "q", "a", "Карел", id="roster name"),
            pytest.param("Karel Beneš", "q", {"Карел": 1}, "a", "Карел", id="dict key"),
            pytest.param(
                "Karel Beneš",
                "q",
                "q",
                "&#1050;&#1072;&#1088;&#1077;&#1083;",
                "&#1050;",
                id="numbered references",
            ),
            pytest.param("Karel Beneš", "q", "q", "&ZHcy;", "&ZHcy;", id="named reference"),
            pytest.param(
                "Karel Beneš", "q", "q", "&#10\x0144;", "&#10", id="control inside a reference"
            ),
        ],
    )
    def test_another_script_anywhere_drops_the_trace_with_one_info_record(
        self, clients, name, question, history, answer, secret
    ):
        """
        GIVEN a turn with a participant, and another script in one place only: the question,
            the history of a child run, the answer, a name of the roster or a dict key
        WHEN the turn ends
        THEN nothing at all is sent, though the other script may stand in the last call, and
            one INFO record names the event and the reason and holds none of the text
        """
        settings = _enabled_settings()
        run = _start(settings, question, self._roster(name))
        (client,) = clients
        with tracing.tracing_scope(settings, parent=run), ls.trace("child", inputs={"h": history}):
            pass

        with captured_log_records("api.assistant.agent.tracing") as records:
            tracing.end_turn(run, outputs={"answer": answer})
            client.wait_idle(10)

        assert client.bodies == []
        assert self._reasons(records, logging.INFO) == [("assistant_trace_dropped", "other_script")]
        assert all(secret not in r.getMessage() + str(r.__dict__) for r in records)

    def test_participants_met_only_in_a_later_opinions_block_drop_the_trace(self, clients):
        """
        GIVEN a turn with a Russian question and an empty roster, whose participants only a
            later run's opinions block introduces
        WHEN the turn ends
        THEN nothing is sent
        """
        settings = _enabled_settings()
        run = _start(settings, "Кто дальше всех?", TurnRoster())
        with tracing.tracing_scope(settings, parent=run), ls.trace("child", inputs={}) as span:
            span.end(outputs={"block": render_opinions([_opinion("Karel Beneš")])})

        tracing.end_turn(run, outputs={"answer": "a"})

        assert clients[0].bodies == []

    def test_latin_writing_and_greek_symbols_are_sent_masked(self, clients):
        """
        GIVEN a turn with a participant, written in Czech, Slovak, Polish and German, with
            the method's Greek symbols and a micro sign
        WHEN the turn ends
        THEN it is sent with the name masked, and no drop is logged
        """
        question = (
            "Řekni, čo ťa trápi: zażółć, Straße, Δmax, &Delta;max, ΓΩMean, ΓΩΔ\x0bΣΛΠ, 5 \u00b5s, "
            "Karel Beneš"
        )
        run = _start(_enabled_settings(), question, self._roster())

        with captured_log_records("api.assistant.agent.tracing") as records:
            tracing.end_turn(run, outputs={"answer": "Karel Beneš"})
            clients[0].wait_idle(10)

        payload = "\n".join(clients[0].bodies)
        assert "Expert 1" in payload
        assert "ΓΩMean" in payload
        assert "Karel" not in payload
        assert self._reasons(records, logging.INFO) == []

    def test_a_turn_without_participants_is_sent_in_any_script(self, clients):
        """
        GIVEN a turn that met no participant
        WHEN it ends with a Russian question
        THEN it is sent as it is
        """
        run = _start(_enabled_settings(), "Что такое BeCoMe?", TurnRoster())

        tracing.end_turn(run, outputs={"answer": "a"})

        assert "Что такое BeCoMe?" in "\n".join(clients[0].bodies)

    def test_a_late_call_of_a_dropped_turn_is_dropped_at_debug(self, clients):
        """
        GIVEN a turn dropped for another script
        WHEN a late call in Latin letters arrives
        THEN it is not sent, it is logged at DEBUG with the reason, and there is still one
            INFO record
        """
        run = _start(_enabled_settings(), "Кто это?", self._roster())
        (client,) = clients

        with captured_log_records("api.assistant.agent.tracing") as records:
            tracing.end_turn(run)
            client.update_run(run.id, trace_id=run.trace_id, outputs={"late": "plain"})
            client.wait_idle(10)

        assert client.bodies == []
        assert self._reasons(records, logging.INFO) == [("assistant_trace_dropped", "other_script")]
        assert self._reasons(records, logging.DEBUG) == [
            ("assistant_trace_dropped", "other_script")
        ]

    def test_a_late_call_that_brings_another_script_stops_the_late_calls(self, clients):
        """
        GIVEN a turn that was sent
        WHEN a late call in Cyrillic arrives, then a late call in Latin letters
        THEN neither is sent, and one INFO record names the drop
        """
        run = _start(_enabled_settings(), "q", self._roster())
        (client,) = clients
        tracing.end_turn(run, outputs={"answer": "a"})
        sent = len(client.bodies)

        with captured_log_records("api.assistant.agent.tracing") as records:
            for late in ("Карел", "plain"):
                client.update_run(run.id, trace_id=run.trace_id, outputs={"late": late})
            client.wait_idle(10)

        assert len(client.bodies) == sent
        assert self._reasons(records, logging.INFO) == [
            ("assistant_trace_dropped", "other_script_late")
        ]

    @pytest.mark.parametrize("field", tracing._MASKED_FIELDS)
    def test_the_script_check_reads_every_masked_field(self, field):
        """
        GIVEN a roster with a participant in Latin letters, and a call that holds text in one
            field only
        WHEN the check reads a call with Cyrillic text and one with Latin text
        THEN it finds another script in the first and none in the second
        """

        def call(text: str) -> tracing._Op:
            wrapped = {
                "name": text,
                "error": text,
                "tags": [text],
                "events": [{"message": text}],
            }.get(field, {"note": text})
            return tracing._Op("update", {field: wrapped})

        roster = self._roster()

        assert tracing._holds_other_script([call("Карел")], roster) is True
        assert tracing._holds_other_script([call("Karel")], roster) is False

    def test_a_tool_that_raises_in_another_script_drops_the_trace(self, clients):
        """
        GIVEN a turn with a participant and a tool that raises a ValueError with a Russian
            message, which LangChain stores in the run as repr(exc)
        WHEN the tool is invoked inside the turn's tracing scope, the error is raised, and the
            turn ends
        THEN nothing at all is sent
        """

        @tool
        def failing_tool() -> str:
            """Fail with a message in Russian."""
            raise ValueError("Нет такого проекта")

        settings = _enabled_settings()
        run = _start(settings, "q", self._roster())
        with (
            pytest.raises(ValueError, match="Нет такого"),
            tracing.tracing_scope(settings, parent=run),
        ):
            failing_tool.invoke({})

        tracing.end_turn(run, outputs={"answer": "a"})

        assert clients[0].bodies == []

    @pytest.mark.parametrize("unreadable", ["tuple key", "circular"])
    @pytest.mark.parametrize("participants", [True, False], ids=["with", "without"])
    def test_a_call_that_cannot_be_read_counts_as_another_script(
        self, clients, participants, unreadable
    ):
        """
        GIVEN a turn that holds a call which cannot be written as JSON
        WHEN the turn ends
        THEN with participants the whole turn is dropped for another script and a WARNING
            names the exception class, and without them the other calls are sent
        """
        value: dict[object, object] = {("a", "b"): 1} if unreadable == "tuple key" else {}
        if unreadable == "circular":
            value["self"] = value
        roster = self._roster() if participants else TurnRoster()
        run = _start(_enabled_settings(), "q", roster)
        (client,) = clients
        client.update_run(run.id, trace_id=run.trace_id, outputs=value)

        with captured_log_records("api.assistant.agent.tracing") as records:
            tracing.end_turn(run, outputs={"answer": "a"})
            client.wait_idle(10)

        dropped = [("assistant_trace_dropped", "other_script")] if participants else []
        assert self._reasons(records, logging.INFO) == dropped
        event = "assistant_trace_read_failed" if participants else "assistant_trace_mask_failed"
        error = "TypeError" if unreadable == "tuple key" else "ValueError"
        assert self._reasons(records, logging.WARNING) == [(event, error)]
        assert bool(client.bodies) is not participants


# Positions that share a tail, two of them of two experts, and one that holds a word of a label.
_POSITIONS = [
    ("Adam Prvni", "Project Manager"),
    ("Bara Druha", "Manager"),
    ("Cyril Treti", "Manager"),
    ("Dana Ctvrta", "Head of Finance"),
    ("Jan Horak", "Safety Expert"),
]


_VALUES = "lower=37.00, peak=42.00, upper=47.00, centroid=42.00"
_ZDENKA = ("Zdenka Vymyslena", "Chief Tester")


def _experts(*specs: tuple[str, str]) -> TurnRoster:
    """Build a roster from (name, position) pairs."""
    roster = TurnRoster()
    roster.add([_opinion(name).model_copy(update={"position": pos}) for name, pos in specs])
    return roster


def _rows(*heads: str, count_line: str = "Number of opinions: ") -> str:
    """Write an opinions block with the given row heads."""
    lines = [f"{count_line}{len(heads)}", *(f"- {head}: {_VALUES}" for head in heads)]
    return "\n".join(lines)


def _full_roster() -> TurnRoster:
    """Build a roster that holds as many participants as it registers."""
    return _experts(*((f"Person Nr{number}", "") for number in range(100)))


class TestShownText:
    """A string is masked as the chat panel shows it, character references decoded."""

    @pytest.mark.parametrize(
        ("experts", "text", "expected"),
        [
            pytest.param([_ZDENKA], "&#90;denka Vymyslena", "Expert 1", id="first letter"),
            pytest.param([_ZDENKA], "Zdenka V&#121;myslena", "Expert 1", id="inside a word"),
            pytest.param(
                [_ZDENKA], "Chief&#32;Tester", "[position of Expert 1]", id="space of position"
            ),
            pytest.param([_ZDENKA], "Zdenka&nbsp;Vymyslena", "Expert 1", id="no-break space"),
            pytest.param([_ZDENKA], "&#x5A;denka", "Expert 1", id="hexadecimal"),
            pytest.param([("Jan Novák", "")], "Nov&aacute;k", "Expert 1", id="named"),
            pytest.param([_ZDENKA], "`&#90;denka`", "`Expert 1`", id="code span"),
            pytest.param(
                [_ZDENKA], "Zdenka V&#8203;ymyslena", "Expert 1", id="zero-width reference"
            ),
            pytest.param([_ZDENKA], "Zdenka V&#x202E;ymyslena", "Expert 1", id="override ref"),
            pytest.param([_ZDENKA], "&#9\u200b0;denka", "Expert 1", id="invisible in reference"),
            pytest.param([_ZDENKA], "Zdenka V\u202eymyslena", "Expert 1", id="raw override"),
            pytest.param(
                [_ZDENKA],
                "a &amp; b &lt; c, &#90;denka",
                "a & b < c, Expert 1",
                id="other references",
            ),
            pytest.param(
                [("Zdenka Vymyslena", "R&amp;D")],
                "Zdenka Vymyslena, R&amp;D",
                "Expert 1, [position of Expert 1]",
                id="stored reference beside a name",
            ),
            pytest.param(
                [("Zdenka Vymyslena", "R&amp;D")],
                "Zdenka of the r&amp;d unit",
                "Expert 1 of the [position of Expert 1] unit",
                id="stored reference in another case",
            ),
            pytest.param(
                [("Zdenka Vymyslena", "R&amp;D")],
                "R&amp;D",
                "[position of Expert 1]",
                id="stored reference alone",
            ),
            pytest.param(
                [("Jan Novák", ""), ("Petr Novák", "")],
                "Petr Nov&aacute;k",
                "Expert 2",
                id="one of two surnames",
            ),
            pytest.param([("Eta", "")], "&Eta;", "&Expert 1;", id="name of an entity"),
            pytest.param([_ZDENKA], "a\\xa0Zdenka", "a\\xa0Expert 1", id="escaped blank"),
            pytest.param([_ZDENKA], "a\\nZdenka_", "a\\nExpert 1_", id="escape, underscore after"),
            pytest.param([_ZDENKA], "a\\u00a0Zdenka", "a\\u00a0Expert 1", id="escaped blank, JSON"),
            pytest.param(
                [("Jan Novak", "Unit\\nbeta")],
                "_Unit\\nbeta_",
                "_[position of Expert 1]_",
                id="italic position with a backslash",
            ),
            pytest.param([("Jan Müller", "")], "Mu&#776;ller", "Expert 1", id="umlaut"),
            pytest.param(
                [("Jan Müller", "")], "Mu&#776;ller&trade;", "Expert 1TM", id="umlaut, sign"
            ),
            pytest.param(
                [("Jan Novak", "")], "&#9411;ovak&#769;", "Expert 1\u0301", id="folded, accent"
            ),
            pytest.param([("Jan Novak", "I&#84;")], "it is an item", "it is an item", id="acronym"),
            pytest.param([_ZDENKA], "Zdenka Vymyslena&trade;", "Expert 1TM", id="trade mark after"),
            pytest.param([_ZDENKA], "_Zdenka Vymyslena_ said", "_Expert 1_ said", id="italic"),
            pytest.param(
                [_ZDENKA],
                "__Zdenka__, (_Chief Tester_)",
                "__Expert 1__, (_[position of Expert 1]_)",
                id="bold",
            ),
            pytest.param([_ZDENKA], "_&#90;denka_", "_Expert 1_", id="italic with a reference"),
            pytest.param([_ZDENKA], "_Zdenka\u2122_", "_Expert 1TM_", id="italic with a sign"),
            pytest.param([_ZDENKA], "_Zdenka&#115;_", "_Expert 1s_", id="italic, letter after"),
            pytest.param(
                [_ZDENKA], "_&#90;denka&shy;Report_", "_Expert 1Report_", id="italic, soft hyphen"
            ),
            pytest.param(
                [("Zdenka Vymyslena", "Head of _QA_ team")],
                "Head of _QA_ team\u2122",
                "[position of Expert 1]TM",
                id="underscores of a position",
            ),
            pytest.param([("Jan Novak", "")], "Jan Novak&sup1;", "Expert 1 1", id="note after"),
            pytest.param(
                [_ZDENKA, ("Jan Novak", "")],
                "Zdenka&#8203;Vymyslena and Jan Novak",
                "Expert 1Expert 1 and Expert 2",
                id="invisible reference between words",
            ),
            pytest.param(
                [_ZDENKA],
                "Zdenka&shy;Vymyslena",
                "Expert 1Expert 1",
                id="soft hyphen between words",
            ),
            pytest.param(
                [_ZDENKA],
                "Zdenka\u200eVymyslena",
                "Expert 1Expert 1",
                id="raw mark between words",
            ),
            pytest.param(
                [_ZDENKA],
                "Zdenka Vymyslena&shy;Chief Tester",
                "Expert 1[position of Expert 1]",
                id="name joined to position",
            ),
            pytest.param(
                [_ZDENKA],
                "Zdenka&#95;Vymyslena, Chief&#32;Tester",
                "Expert 1_Expert 1, [position of Expert 1]",
                id="underscore between words",
            ),
            pytest.param(
                [("Petr Petr\u00e1\u010dek", ""), ("Jan Novák", "")],
                "Petr&aacute;&ccaron;ek",
                "Expert 1",
                id="surname that starts as the first name",
            ),
            pytest.param(
                [("Jan Novak", "")],
                "Jan Novak&#769;",
                "Expert 1\u0301",
                id="accent after",
            ),
            pytest.param(
                _POSITIONS,
                "The Safety Expert asked the Project&nbsp;Manager",
                "The [position of Expert 5] asked the [position of Expert 1]",
                id="positions that share a tail",
            ),
            pytest.param(
                _POSITIONS,
                "Head of&nbsp;Finance, Safety Expert&trade;",
                "[position of Expert 4], [position of Expert 5]TM",
                id="positions beside a sign",
            ),
            pytest.param(
                [_ZDENKA, *_POSITIONS],
                "Zdenka&trade; and Project&nbsp;Manager",
                "Expert 1TM and [position of Expert 2]",
                id="glued name beside a position",
            ),
            pytest.param([_ZDENKA], "Zd&#101;nka&trade;", "Expert 1TM", id="broken and glued"),
            pytest.param([_ZDENKA], "Vymyslena\u2122", "Expert 1TM", id="raw trade mark"),
            pytest.param(
                [("Jan Novak", "")], "Novak\u00b9", "Expert 1 1", id="raw superscript digit"
            ),
            pytest.param([_ZDENKA], "Zdenka\ufdd1Vymyslena", "Expert 1Expert 1", id="noncharacter"),
            pytest.param(
                [("Expert", ""), ("Jan Novak", "")],
                "Expert 2 asked Expert&trade;",
                "Expert 2 asked Expert 1TM",
                id="name like a label beside a label",
            ),
            pytest.param(
                [("Jan Novak", ""), ("Jan Horak", "")],
                "Jan Horak&trade;",
                "Expert 2TM",
                id="longest of the readings",
            ),
            pytest.param([("Jan Novák", "")], "Nova&#769;k", "Expert 1", id="accent inside"),
            pytest.param([_ZDENKA], "Zdenka&#65;", "Expert 1A", id="letter by reference after"),
            pytest.param(
                [_ZDENKA, ("Jan Novak", "")],
                "Zden\u200bka&trade; and Jan",
                "Expert 1TM and Expert 2",
                id="broken inside and glued outside",
            ),
            pytest.param(
                [_ZDENKA],
                "Zd\u00adenka\u200eVymyslena",
                "Expert 1Expert 1",
                id="two kinds of invisible",
            ),
            pytest.param([_ZDENKA], "Zden&shy;ka\u2122", "Expert 1TM", id="invisible inside, sign"),
            pytest.param(
                [_ZDENKA],
                "Zd&#101;nka\u200eVymyslena",
                "Expert 1Expert 1",
                id="reference inside, raw mark",
            ),
            pytest.param(
                [_ZDENKA],
                "_Zd&#101;nka\u200eVymyslena_",
                "_Expert 1Expert 1_",
                id="italic, reference and raw mark",
            ),
            pytest.param(
                [_ZDENKA], "_Zdenk\u24d0\u0301x_", "_Expert 1\u0301x_", id="italic, accented sign"
            ),
            pytest.param([_ZDENKA], "\u2122Zdenka&#65;", "TMExpert 1A", id="sign and letter"),
            pytest.param(
                [("Jan Horak", "CO\u2082 Analyst")],
                "CO\u2082 Analyst&trade; and Jan",
                "[position of Expert 1]TM and Expert 1",
                id="position that holds a sign",
            ),
            pytest.param(
                [("Jan Novak", "")], "Jan Novak&#769;s", "Expert 1\u0301s", id="accent in a word"
            ),
            pytest.param(
                [("Jan Novak", "")],
                "\u2122Jan Novak&#769;s",
                "TMExpert 1\u0301s",
                id="sign and accent in a word",
            ),
            pytest.param(
                [("Jan Novak", "")],
                "Novak\u200b\u0301 &amp; Jan",
                "Expert 1\u0301 & Expert 1",
                id="accent behind a zero-width space",
            ),
            pytest.param(
                [("Jan Horak", "CO\u2082 Analyst")],
                "CO\u2082 An&#97;lyst",
                "[position of Expert 1]",
                id="position with a sign, broken",
            ),
            pytest.param(
                [("Jan Horak", "Analyst CO\u2082")],
                "Analyst CO\u2082\u0301s and Jan",
                "[position of Expert 1]\u0301s and Expert 1",
                id="position with a sign, accented",
            ),
        ],
    )
    def test_a_participant_written_with_references_is_hidden(self, experts, text, expected):
        """
        GIVEN a roster, and a string that writes a name or a position with character
            references or invisible characters
        WHEN the string is masked
        THEN it holds the label where the panel shows the name, and the rest decoded
        """
        assert tracing._mask_text(text, _experts(*experts)) == expected

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            pytest.param("a\\nZdenka said", "a\\nExpert 1 said", id="one backslash"),
            pytest.param("a\\\\nZdenka said", "a\\\\nExpert 1 said", id="two backslashes"),
            pytest.param("a\\\\\\\\nZdenka said", "a\\\\\\\\nExpert 1 said", id="four backslashes"),
            pytest.param("a\\tZdenka", "a\\tExpert 1", id="tab"),
            pytest.param("a\\rZdenka", "a\\rExpert 1", id="carriage return"),
            pytest.param("\\nZdenka", "\\nExpert 1", id="at the start"),
            pytest.param("C:\\new Zdenka", "C:\\new Expert 1", id="typed backslash and n"),
            pytest.param("a\\n_Zdenka_", "a\\n_Expert 1_", id="italic after a break"),
            pytest.param("a\\n&#90;denka", "a\\nExpert 1", id="reference after a break"),
            pytest.param("a\\n\u00adZdenka", "a\\nExpert 1", id="soft hyphen after a break"),
        ],
    )
    def test_a_name_right_after_an_escaped_line_break_is_hidden(self, text, expected):
        """
        GIVEN a roster, and a string whose line breaks are escaped, as in a repr, so that the
            letter of a break stands right before a name
        WHEN the string is masked
        THEN the name has a label and nothing else changes
        """
        assert tracing._mask_text(text, _experts(_ZDENKA)) == expected

    def test_a_position_that_holds_a_typed_backslash_and_n_is_still_found(self):
        """
        GIVEN a position that holds a typed backslash and n, written beside a sign
        WHEN the string is masked
        THEN the whole position has its placeholder
        """
        roster = _experts(("Jan Novak", "Unit\\nbeta"))

        masked = tracing._mask_text("Unit\\nbeta&trade;", roster)

        assert masked == "[position of Expert 1]TM"

    @pytest.mark.parametrize(
        "text",
        [
            "Č a &amp; b\u2026",
            "Č 5&nbsp;%\u2026",
            "Č &amp;\u2026",
            "&amp;#90;denka",
            "zdenka_vymyslena chief_tester assistant__Zdenka",
            "\u010c a\ufdd0b &shy; 5\u2122",
        ],
    )
    def test_a_string_that_hides_nothing_stays_as_written(self, text):
        """
        GIVEN a roster with a participant, and a string with references whose shown form
            names nobody
        WHEN the string is masked
        THEN it comes back exactly as written
        """
        assert tracing._mask_text(text, _experts(_ZDENKA)) == text

    def test_a_known_experts_row_written_with_references_keeps_the_label(self):
        """
        GIVEN a roster where Zdenka is the second expert, and a row that writes her name with
            a reference
        WHEN the block is masked
        THEN the row has her label
        """
        roster = _experts(("Jan Novák", ""), _ZDENKA)

        masked = tracing._mask_text(_rows("Zd&#101;nka Vymyslena (Chief Tester)"), roster)

        assert masked == _rows("Expert 2")

    def test_a_block_that_is_one_only_once_decoded_is_masked(self):
        """
        GIVEN a count line that writes its space as a reference, above a known expert's row
            and a stranger's
        WHEN the string is masked
        THEN both rows have labels
        """
        text = _rows(
            "Zdenka Vymyslena (Chief Tester)",
            "Stranger Unknown (Hydrologist)",
            count_line="Number of opinions:&#32;",
        )

        masked = tracing._mask_text(text, _experts(_ZDENKA))

        assert masked == _rows("Expert 1", "Expert 2")

    def test_a_glued_name_is_hidden_below_a_block_that_is_one_only_once_decoded(self):
        """
        GIVEN a count line that writes its space as a reference, above a stranger's row, and
            after the block a name glued to a sign
        WHEN the string is masked
        THEN the row has a label and the name too
        """
        head = "Stranger Unknown (Hydrologist)"
        text = _rows(head, count_line="Number of opinions:&#32;") + "\nZdenka&trade;"

        masked = tracing._mask_text(text, _experts(_ZDENKA))

        assert masked == _rows("Expert 2") + "\nExpert 1TM"

    def test_a_stranger_met_in_a_block_that_is_one_only_once_decoded_is_hidden_after_it(self):
        """
        GIVEN an empty roster, a count line that writes its space as a reference above a
            stranger's row, and the stranger's name after the block
        WHEN the string is masked
        THEN the name is hidden too
        """
        block = _rows("Stranger Unknown", count_line="Number of opinions:&#32;")

        masked = tracing._mask_text(f"{block}\nStranger Unknown agrees", TurnRoster())

        assert masked == _rows("Expert 1") + "\nExpert 1 agrees"

    def test_a_name_on_the_line_of_a_decoded_block_with_escaped_breaks_is_hidden(self):
        """
        GIVEN a block that is one only once decoded, written with escaped line breaks, and a
            name glued to a sign later on that line
        WHEN the string is masked
        THEN the name is hidden
        """
        block = _rows("Stranger Unknown", count_line="Number of opinions:&#32;")
        text = block.replace("\n", "\\n") + "\\n see Zdenka&trade;"

        masked = tracing._mask_text(text, _experts(_ZDENKA))

        assert masked == _rows("Expert 2").replace("\n", "\\n") + "\\n see Expert 1TM"

    def test_a_reference_to_a_line_break_in_a_row_leaves_the_next_row_masked(self):
        """
        GIVEN a block where one position holds a reference to a line break, and a known name
            after the block
        WHEN the string is masked
        THEN every row has a label, the one below the reference too
        """
        text = _rows("First Stranger (Boss&#10;x)", "Second Stranger") + "\nZdenka Vymyslena"

        masked = tracing._mask_text(text, _experts(_ZDENKA))

        assert masked == _rows("Expert 2", "Expert 3") + "\nExpert 1"

    def test_a_name_between_the_rows_of_two_decoded_blocks_is_masked(self):
        """
        GIVEN escaped line breaks, rows that write their dash as a reference, a head that holds
            a typed backslash and n, and between two blocks a name glued to a letter that a
            reference writes
        WHEN the string is masked
        THEN every row has a label and no part of the name is left
        """
        text = (
            f"Number of opinions: 2\\n&#45; Al\\\\npha: {_VALUES}\\n&#45; Beta: {_VALUES}"
            f"\\n Zdenka&#115; \\nNumber of opinions: 1\\n&#45; Gamma: {_VALUES}"
        )

        masked = tracing._mask_text(text, _experts(_ZDENKA))

        blocks = [_rows("Expert 2", "Expert 3"), " Expert 1s ", _rows("Expert 4")]
        assert masked == "\n".join(blocks).replace("\n", "\\n")

    def test_decoded_rows_under_breaks_of_two_depths_are_hidden(self):
        """
        GIVEN a roster that registers nobody more, a stranger's row below a count line whose
            break is escaped twice, and after it, escaped once, a second block, both blocks
            only once decoded
        WHEN the string is masked
        THEN each row has a label of its own
        """
        text = (
            f"Number of opinions:&#32;1\\\\n- Stranger Unknown: {_VALUES}"
            f"\\nNumber of opinions:&#32;1\\n- Other Person: {_VALUES}"
        )

        masked = tracing._mask_text(text, _full_roster())

        assert masked == (
            f"Number of opinions: 1\\\\n- Expert 102: {_VALUES}"
            f"\\nNumber of opinions: 1\\n- Expert 101: {_VALUES}"
        )

    @pytest.mark.parametrize(
        "roster", [TurnRoster, _full_roster], ids=["empty roster", "full roster"]
    )
    @pytest.mark.parametrize(
        ("shallow", "deep"),
        [("\\n", "\\\\n"), ("\n", "\\n")],
        ids=["escaped breaks", "real shallow breaks"],
    )
    def test_the_rows_after_a_decoded_block_of_another_depth_are_read(self, roster, shallow, deep):
        """
        GIVEN blocks that are blocks only once decoded: one of the deeper depth, inside it one
            of the shallower depth whose head holds a deeper break, and then the deeper
            block's next row
        WHEN the string is masked
        THEN that row has a label
        """
        count = "Number of opinions:&#32;"
        text = (
            f"{count}2{deep}- foo{shallow}{count}1{shallow}- Al{deep}pha: {_VALUES}"
            f"{shallow}junk: {_VALUES}{deep}- Zemlak: {_VALUES}"
        )

        masked = tracing._mask_text(text, roster())

        assert "Zemlak" not in masked

    def test_a_row_past_the_roster_cap_in_a_decoded_block_is_labelled(self):
        """
        GIVEN a roster that holds as many participants as it registers, and a stranger's row in
            a block that is one only once decoded
        WHEN the string is masked
        THEN the row has the next label
        """
        roster = _full_roster()
        text = _rows("Stranger Unknown (Hydrologist)", count_line="Number of opinions:&#32;")

        masked = tracing._mask_text(text, roster)

        assert masked == _rows("Expert 101")
        # Also where the head is a word of a registered name.
        shared = f"Number of opinions:&#32;1\n- Person&#58; {_VALUES}"
        assert tracing._mask_text(shared, roster) == _rows("Expert 102")

    def test_a_strangers_row_does_not_take_the_label_of_a_name_it_shares(self):
        """
        GIVEN a row that is one only once decoded, whose head is the first name of a known
            expert and no more
        WHEN the string is masked
        THEN the row has a label of its own, and the values are not given to the known expert
        """
        text = f"Number of opinions:&#32;1\n- Zdenka&#58; {_VALUES}"

        masked = tracing._mask_text(text, _experts(_ZDENKA))

        assert masked == _rows("Expert 2")

    def test_an_empty_head_labels_nothing_else(self):
        """
        GIVEN a block that is one only once decoded, with a row without a head, and text that
            holds the same marks
        WHEN the string is masked
        THEN no label is put into the text
        """
        text = _rows("", count_line="Number of opinions:&#32;") + "\nx - : y"

        assert tracing._mask_text(text, _experts(_ZDENKA)).endswith("\nx - : y")

    def test_a_head_that_holds_a_glued_name_gets_one_label(self):
        """
        GIVEN a row in a block that is one only once decoded, whose head glues a letter that a
            reference writes to a known expert's first name
        WHEN the string is masked
        THEN the whole head has one label, the row's own
        """
        text = _rows("Zdenka&#115; Vymyslena", count_line="Number of opinions:&#32;")

        masked = tracing._mask_text(text, _experts(_ZDENKA))

        assert masked == _rows("Expert 2")

    @pytest.mark.parametrize("outer", [" ", "&#32;"], ids=["plain", "reference"])
    @pytest.mark.parametrize("blank", ["&#32;", "&nbsp;", "\u00a0", "\u200b ", "&shy; "])
    def test_a_decoded_block_quoted_under_a_count_line_is_masked_whole(self, blank, outer):
        """
        GIVEN a line under a count line that quotes a block of two rows, whose own count line
            is one only as the panel shows it
        WHEN the string is masked
        THEN both rows are hidden
        """
        quoted = _rows("Alice Moore", "Bob Green", count_line=f"Number of opinions:{blank}")
        quoted = quoted.replace("\n", "\\n")
        text = f"Number of opinions:{outer}1\n- note words\\n{quoted}"

        masked = tracing._mask_text(text, _experts(_ZDENKA))

        assert "Alice" not in masked
        assert "Bob" not in masked

    @pytest.mark.parametrize(
        ("count_line", "line_break", "outer_break"),
        [
            ("Number of opinions:&#32;", "\\n", "\n"),
            ("Number of opinions: ", "&#10;", "\\n"),
        ],
        ids=["count line shown as one", "line breaks shown as such"],
    )
    def test_a_decoded_block_with_text_after_its_last_row_is_masked_whole(
        self, count_line, line_break, outer_break
    ):
        """
        GIVEN a line under a count line that quotes a block of two rows with words after them,
            where only the shown text has the count line or the line breaks
        WHEN the string is masked
        THEN both rows are hidden
        """
        quoted = _rows("Alice Moore", "Bob Green", count_line=count_line)
        quoted = f"{quoted}\n... and 3 more opinions".replace("\n", line_break)
        text = f"Number of opinions: 1{outer_break}- note{line_break}{quoted}"

        masked = tracing._mask_text(text, _experts(_ZDENKA))

        assert "Alice" not in masked
        assert "Bob" not in masked

    def test_the_text_between_a_row_mark_and_values_on_another_line_stays(self):
        """
        GIVEN an escaped line break in a block, and after it a line of real ones whose last
            holds values
        WHEN the string is masked
        THEN no text between them is lost
        """
        text = f"Number of opinions: 1\\n- see it\nThe spread is wide.\nBest: {_VALUES}"

        assert tracing._mask_text(text, _experts(_ZDENKA)) == text

    def test_a_name_between_two_blocks_on_one_escaped_line_is_masked(self):
        """
        GIVEN two blocks that are blocks only once decoded, with escaped line breaks, and
            between them a name that a reference to a sign touches
        WHEN the string is masked
        THEN the rows and the name have labels
        """
        block = _rows("Stranger Unknown", count_line="Number of opinions:&#32;")
        text = f"{block}\nask Zdenka&trade; now\n{block}".replace("\n", "\\n")

        masked = tracing._mask_text(text, _experts(_ZDENKA))

        rows = _rows("Expert 2")
        assert masked == f"{rows}\nask Expert 1TM now\n{rows}".replace("\n", "\\n")
        # A line break half written as a reference leaves nothing unmasked in the rows.
        assert "Stranger" not in tracing._mask_text(f"{text}\\&#110;", _experts(_ZDENKA))

    @pytest.mark.parametrize(
        "block",
        [
            pytest.param(_rows("Str&#97;nger Unknown"), id="head with a reference"),
            pytest.param(
                _rows("Stranger Unknown", count_line="Number of opinions:&#32;"),
                id="count line with a reference",
            ),
            pytest.param(
                _rows("Stranger Unknown", count_line="Number of opinions:\xa0"),
                id="count line with a no-break space",
            ),
        ],
    )
    def test_a_strangers_name_is_hidden_in_an_earlier_call(self, clients, block):
        """
        GIVEN a turn whose question names a stranger, whom only a later run's block, written
            with a reference, introduces to the roster
        WHEN the turn ends
        THEN the question is masked
        """
        settings = _enabled_settings()
        run = _start(settings, "What does Stranger Unknown think?", TurnRoster())
        with tracing.tracing_scope(settings, parent=run), ls.trace("child", inputs={}) as span:
            span.end(outputs={"block": block})

        tracing.end_turn(run, outputs={"answer": "a"})

        question = json.loads(clients[0].bodies[0])["inputs"]["question"]
        assert question == "What does Expert 1 think?"
        assert "Unknown" not in "\n".join(clients[0].bodies)

    def test_a_count_line_with_a_no_break_space_opens_a_block(self):
        """
        GIVEN a count line that holds a raw no-break space, above a stranger's row
        WHEN the string is masked
        THEN the row has a label
        """
        text = _rows("Stranger Unknown (Hydrologist)", count_line="Number of opinions:\xa0")

        masked = tracing._mask_text(text, _experts(_ZDENKA))

        assert masked == _rows("Expert 2")

    def test_a_fetched_position_is_hidden_where_it_is_written_as_stored(self):
        """
        GIVEN a stored position with a reference, and a text that writes it so in another case
        WHEN the text is masked
        THEN it is hidden, though its shown form is an acronym in another case
        """
        roster = _experts(("Zdenka Vymyslena", "R&amp;D"))

        assert tracing._mask_text("r&amp;d", roster) == "[position of Expert 1]"

    def test_a_strangers_position_is_hidden_where_it_is_written_as_the_row_has_it(self):
        """
        GIVEN a stranger's row whose position holds a reference, and after the block the
            position written so in another case
        WHEN the string is masked
        THEN the position is hidden there too
        """
        text = _rows("Stranger Unknown (R&amp;D)") + "\nthe r&amp;d unit"

        masked = tracing._mask_text(text, _experts(_ZDENKA))

        assert masked == _rows("Expert 2") + "\nthe [position of Expert 2] unit"

    def test_a_strangers_position_in_brackets_written_as_references_is_hidden(self):
        """
        GIVEN a stranger's row whose brackets are written as references, and after the block
            the position
        WHEN the string is masked
        THEN the position is hidden there too
        """
        text = _rows("Stranger Unknown &#40;Chief Diver&#41;") + "\nthe Chief Diver"

        masked = tracing._mask_text(text, _experts(_ZDENKA))

        assert masked == _rows("Expert 2") + "\nthe [position of Expert 2]"

    def test_a_label_written_with_a_reference_registers_nobody(self):
        """
        GIVEN a row whose head is a label with its space written as a reference
        WHEN the block is masked
        THEN the string stays, and the next stranger gets the next free label
        """
        roster = _experts(_ZDENKA)
        text = _rows("Expert&#32;1")

        assert tracing._mask_text(text, roster) == text
        assert roster.label_for("Somebody Else") == "Expert 2"

    def test_masking_many_decoded_rows_takes_linear_time(self):
        """
        GIVEN a roster that registers nobody more, and many strangers' rows in blocks that are
            blocks only once decoded
        WHEN their number grows sixteen times
        THEN the time per character stays about the same
        """
        roster = _full_roster()

        assert_linear_time(
            lambda n: "".join(
                f"Number of opinions:&#32;1\n- Name{number}: {_VALUES}\n" for number in range(n)
            ),
            600,
            lambda text: tracing._mask_text(text, roster),
        )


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
            _start(_enabled_settings(), "q", TurnRoster())

            tracing.shutdown_tracing()

            first.cleanup.assert_called_once()
            turn = _start(_enabled_settings(), "q", TurnRoster())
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
            _start(_enabled_settings(), "q", TurnRoster())

            tracing.shutdown_tracing()
            tracing.shutdown_tracing()

        client.cleanup.assert_called_once()

    def test_finishes_the_runs_being_masked_before_the_library_flushes(self):
        """
        GIVEN a turn that ended while the client's requests were held shut, and a second turn
            that never ended
        WHEN tracing is shut down, with the requests let through a moment later
        THEN the first turn's runs were sent before the library's cleanup ran, and the
            unfinished turn's runs were not sent at all
        """
        clients: list[_CapturingClient] = []

        def build(**kwargs):
            clients.append(_CapturingClient(**kwargs))
            return clients[-1]

        with patch.object(tracing, "_new_client", build):
            first = _start(_enabled_settings(), "ended", TurnRoster())
            _start(_enabled_settings(), "unfinished", TurnRoster())
            (client,) = clients
            client.gate.clear()
            tracing.end_turn(first, outputs={"answer": "a"})
            sent_at_cleanup: list[int] = []
            real_cleanup = client.cleanup
            client.cleanup = lambda *args, **kwargs: (
                sent_at_cleanup.append(len(client._bodies)),
                real_cleanup(*args, **kwargs),
            )
            threading.Timer(0.2, client.gate.set).start()

            tracing.shutdown_tracing()

        assert sent_at_cleanup == [2]
        assert all("unfinished" not in body for body in client._bodies)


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
    """Build the shared client as a capturing one and list the clients built."""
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

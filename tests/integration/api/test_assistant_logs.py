"""Integration tests that pin the assistant's logs: no record of a turn carries what a user wrote.

They cover /chat and /chat/stream in each mode, a traced turn, and a turn that fails with an
exception whose message holds text. They search the whole of each record: its message,
arguments and attributes, and the traceback text and the stack.

The model is the real chat client talking to a stub server on localhost (so the libraries'
own loggers run), or a scripted fake that raises. Tracing goes to a client that sends
nothing. Nothing here reaches a real model server, embedding server or LangSmith.
"""

import http.server
import io
import json
import logging
import sys
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from typing import Any, override
from unittest.mock import patch

import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatGenerationChunk, ChatResult

from api.assistant import deps
from api.assistant.agent import tracing
from api.assistant.agent.generation import raised_at
from api.middleware.unhandled_errors import UnhandledErrorMiddleware
from api.routes import assistant as assistant_routes
from tests.integration.api import test_assistant_chat as chat_tests
from tests.integration.api.conftest import (
    _HeaderOnlyClient,
    build_test_app,
    register_and_login,
)
from tests.integration.api.test_assistant_chat import (
    _ALL_MODES,
    _ANSWER_SENTINEL,
    CHAT,
    OWNER_LAST_NAME,
    STREAM,
    UNAVAILABLE_BODY,
    _CapturingClient,
    _CountingRetrieverFactory,
    _DownRetriever,
    _events,
    _owner_project,
    _scripted,
    _use_model,
    _watched_refunds,
)
from tests.shared.assistant_fakes import ScriptedToolCallingModel
from tests.shared.emitted_records import Emitted, SayAtEmit, emitted_records, the_record
from tests.shared.helpers import auth_header
from tests.shared.sentry_capture import KeepEnvelopes, app_sentry

# The chat tests' fixtures, reused as they are: ``_chat_settings`` gives every test explicit
# settings and empty caches (it applies to this module once it is named here), and
# ``configure`` changes settings in the middle of a test.
_chat_settings = chat_tests._chat_settings
configure = chat_tests.configure

_QUESTION_SENTINEL = "SENTINEL-QUESTION-5d80b4e6"
_NAME_SENTINEL = "Sentinelnameqzxwvk"
_POSITION_SENTINEL = "SENTINEL-POSITION-c41e8d07"
_ERROR_SENTINEL = "SENTINEL-ERROR-9b2f6a35"
_TEXT_SENTINELS = [
    _QUESTION_SENTINEL,
    _NAME_SENTINEL,
    OWNER_LAST_NAME,
    _POSITION_SENTINEL,
    _ANSWER_SENTINEL,
    _ERROR_SENTINEL,
]
_LIBRARY_PREFIXES = ("openai", "httpx", "httpcore")
_CHATTY_LOGGERS = [
    "openai",
    "httpx",
    "httpx2",
    "httpcore",
    "httpcore2",
    "langchain",
    "langchain_core",
    "langchain_openai",
    "langgraph",
    "langsmith",
    "api",
    "",
]


class _StubModelServer(http.server.ThreadingHTTPServer):
    """A model server on localhost that follows a script instead of running a model.

    A request that offers tools and has not yet been given a tool's reply is answered with a
    call of ``get_project_opinions`` for ``project_id``; every other request is answered with
    one fixed sentence. The bodies of all requests are kept, so a test can see what the
    application sent.

    :param project_id: The project the scripted tool call asks about.
    """

    def __init__(self, project_id: str) -> None:
        super().__init__(("127.0.0.1", 0), _StubModelHandler)
        self.project_id = project_id
        self.bodies: list[dict[str, Any]] = []

    @property
    def base_url(self) -> str:
        """The URL the application's model client is pointed at."""
        return f"http://127.0.0.1:{self.server_address[1]}/v1"


class _StubModelHandler(http.server.BaseHTTPRequestHandler):
    server: _StubModelServer

    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        self.server.bodies.append(request)
        roles = [message["role"] for message in request["messages"]]
        if request.get("tools") and "tool" not in roles:
            message: dict[str, Any] = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "get_project_opinions",
                            "arguments": json.dumps({"project_id": self.server.project_id}),
                        },
                    }
                ],
            }
            finish_reason = "tool_calls"
        else:
            message = {"role": "assistant", "content": f"It says {_ANSWER_SENTINEL}."}
            finish_reason = "stop"
        body = json.dumps(
            {
                "id": "chatcmpl-stub",
                "object": "chat.completion",
                "created": 0,
                "model": "test-answer-model",
                "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Keep the stub quiet."""


@contextmanager
def _stub_model_server(project_id: str) -> Iterator[_StubModelServer]:
    """Run the scripted model server on a free local port until the block ends."""
    server = _StubModelServer(project_id)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


_ENDPOINTS = [CHAT, STREAM]
_ENDPOINT_IDS = ["chat", "stream"]


class _StreamingStubHandler(_StubModelHandler):
    """The stub model, which also answers a streamed request in server-sent events."""

    @override
    def do_POST(self) -> None:
        """Answer a streamed request here, and any other as the parent class does."""
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        request = json.loads(raw)
        if not request.get("stream"):
            self.rfile = io.BytesIO(raw)
            super().do_POST()
            return
        self.server.bodies.append(request)
        pieces = ["It says ", f"{_ANSWER_SENTINEL}."]
        frames: list[dict[str, Any]] = [
            {"delta": {"role": "assistant", "content": piece}, "finish_reason": None}
            for piece in pieces
        ]
        frames.append({"delta": {}, "finish_reason": "stop"})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for frame in frames:
            chunk = {
                "id": "chatcmpl-stub",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "test-answer-model",
                "choices": [{"index": 0, **frame}],
            }
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


@contextmanager
def _streaming_stub_server(project_id: str) -> Iterator[_StubModelServer]:
    """Run the stub model server with a handler that can also stream."""
    with _stub_model_server(project_id) as server:
        server.RequestHandlerClass = _StreamingStubHandler
        yield server


@contextmanager
def _captured_tracing(
    monkeypatch: pytest.MonkeyPatch, configure: Callable[..., None]
) -> Iterator[list[_CapturingClient]]:
    """Switch tracing on and build the shared client as one that keeps what it would send."""
    monkeypatch.setenv("ASSISTANT_LANGSMITH_API_KEY", "ls-key")  # pragma: allowlist secret
    configure(ASSISTANT_LANGSMITH_ENABLED="true", ASSISTANT_LANGSMITH_PROJECT="logs")
    built: list[_CapturingClient] = []

    def build(**kwargs: Any) -> _CapturingClient:
        built.append(_CapturingClient(**kwargs))
        return built[-1]

    with patch.object(tracing, "_new_client", build):
        yield built


def _post_capturing_records(
    client: TestClient, endpoint: str, body: dict[str, Any], token: str
) -> tuple[Any, list[logging.LogRecord], list[Emitted]]:
    """Post a turn, with every logger a library or the application writes to at DEBUG.

    Each record is rendered as it is emitted (see ``tests/shared/emitted_records.py``): a
    record keeps its exception, and the chain of causes the exception hangs on can be gone
    once the request has returned. The test client does not raise a failure of the app: it is
    answered as a client sees it.

    :return: The response, the records, and the same records with what each said when emitted
        (the input of ``_assert_records_hold_no_text``).
    """
    with emitted_records(_CHATTY_LOGGERS) as emitted:
        response = TestClient(client.app, raise_server_exceptions=False).post(
            endpoint, json=body, headers=auth_header(token)
        )
    seen = emitted()
    return response, [e.record for e in seen], seen


def _assert_records_hold_no_text(records: list[Emitted]) -> None:
    """Fail when any record said, as it was emitted, anything a user or a model wrote.

    What a record said holds its message, arguments, attributes, stack and the traceback with
    the chain of causes and their messages.
    """
    for emitted in records:
        for sentinel in _TEXT_SENTINELS:
            assert sentinel not in emitted.text, (
                f"{emitted.record.name} logged {sentinel}: {emitted.record.getMessage()}"
            )


class _RaisingModel(ScriptedToolCallingModel):
    """A model that fails with an exception whose message holds text, whichever way it is called."""

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
        """Raise at once, as a model call that was not streamed."""
        raise RuntimeError(f"the model failed on {_ERROR_SENTINEL}")

    async def _astream(
        self, messages: list[BaseMessage], *args: Any, **kwargs: Any
    ) -> AsyncIterator[ChatGenerationChunk]:
        """Raise at once, as a streamed call; the ``yield`` makes this an async generator."""
        raise RuntimeError(f"the model failed on {_ERROR_SENTINEL}")
        yield  # pragma: no cover


class TestLogsOfAnAnsweredTurnCarryNoText:
    """No record of an answered turn holds the question, a member's data or the answer."""

    @pytest.mark.parametrize("traced", [False, True], ids=["untraced", "traced"])
    @pytest.mark.parametrize("mode", _ALL_MODES)
    @pytest.mark.parametrize("endpoint", _ENDPOINTS, ids=_ENDPOINT_IDS)
    def test_no_record_holds_what_a_user_or_the_model_wrote(
        self, assistant_settings, client, configure, monkeypatch, endpoint, mode, traced
    ):
        """
        GIVEN the real chat client talking to a stub server on localhost, sentinel strings
            in the question, in an expert's first name and position and in the model's
            answer, every library logger at DEBUG, and tracing on or off
        WHEN a turn is answered through /chat or /chat/stream in each mode
        THEN the answer carries the model's sentinel (so the turn ran through the client),
            the model was shown the question, the name and the position (workflow and hybrid
            read the project ahead; the tool modes through the tool), some library record was
            captured (so the capture is live), the app's own assistant_turn record was captured,
            no trace client was built even when tracing is on, and no record's message,
            arguments, attributes, traceback or stack holds a sentinel
        """
        # GIVEN
        owner = _owner_project(client, position=_POSITION_SENTINEL, first_name=_NAME_SENTINEL)
        body = {"message": f"Question {_QUESTION_SENTINEL}?", "project_id": owner["id"]}
        tracing_scope: AbstractContextManager[list[_CapturingClient]] = (
            _captured_tracing(monkeypatch, configure) if traced else nullcontext([])
        )
        with tracing_scope as trace_clients, _streaming_stub_server(owner["id"]) as server:
            configure(ASSISTANT_MODE=mode, ASSISTANT_ANSWER_LLM_BASE_URL=server.base_url)

            # WHEN
            response, records, emitted = _post_capturing_records(
                client, endpoint, body, owner["token"]
            )

        # THEN
        assert response.status_code == 200
        if endpoint == CHAT:
            answer = response.json()["answer"]
        else:
            events = _events(response.text)
            assert events[-1][0] == "done"
            answer = events[-1][1]["answer"]
        assert _ANSWER_SENTINEL in answer
        sent = json.dumps(server.bodies)
        for shown in (_QUESTION_SENTINEL, _NAME_SENTINEL, _POSITION_SENTINEL):
            assert shown in sent
        assert any(record.name.split(".")[0].startswith(_LIBRARY_PREFIXES) for record in records)
        assert any(getattr(record, "event", "") == "assistant_turn" for record in records)
        if traced:
            assert trace_clients == []  # the turn names a project, so it is not recorded
        _assert_records_hold_no_text(emitted)


class TestLogsOfAFailedStreamCarryNoText:
    """A stream turn that fails on text the model's exception holds writes no record with it."""

    @pytest.mark.parametrize("traced", [False, True], ids=["untraced", "traced"])
    @pytest.mark.parametrize("mode", _ALL_MODES)
    def test_no_record_holds_the_message_of_the_models_exception(
        self, assistant_settings, client, configure, monkeypatch, mode, traced
    ):
        """
        GIVEN a model that raises an exception whose message holds a sentinel, the question,
            the project's data and every logger at DEBUG, and tracing on or off
        WHEN a turn is posted through /chat/stream in each mode
        THEN the stream ends with its error event holding the fixed public text, the failure
            was recorded as a RuntimeError (so the stub model's exception is what failed and
            the capture is live), no trace client was built even when tracing is on, and no
            record's message, arguments, attributes, traceback or stack holds a sentinel
        """
        # GIVEN
        owner = _owner_project(client, position=_POSITION_SENTINEL, first_name=_NAME_SENTINEL)
        body = {"message": f"Question {_QUESTION_SENTINEL}?", "project_id": owner["id"]}
        tracing_scope: AbstractContextManager[list[_CapturingClient]] = (
            _captured_tracing(monkeypatch, configure) if traced else nullcontext([])
        )
        with tracing_scope as trace_clients:
            configure(ASSISTANT_MODE=mode)
            _use_model(client, _RaisingModel(responses=[]))

            # WHEN
            response, records, emitted = _post_capturing_records(
                client, STREAM, body, owner["token"]
            )

        # THEN
        assert response.status_code == 200
        assert _events(response.text)[-1] == (
            "error",
            {"code": 500, "detail": "Internal server error"},
        )
        assert _ERROR_SENTINEL not in response.text
        failure = [r for r in records if getattr(r, "event", "") == "assistant_stream_failed"]
        assert {getattr(r, "reason", "") for r in failure} == {"RuntimeError"}
        if traced:
            assert trace_clients == []  # the turn names a project, so it is not recorded
        _assert_records_hold_no_text(emitted)


class TestLogsOfAFailedChatTurnCarryNoText:
    """A /chat turn that fails on text the model's exception holds writes no record with it."""

    @pytest.mark.parametrize("traced", [False, True], ids=["untraced", "traced"])
    @pytest.mark.parametrize("mode", _ALL_MODES)
    def test_no_record_holds_the_message_of_the_models_exception(
        self, assistant_settings, client, configure, monkeypatch, mode, traced
    ):
        """
        GIVEN a model that raises an exception whose message holds a sentinel, the question,
            the project's data and every logger at DEBUG, and tracing on or off
        WHEN a turn is posted through /chat in each mode
        THEN the answer is the fixed 500 body without the sentinel, the failure was recorded
            once as an assistant_error event naming a RuntimeError, where it was raised and the
            request id (so the stub model's exception is what failed and the capture is live),
            no trace client was built even when tracing is on, and no record's message,
            arguments, attributes, traceback or stack holds a sentinel
        """
        # GIVEN
        owner = _owner_project(client, position=_POSITION_SENTINEL, first_name=_NAME_SENTINEL)
        body = {"message": f"Question {_QUESTION_SENTINEL}?", "project_id": owner["id"]}
        tracing_scope: AbstractContextManager[list[_CapturingClient]] = (
            _captured_tracing(monkeypatch, configure) if traced else nullcontext([])
        )
        with tracing_scope as trace_clients:
            configure(ASSISTANT_MODE=mode)
            _use_model(client, _RaisingModel(responses=[]))

            # WHEN
            response, records, emitted = _post_capturing_records(client, CHAT, body, owner["token"])

        # THEN
        assert response.status_code == 500
        assert response.json() == {"detail": "Internal server error"}
        assert _ERROR_SENTINEL not in response.text
        (failure,) = [r for r in records if getattr(r, "event", "") == "assistant_error"]
        assert failure.exception_type == "RuntimeError"  # type: ignore[attr-defined]
        assert failure.path == CHAT  # type: ignore[attr-defined]
        assert failure.request_id  # type: ignore[attr-defined]
        assert failure.where  # type: ignore[attr-defined]
        if traced:
            assert trace_clients == []  # the turn names a project, so it is not recorded
        _assert_records_hold_no_text(emitted)


class TestLogsOfARecordedTurnCarryNoText:
    """A turn without a project is recorded, and still writes no record with its text."""

    @pytest.mark.parametrize("endpoint", _ENDPOINTS, ids=_ENDPOINT_IDS)
    def test_no_record_of_an_answered_turn_holds_its_text(
        self, assistant_settings, client, configure, monkeypatch, endpoint
    ):
        """
        GIVEN tracing on, the real chat client talking to a stub server on localhost, a
            question with no project and every library logger at DEBUG
        WHEN the turn is answered through /chat or /chat/stream
        THEN the trace client received the question and the answer, and no record holds
            either
        """
        # GIVEN
        token = register_and_login(client, "recorded-logs@example.com")
        body = {"message": f"Question {_QUESTION_SENTINEL}?"}
        with (
            _captured_tracing(monkeypatch, configure) as trace_clients,
            _streaming_stub_server("no-project") as server,
        ):
            configure(ASSISTANT_MODE="workflow", ASSISTANT_ANSWER_LLM_BASE_URL=server.base_url)

            # WHEN
            response, records, emitted = _post_capturing_records(client, endpoint, body, token)

        # THEN
        assert response.status_code == 200
        (recorder,) = trace_clients
        payload = "\n".join(recorder.bodies)
        assert _QUESTION_SENTINEL in payload
        assert _ANSWER_SENTINEL in payload
        assert any(getattr(record, "event", "") == "assistant_turn" for record in records)
        _assert_records_hold_no_text(emitted)

    @pytest.mark.parametrize("endpoint", _ENDPOINTS, ids=_ENDPOINT_IDS)
    def test_no_record_of_a_failed_turn_holds_its_text(
        self, assistant_settings, client, configure, monkeypatch, endpoint
    ):
        """
        GIVEN tracing on, a question with no project and a model that raises an exception
            whose message holds a sentinel
        WHEN the turn is posted through /chat or /chat/stream
        THEN the trace client received the question, and no record holds it or the
            exception's text
        """
        # GIVEN
        token = register_and_login(client, "recorded-failure@example.com")
        body = {"message": f"Question {_QUESTION_SENTINEL}?"}
        with _captured_tracing(monkeypatch, configure) as trace_clients:
            _use_model(client, _RaisingModel(responses=[]))

            # WHEN
            response, _records, emitted = _post_capturing_records(client, endpoint, body, token)

        # THEN
        assert response.status_code == (500 if endpoint == CHAT else 200)
        assert _ERROR_SENTINEL not in response.text
        (recorder,) = trace_clients
        assert _QUESTION_SENTINEL in "\n".join(recorder.bodies)
        _assert_records_hold_no_text(emitted)


class _PreparationFailsOnText(_DownRetriever):
    """A retriever whose search fails with an exception that no handler maps, holding text."""

    def __init__(self) -> None:
        super().__init__(RuntimeError(f"the search failed on {_ERROR_SENTINEL}"))


class TestAnUnmappedFailureWhilePreparingGivesTheChargesBack:
    """A turn that fails on text while it is prepared gives its messages back and records no text."""

    @pytest.mark.parametrize("endpoint", _ENDPOINTS, ids=_ENDPOINT_IDS)
    def test_the_charges_come_back_and_no_record_holds_the_text(
        self, assistant_settings, client, configure, endpoint
    ):
        """
        GIVEN a budget of one message per hour, a global ceiling of one, every logger at DEBUG
            and a retriever whose search fails with a RuntimeError whose message holds a sentinel
        WHEN a message is posted, and the retriever recovers and the message is posted again
        THEN the first is the fixed 500, each counter gave its message back once and the model
            was never asked, no record holds a sentinel, the failure was recorded once naming
            the RuntimeError, and the second is answered, not 429 or 503
        """
        # GIVEN
        configure(
            ASSISTANT_MODE="workflow",
            ASSISTANT_RATE_LIMIT_PER_HOUR="1",
            ASSISTANT_GLOBAL_TURNS_PER_HOUR="1",
        )
        owner = _owner_project(client, position=_POSITION_SENTINEL, first_name=_NAME_SENTINEL)
        body = {"message": f"Question {_QUESTION_SENTINEL}?", "project_id": owner["id"]}
        model = _scripted("fine")
        _use_model(client, model)
        client.app.dependency_overrides[deps.get_docs_retriever] = _PreparationFailsOnText

        with _watched_refunds() as (user_refund, global_refund):
            # WHEN
            failed, records, emitted = _post_capturing_records(
                client, endpoint, body, owner["token"]
            )

            # THEN
            assert failed.status_code == 500
            assert failed.json() == {"detail": "Internal server error"}
            assert _ERROR_SENTINEL not in failed.text
            assert (user_refund.call_count, global_refund.call_count) == (1, 1)
            assert model.seen == []
            (failure,) = [r for r in records if getattr(r, "event", "") == "assistant_error"]
            assert failure.exception_type == "RuntimeError"  # type: ignore[attr-defined]
            assert failure.where  # type: ignore[attr-defined]
            _assert_records_hold_no_text(emitted)
            client.app.dependency_overrides[deps.get_docs_retriever] = _CountingRetrieverFactory()
            answered = client.post(
                endpoint, json={"message": "again"}, headers=auth_header(owner["token"])
            )
            assert answered.status_code == 200


class TestSentryEventsOfAFailedChatTurnCarryNoText:
    """The error tracker receives the failure of a chat turn without the text in it."""

    @pytest.mark.parametrize("mode", _ALL_MODES)
    @pytest.mark.parametrize("endpoint", _ENDPOINTS, ids=_ENDPOINT_IDS)
    def test_no_event_holds_the_message_of_the_models_exception(
        self, assistant_settings, client, configure, endpoint, mode
    ):
        """
        GIVEN Sentry started by the app's own _init_sentry, with a transport that keeps
            envelopes, and a model that raises an exception whose message holds a sentinel
        WHEN a turn is posted through /chat or /chat/stream in each mode
        THEN the failure reached Sentry as an event that names the RuntimeError (so the capture
            is live and is this failure) and no item of any envelope holds a sentinel
        """
        # GIVEN
        owner = _owner_project(client, position=_POSITION_SENTINEL, first_name=_NAME_SENTINEL)
        body = {"message": f"Question {_QUESTION_SENTINEL}?", "project_id": owner["id"]}
        configure(ASSISTANT_MODE=mode)
        _use_model(client, _RaisingModel(responses=[]))

        # WHEN
        with app_sentry() as transport:
            _post_capturing_records(client, endpoint, body, owner["token"])
            sentry_sdk.flush()

        # THEN
        assert any(
            "RuntimeError" in json.dumps(event, default=str) for event in transport.items("event")
        )
        sent = transport.serialized()
        for sentinel in _TEXT_SENTINELS:
            assert sentinel not in sent


class _ProviderErrorHandler(_StubModelHandler):
    """A model server that refuses every request with a 400 whose message holds a sentinel."""

    @override
    def do_POST(self) -> None:
        """Read the request and answer the provider's error body."""
        self.server.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        body = json.dumps(
            {"error": {"message": f"bad request {_ERROR_SENTINEL}", "type": "invalid_request"}}
        ).encode()
        self.send_response(400)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TestSentryEventsOfAProviderErrorCarryNoText:
    """The error tracker receives a refusal by the model provider without the provider's text."""

    @pytest.mark.parametrize("mode", ["workflow", "agent"])
    def test_no_event_holds_the_message_of_the_providers_error(
        self, assistant_settings, client, configure, mode
    ):
        """
        GIVEN Sentry started by the app's own _init_sentry, with a transport that keeps
            envelopes, and the real chat client talking to a stub server on localhost that
            answers 400 with a sentinel in the error message
        WHEN a turn is posted through /chat
        THEN the turn failed with the fixed 503, the stub was reached (so the real client made
            the call), Sentry received the record of that failure as an event, and no item of
            any envelope holds a sentinel
        """
        # GIVEN
        owner = _owner_project(client, position=_POSITION_SENTINEL, first_name=_NAME_SENTINEL)
        body = {"message": f"Question {_QUESTION_SENTINEL}?", "project_id": owner["id"]}
        with _streaming_stub_server(owner["id"]) as server:
            server.RequestHandlerClass = _ProviderErrorHandler
            configure(ASSISTANT_MODE=mode, ASSISTANT_ANSWER_LLM_BASE_URL=server.base_url)

            # WHEN
            with app_sentry() as transport:
                response, _, _ = _post_capturing_records(client, CHAT, body, owner["token"])
                sentry_sdk.flush()

        # THEN
        assert response.status_code == 503
        assert response.json() == UNAVAILABLE_BODY
        assert server.bodies
        # The 503's own log record became an event (so the capture is live and is this failure).
        assert any(
            event.get("extra", {}).get("event") == "assistant_unavailable"
            for event in transport.items("event")
        )
        sent = transport.serialized()
        for sentinel in _TEXT_SENTINELS:
            assert sentinel not in sent


class _FrameCodeError(Exception):
    """An exception of our own stream code, whose message holds a sentinel."""


@pytest.fixture
def guarded_client(test_engine) -> Iterator[TestClient]:
    """Build the test app with the real app's ``UnhandledErrorMiddleware`` added.

    The integration tests' app leaves the guard out on purpose, so that a broken test fails at
    its bug; here it is added, since the stack a stream that fails midway runs through is part
    of what is checked. It is added after ``create_test_app()`` built its own middleware, so it
    sits outermost here, not innermost as in the real app; what matters is that it re-raises
    once the response has started, as in the real app. List ``assistant_settings`` before this
    fixture.
    """
    app = build_test_app(test_engine)
    app.add_middleware(UnhandledErrorMiddleware)
    with _HeaderOnlyClient(app) as test_client:
        yield test_client


def _stream_that_fails_after_its_first_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> list[_FrameCodeError]:
    """Make the route's own frame code raise once the first frame is out, so the 200 has started.

    :param monkeypatch: Undoes the replacement when the test ends.
    :return: The exceptions raised, in order, so a test can ask where each was raised.
    """
    raised: list[_FrameCodeError] = []
    real_frames = assistant_routes._event_frames

    async def failing_frames(*args: Any, **kwargs: Any) -> AsyncIterator[str]:
        frames = real_frames(*args, **kwargs)
        try:
            async for frame in frames:
                yield frame
                error = _FrameCodeError(f"our frame code failed on {_ERROR_SENTINEL}")
                raised.append(error)
                raise error
        finally:
            await frames.aclose()

    monkeypatch.setattr(assistant_routes, "_event_frames", failing_frames)
    return raised


class TestAStreamFailingAfterItStartedNamesTheTypeAndPlace:
    """Once the 200 has started no handler answers, and the failure's report still says where."""

    @staticmethod
    def _post(
        client: TestClient, monkeypatch: pytest.MonkeyPatch, configure: Callable[..., None]
    ) -> tuple[Any, list[Emitted], _FrameCodeError, KeepEnvelopes]:
        """Post a streamed turn whose frame code fails after the first frame.

        :return: The response, every record as it said it when emitted, the exception our code
            raised, and the transport that kept what Sentry would have sent.
        """
        owner = _owner_project(client, position=_POSITION_SENTINEL, first_name=_NAME_SENTINEL)
        body = {"message": f"Question {_QUESTION_SENTINEL}?", "project_id": owner["id"]}
        raised = _stream_that_fails_after_its_first_frame(monkeypatch)
        with _streaming_stub_server(owner["id"]) as server:
            configure(ASSISTANT_ANSWER_LLM_BASE_URL=server.base_url)
            with app_sentry() as transport:
                response, _, emitted = _post_capturing_records(client, STREAM, body, owner["token"])
                sentry_sdk.flush()
        (error,) = raised
        return response, emitted, error, transport

    def test_the_record_of_the_failure_names_the_type_and_place_and_no_text(
        self, assistant_settings, guarded_client, configure, monkeypatch
    ):
        """
        GIVEN a stream whose own frame code raises after the first frame, with an exception
            whose message holds a sentinel, the question and the project's data
        WHEN the turn is posted through /chat/stream
        THEN the response started (200), the record of the unhandled exception shows, in the
            traceback it printed as it was emitted, the type of the exception our code raised
            and the file and line where it was raised, and no record says a sentinel
        """
        # WHEN
        response, emitted, error, _ = self._post(guarded_client, monkeypatch, configure)

        # THEN
        assert response.status_code == 200
        printed = the_record(emitted, "unhandled_exception").text
        assert "_FrameCodeError" in printed
        assert raised_at(error) in printed
        assert raised_at(error).startswith("tests/integration/api/test_assistant_logs.py:")
        _assert_records_hold_no_text(emitted)

    def test_the_error_report_names_the_type_and_place_and_no_text(
        self, assistant_settings, guarded_client, configure, monkeypatch
    ):
        """
        GIVEN a stream whose own frame code raises after the first frame, with an exception
            whose message holds a sentinel, and Sentry started by the app's own _init_sentry
        WHEN the turn is posted through /chat/stream
        THEN the unhandled failure reached Sentry as an event, one of its exceptions names the
            type our code raised and the file and line where it was raised, and no item of any
            envelope holds a sentinel
        """
        # WHEN
        response, _, error, transport = self._post(guarded_client, monkeypatch, configure)

        # THEN
        assert response.status_code == 200
        values = [
            value
            for event in transport.items("event")
            for value in (event.get("exception") or {}).get("values", [])
        ]
        assert any(
            "_FrameCodeError" in value.get("value", "")
            and raised_at(error) in value.get("value", "")
            for value in values
        ), [value.get("value") for value in values]
        sent = transport.serialized()
        for sentinel in _TEXT_SENTINELS:
            assert sentinel not in sent

    def test_the_record_names_the_failed_turn_as_the_first_exception_of_its_chain(
        self, assistant_settings, guarded_client, configure, monkeypatch
    ):
        """
        GIVEN a stream whose own frame code raises after the first frame
        WHEN the turn is posted through /chat/stream
        THEN the record of the unhandled exception has the exception_type Starlette raised and
            the failed-turn error as its root_cause_type
        """
        # WHEN
        _, emitted, _, _ = self._post(guarded_client, monkeypatch, configure)

        # THEN
        record = the_record(emitted, "unhandled_exception").record
        assert record.exception_type == "RuntimeError"  # type: ignore[attr-defined]
        assert record.root_cause_type == "AssistantTurnFailedError"  # type: ignore[attr-defined]


def _record_with(**fields: Any) -> logging.LogRecord:
    """Build a record whose message is clean, with the given fields set on it."""
    record = logging.LogRecord("api.x", logging.ERROR, __file__, 1, "Fixed message", None, None)
    for name, value in fields.items():
        setattr(record, name, value)
    return record


def _emitted(record: logging.LogRecord) -> list[Emitted]:
    """Hand a record to the emit-time handler, as a logger would, and return what it kept."""
    handler = SayAtEmit()
    handler.emit(record)
    return handler.seen


class TestTheDetectorSeesText:
    """The search for text in records reads the places a clean message does not show."""

    def test_a_sentinel_only_in_the_exception_of_a_record_is_found(self):
        """
        GIVEN a record with a clean message whose exc_info holds an exception carrying a sentinel
        WHEN the records are searched for text
        THEN the search fails on that sentinel
        """
        # GIVEN
        try:
            raise RuntimeError(f"failed on {_ERROR_SENTINEL}")
        except RuntimeError:
            record = _record_with(exc_info=sys.exc_info())

        # WHEN/THEN
        with pytest.raises(AssertionError, match=_ERROR_SENTINEL):
            _assert_records_hold_no_text(_emitted(record))

    def test_a_sentinel_only_in_a_chained_cause_is_found_after_the_cause_is_cleared(self):
        """
        GIVEN a record with a clean message whose exc_info holds a clean exception raised from
            a cause that carries a sentinel, handed to the emit-time handler, and then the
            cause is cleared from the exception, as the request's own teardown was seen to do
        WHEN the records are searched for text
        THEN the search fails on that sentinel, since it read the chain when the record was emitted
        """
        # GIVEN
        try:
            try:
                raise RuntimeError(f"failed on {_ERROR_SENTINEL}")
            except RuntimeError as cause:
                raise ValueError("a clean message") from cause
        except ValueError as error:
            record = _record_with(exc_info=sys.exc_info())
            emitted = _emitted(record)
            error.__cause__ = None
            error.__suppress_context__ = True

        # WHEN/THEN
        assert _ERROR_SENTINEL not in logging.Formatter().formatException(record.exc_info)
        with pytest.raises(AssertionError, match=_ERROR_SENTINEL):
            _assert_records_hold_no_text(emitted)

    def test_a_sentinel_only_in_the_cached_traceback_text_is_found(self):
        """
        GIVEN a record with a clean message and no exc_info whose exc_text holds a sentinel
        WHEN the records are searched for text
        THEN the search fails on that sentinel
        """
        # GIVEN
        record = _record_with(exc_text=f"RuntimeError: failed on {_ERROR_SENTINEL}")

        # WHEN/THEN
        with pytest.raises(AssertionError, match=_ERROR_SENTINEL):
            _assert_records_hold_no_text(_emitted(record))

    def test_a_record_that_propagates_from_a_logger_to_the_root_is_kept_once(self):
        """
        GIVEN the emit-time handler on the ``api`` logger and on the root logger, with
            ``api`` propagating to the root, as on a worker where setup_logging has not run
        WHEN one record is logged on ``api``
        THEN the record is kept once, so ``the_record`` finds exactly one
        """
        # GIVEN
        api_logger = logging.getLogger("api")
        propagate = api_logger.propagate
        api_logger.propagate = True
        try:
            # WHEN
            with emitted_records(["api", ""]) as emitted:
                api_logger.error("Fixed message", extra={"event": "propagating"})

            # THEN
            assert len(the_record(emitted(), "propagating").text) > 0
            assert len(emitted()) == 1
        finally:
            api_logger.propagate = propagate

    def test_two_distinct_records_with_the_same_content_are_both_kept(self):
        """
        GIVEN two distinct records with the same name, level, message and extras
        WHEN both are handed to one emit-time handler
        THEN both are kept, so a record is never dropped for what it says
        """
        # GIVEN
        first = _record_with(event="same")
        second = _record_with(event="same")
        handler = SayAtEmit()

        # WHEN
        handler.emit(first)
        handler.emit(second)

        # THEN
        assert [emitted.record for emitted in handler.seen] == [first, second]

    def test_a_clean_record_passes(self):
        """
        GIVEN a record with a clean message and no exception
        WHEN the records are searched for text
        THEN the search passes
        """
        # WHEN/THEN
        _assert_records_hold_no_text(_emitted(_record_with()))

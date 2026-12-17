"""Tests for the assistant's dependency factories (fakes only, no network)."""

import asyncio
import logging
import threading
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any, ClassVar
from unittest.mock import AsyncMock, MagicMock, call, patch
from uuid import UUID, uuid4

import fakeredis
import httpx
import openai
import pytest
import redis
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from api.assistant import deps, rate_limit
from api.assistant.agent.context import AssistantContext
from api.assistant.errors import (
    AssistantBusyError,
    AssistantRateLimitedError,
    AssistantTurnFailedError,
    AssistantUnavailableError,
)
from api.assistant.exception_handlers import UNAVAILABLE_DETAIL, assistant_unavailable_handler
from api.assistant.rag.models import make_answer_model, make_chat_model
from api.assistant.rag.retrieval import RetrievalConfig
from api.assistant.rag.store import CollectionUnavailableError
from api.assistant.rate_limit import (
    GLOBAL_KEY,
    Charge,
    InMemoryAssistantThrottle,
    RedisAssistantThrottle,
    get_assistant_address_throttle,
    get_assistant_global_throttle,
    get_assistant_throttle,
)
from api.config import Settings
from api.error_hooks import loop_exception_handler
from api.exceptions import BeCoMeAPIError, ValidationError
from api.schemas.assistant import AssistantChatRequest
from tests.shared.assistant_fakes import tagged
from tests.shared.helpers import captured_log_records

PROJECT_ID = "3f2b8c1e-5d4a-4e6f-9a7b-1c2d3e4f5a6b"
ADDRESS_CHARGE = Charge("addr:0f", allowed=True)


@pytest.fixture(autouse=True)
def _isolated_caches(monkeypatch, tmp_path):
    """Keep the factories away from the repository's .env and from each other's caches."""
    monkeypatch.chdir(tmp_path)
    deps.clear_caches()
    yield
    deps.clear_caches()


def _settings(**overrides: Any) -> Settings:
    fields: dict[str, Any] = {
        "secret_key": "test-secret-key",  # pragma: allowlist secret
        "assistant_retrieval_k": 3,
        "assistant_vector_db_url": "postgresql+psycopg://x@127.0.0.1:1/x",
    }
    return Settings(**{**fields, **overrides})


def _engine() -> MagicMock:
    """Stand in for a PGEngine whose close is awaitable."""
    return MagicMock(name="engine", close=AsyncMock())


def _request(client_host: str = "203.0.113.5") -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/assistant/chat",
        "headers": [],
        "app": FastAPI(),
        "client": (client_host, 12345),
    }
    return Request(scope)


class TestModelFactories:
    """The two models are different objects, each built once per process."""

    def test_the_answer_model_is_built_by_the_answer_factory_and_cached(self):
        """
        GIVEN the answer factory patched
        WHEN the answer model is requested twice
        THEN one model is built, by make_answer_model and not by make_chat_model
        """
        # GIVEN
        settings = _settings()
        with (
            patch.object(deps, "get_settings", return_value=settings),
            patch.object(deps, "make_answer_model", return_value=MagicMock()) as make_answer,
            patch.object(deps, "make_chat_model", return_value=MagicMock()) as make_query,
        ):
            # WHEN
            first = deps.get_answer_model()
            second = deps.get_answer_model()

        # THEN
        assert first is second
        make_answer.assert_called_once_with(settings)
        make_query.assert_not_called()

    def test_the_query_model_is_built_by_the_chat_factory_and_cached(self):
        """
        GIVEN the chat factory patched
        WHEN the query model is requested twice
        THEN one model is built, by make_chat_model and not by make_answer_model
        """
        # GIVEN
        settings = _settings()
        with (
            patch.object(deps, "get_settings", return_value=settings),
            patch.object(deps, "make_answer_model", return_value=MagicMock()) as make_answer,
            patch.object(deps, "make_chat_model", return_value=MagicMock()) as make_query,
        ):
            # WHEN
            first = deps.get_query_model()
            second = deps.get_query_model()

        # THEN
        assert first is second
        make_query.assert_called_once_with(settings)
        make_answer.assert_not_called()


class TestGetDocsRetriever:
    """The retriever searches with the query model and returns the configured number of passages."""

    @staticmethod
    def _build(settings: Settings) -> SimpleNamespace:
        query_model = MagicMock(name="query_model")
        answer_model = MagicMock(name="answer_model")
        with (
            patch.object(deps, "get_settings", return_value=settings),
            patch.object(deps, "get_query_model", return_value=query_model),
            patch.object(deps, "get_answer_model", return_value=answer_model),
            patch.object(deps, "make_engine") as make_engine,
            patch.object(deps, "open_store") as open_store,
            patch.object(deps, "make_embeddings") as make_embeddings,
            patch.object(deps, "DocsRetriever") as retriever_cls,
        ):
            deps.get_docs_retriever()
        return SimpleNamespace(
            retriever_kwargs=retriever_cls.call_args.kwargs,
            query_model=query_model,
            answer_model=answer_model,
            make_engine=make_engine,
            open_store=open_store,
            make_embeddings=make_embeddings,
        )

    def test_the_retriever_gets_the_query_model_never_the_answer_model(self):
        """
        GIVEN the default retrieval config, which translates the query first
        WHEN the retriever is built
        THEN its model is the query model, and the answer model is not asked for at all
        """
        # WHEN
        built = self._build(_settings())

        # THEN
        assert built.retriever_kwargs["llm"] is built.query_model
        assert built.retriever_kwargs["llm"] is not built.answer_model

    def test_the_retriever_returns_the_configured_number_of_passages(self):
        """
        GIVEN assistant_retrieval_k set to 4
        WHEN the retriever is built
        THEN its config asks for 4 passages, and every other field keeps its default
        """
        # WHEN
        built = self._build(_settings(assistant_retrieval_k=4))

        # THEN
        assert built.retriever_kwargs["config"] == RetrievalConfig(k=4)

    def test_the_store_is_opened_on_the_configured_database_and_collection(self):
        """
        GIVEN settings naming a vector database and a collection
        WHEN the retriever is built
        THEN the engine is made from that URL, capped at 30 seconds a statement, and the
             store opened on that collection with the embeddings client
        """
        # GIVEN
        settings = _settings(assistant_collection="some_collection")

        # WHEN
        built = self._build(settings)

        # THEN
        built.make_engine.assert_called_once_with(
            settings.assistant_vector_db_url, statement_timeout_ms=30000
        )
        built.open_store.assert_called_once_with(
            built.make_engine.return_value,
            "some_collection",
            built.make_embeddings.return_value,
        )
        assert built.retriever_kwargs["store"] is built.open_store.return_value

    def test_no_reranker_is_built_while_the_config_leaves_it_off(self):
        """
        GIVEN the default config, whose reranking is off
        WHEN the retriever is built
        THEN it is given no reranker
        """
        # WHEN
        built = self._build(_settings())

        # THEN
        assert built.retriever_kwargs["reranker"] is None

    def test_a_reranker_is_built_when_the_config_turns_it_on(self):
        """
        GIVEN a retrieval config with reranking on
        WHEN the retriever is built
        THEN it is given a reranker for the configured rerank server
        """
        # GIVEN
        settings = _settings()
        config = RetrievalConfig(k=3, rerank=True)
        with (
            patch.object(deps, "get_settings", return_value=settings),
            patch.object(deps, "RetrievalConfig", return_value=config),
            patch.object(deps, "get_query_model", return_value=MagicMock()),
            patch.object(deps, "make_engine"),
            patch.object(deps, "open_store"),
            patch.object(deps, "make_embeddings"),
            patch.object(deps, "DocsRetriever") as retriever_cls,
            patch.object(deps, "LlamaServerReranker") as reranker_cls,
        ):
            # WHEN
            deps.get_docs_retriever()

        # THEN
        reranker_cls.assert_called_once_with(
            settings.assistant_rerank_base_url,
            settings.assistant_rerank_model,
            settings.assistant_llm_timeout_seconds,
        )
        assert retriever_cls.call_args.kwargs["reranker"] is reranker_cls.return_value

    def test_no_query_model_is_asked_for_when_the_config_never_transforms_queries(self):
        """
        GIVEN a retrieval config that leaves the query alone
        WHEN the retriever is built
        THEN it is given no model
        """
        # GIVEN
        settings = _settings()
        config = RetrievalConfig(k=3, query_transform="none")
        with (
            patch.object(deps, "get_settings", return_value=settings),
            patch.object(deps, "RetrievalConfig", return_value=config),
            patch.object(deps, "get_query_model") as get_query_model,
            patch.object(deps, "make_engine"),
            patch.object(deps, "open_store"),
            patch.object(deps, "make_embeddings"),
            patch.object(deps, "DocsRetriever") as retriever_cls,
        ):
            # WHEN
            deps.get_docs_retriever()

        # THEN
        get_query_model.assert_not_called()
        assert retriever_cls.call_args.kwargs["llm"] is None

    def test_the_retriever_is_built_once_per_process(self):
        """
        GIVEN a retriever built through the factory
        WHEN the factory is called again
        THEN the same retriever comes back and the store is not opened again
        """
        # GIVEN
        settings = _settings()
        with (
            patch.object(deps, "get_settings", return_value=settings),
            patch.object(deps, "get_query_model", return_value=MagicMock()),
            patch.object(deps, "make_engine"),
            patch.object(deps, "open_store") as open_store,
            patch.object(deps, "make_embeddings"),
            patch.object(deps, "DocsRetriever", side_effect=lambda **_: MagicMock()),
        ):
            # WHEN
            first = deps.get_docs_retriever()
            second = deps.get_docs_retriever()

        # THEN
        assert first is second
        open_store.assert_called_once()


class TestClearCaches:
    """One helper drops every process-wide object the factories keep."""

    def test_every_cached_factory_builds_again_after_it(self):
        """
        GIVEN the two models and the retriever all built once
        WHEN the caches are cleared and the factories called again
        THEN each of them builds a new object
        """
        # GIVEN
        settings = _settings()
        with (
            patch.object(deps, "get_settings", return_value=settings),
            patch.object(deps, "make_answer_model", side_effect=lambda _: MagicMock()),
            patch.object(deps, "make_chat_model", side_effect=lambda _: MagicMock()),
            patch.object(deps, "make_engine"),
            patch.object(deps, "open_store"),
            patch.object(deps, "make_embeddings"),
            patch.object(deps, "DocsRetriever", side_effect=lambda **_: MagicMock()),
        ):
            before = (deps.get_answer_model(), deps.get_query_model(), deps.get_docs_retriever())

            # WHEN
            deps.clear_caches()
            after = (deps.get_answer_model(), deps.get_query_model(), deps.get_docs_retriever())

        # THEN
        assert all(new is not old for new, old in zip(after, before, strict=True))


def _chat_model() -> MagicMock:
    """Stand in for a ChatOpenAI whose two root clients close."""
    return MagicMock(name="chat_model", root_async_client=AsyncMock(), root_client=MagicMock())


class TestCloseAssistantResources:
    """Shutdown closes what was built, builds nothing, and one failure stops nobody."""

    @staticmethod
    def _build_everything(
        engine: MagicMock, answer: MagicMock, query: MagicMock
    ) -> tuple[MagicMock, MagicMock, MagicMock]:
        """Build the models, the retriever and the three Redis-backed throttles.

        :return: The Redis clients of the per-user, the global and the per-address throttle.
        """
        user_client = MagicMock(name="user_redis_client")
        global_client = MagicMock(name="global_redis_client")
        address_client = MagicMock(name="address_redis_client")
        settings = _settings(redis_url="redis://cache:6379/0")
        with (
            patch.object(deps, "get_settings", return_value=settings),
            patch.object(deps, "make_answer_model", return_value=answer),
            patch.object(deps, "make_chat_model", return_value=query),
            patch.object(deps, "make_engine", return_value=engine),
            patch.object(deps, "open_store"),
            patch.object(deps, "make_embeddings"),
            patch.object(deps, "DocsRetriever", side_effect=lambda **_: MagicMock()),
            patch.object(rate_limit, "get_settings", return_value=settings),
            patch.object(
                rate_limit.redis,
                "from_url",
                side_effect=[user_client, global_client, address_client],
            ),
        ):
            deps.get_answer_model()
            deps.get_query_model()
            deps.get_docs_retriever()
            get_assistant_throttle()
            get_assistant_global_throttle()
            get_assistant_address_throttle()
        return user_client, global_client, address_client

    @pytest.fixture(autouse=True)
    def _fresh_throttles(self):
        get_assistant_throttle.cache_clear()
        get_assistant_global_throttle.cache_clear()
        get_assistant_address_throttle.cache_clear()
        yield
        get_assistant_throttle.cache_clear()
        get_assistant_global_throttle.cache_clear()
        get_assistant_address_throttle.cache_clear()

    @pytest.mark.asyncio
    async def test_it_closes_every_resource_that_was_built(self):
        """
        GIVEN both models, the retriever and all three throttles built
        WHEN the resources are closed
        THEN the engine, each model's two clients and each throttle's Redis client are closed,
             and the caches are empty afterwards
        """
        # GIVEN
        engine, answer, query = _engine(), _chat_model(), _chat_model()
        user_client, global_client, address_client = self._build_everything(engine, answer, query)

        # WHEN
        await deps.close_assistant_resources()

        # THEN
        engine.close.assert_awaited_once()
        for model in (answer, query):
            model.root_async_client.close.assert_awaited_once()
            model.root_client.close.assert_called_once_with()
        user_client.close.assert_called_once_with()
        global_client.close.assert_called_once_with()
        address_client.close.assert_called_once_with()
        assert deps.get_answer_model.cache_info().currsize == 0
        assert get_assistant_throttle.cache_info().currsize == 0
        assert get_assistant_global_throttle.cache_info().currsize == 0
        assert get_assistant_address_throttle.cache_info().currsize == 0
        assert deps._docs_resources is None

    @pytest.mark.parametrize("factory", [make_chat_model, make_answer_model])
    def test_the_real_chat_models_expose_the_clients_that_shutdown_closes(self, factory):
        """
        GIVEN a chat model built by the real factory, which makes no network call
        WHEN its two root clients are looked up by the names shutdown uses
        THEN both exist and can be closed, so a renamed attribute in a later langchain-openai
             fails here and does not leak silently
        """
        # WHEN
        model = factory(_settings())

        # THEN
        for attribute in ("root_async_client", "root_client"):
            assert callable(getattr(getattr(model, attribute, None), "close", None)), attribute

    @pytest.mark.asyncio
    async def test_it_builds_nothing_that_was_never_built(self):
        """
        GIVEN a process that built none of the resources
        WHEN the resources are closed
        THEN no model, engine or Redis client is made
        """
        # WHEN
        with (
            patch.object(deps, "make_answer_model") as make_answer,
            patch.object(deps, "make_chat_model") as make_chat,
            patch.object(deps, "make_engine") as make_engine,
            patch.object(rate_limit.redis, "from_url") as from_url,
        ):
            await deps.close_assistant_resources()

        # THEN
        for factory in (make_answer, make_chat, make_engine, from_url):
            factory.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_failing_close_is_logged_and_the_rest_still_close(self):
        """
        GIVEN resources built, an engine whose close fails and an answer model whose async
            client fails
        WHEN the resources are closed
        THEN every other resource is still closed, and each failure leaves one warning with the
             resource and the error class only, never the error's text
        """
        # GIVEN
        engine, answer, query = _engine(), _chat_model(), _chat_model()
        engine.close.side_effect = ConnectionError("down at secret-host")
        answer.root_async_client.close.side_effect = RuntimeError("secret-host")
        user_client, global_client, address_client = self._build_everything(engine, answer, query)

        # WHEN
        with captured_log_records("api.assistant.deps") as records:
            await deps.close_assistant_resources()

        # THEN
        assert [(r.event, r.resource, r.reason) for r in records] == [
            ("assistant_shutdown_close_failed", "docs_engine", "ConnectionError"),
            ("assistant_shutdown_close_failed", "answer_model_async_client", "RuntimeError"),
        ]
        assert not any(
            "secret-host" in str(value) for record in records for value in vars(record).values()
        )
        answer.root_client.close.assert_called_once_with()
        query.root_async_client.close.assert_awaited_once()
        query.root_client.close.assert_called_once_with()
        user_client.close.assert_called_once_with()
        global_client.close.assert_called_once_with()
        address_client.close.assert_called_once_with()


class TestGetAssistantService:
    """The service is built per request from the settings and the answer model."""

    def test_wires_the_settings_and_the_answer_model(self):
        """
        GIVEN settings and an answer model
        WHEN the service dependency is called
        THEN AssistantService is built from exactly those two
        """
        # GIVEN
        settings = _settings()
        answer_model = MagicMock()

        # WHEN
        with patch.object(deps, "AssistantService") as service_cls:
            service = deps.get_assistant_service(settings, answer_model)

        # THEN
        service_cls.assert_called_once_with(settings, answer_model)
        assert service is service_cls.return_value


class TestGetAssistantUser:
    """The caller lookup gives its database connection back as soon as the user is loaded."""

    def test_the_session_is_closed_once_after_the_user_is_loaded(self):
        """
        GIVEN a caller lookup that returns a user and a session that records its calls
        WHEN the dependency resolves the caller
        THEN the lookup is awaited with the token, session, store and cache, the session is
            closed exactly once and only after it, and the loaded user is returned
        """
        # GIVEN
        sentinel_user = object()
        session, store, cache = MagicMock(), MagicMock(), MagicMock()
        order = MagicMock()
        lookup = AsyncMock(return_value=sentinel_user)
        order.attach_mock(lookup, "get_current_user")
        order.attach_mock(session.close, "close")

        # WHEN
        with patch("api.assistant.deps.get_current_user", lookup):
            user = asyncio.run(deps.get_assistant_user("token", session, store, cache))

        # THEN
        lookup.assert_awaited_once_with("token", session, store, cache)
        session.close.assert_called_once_with()
        assert order.mock_calls == [
            call.get_current_user("token", session, store, cache),
            call.close(),
        ]
        assert user is sentinel_user


def _open_ceiling() -> MagicMock:
    """Return a global throttle that allows every message."""
    ceiling = MagicMock()
    ceiling.charge_key.return_value = Charge(GLOBAL_KEY, allowed=True)
    return ceiling


class TestEnforceMessageLimit:
    """The hourly caps are spent through the throttles, off the event loop."""

    @pytest.mark.asyncio
    async def test_a_message_within_budget_passes(self):
        """
        GIVEN a throttle that allows the message
        WHEN the limit dependency runs
        THEN it returns the checked request it was given with the two charges that paid
             for it, and the throttle was asked about that user
        """
        # GIVEN
        throttle = MagicMock()
        throttle.charge.return_value = Charge("user", allowed=True)
        ceiling = _open_ceiling()
        user = MagicMock(id=uuid4())
        data = MagicMock()

        # WHEN
        returned = await deps.enforce_message_limit(
            user, throttle, ceiling, data=data, retriever=MagicMock()
        )

        # THEN
        assert returned.request is data
        assert returned.user_charge is throttle.charge.return_value
        assert returned.ceiling_charge is ceiling.charge_key.return_value
        throttle.charge.assert_called_once_with(user.id)

    @pytest.mark.asyncio
    async def test_a_spent_budget_raises_the_rate_limited_error(self):
        """
        GIVEN a throttle that refuses the message
        WHEN the limit dependency runs
        THEN AssistantRateLimitedError is raised carrying the seconds the throttle reports
        """
        # GIVEN
        throttle = MagicMock()
        throttle.charge.return_value = Charge("user", allowed=False)
        throttle.retry_after.return_value = 1234
        user = MagicMock(id=uuid4())

        # WHEN/THEN
        with pytest.raises(AssistantRateLimitedError) as caught:
            await deps.enforce_message_limit(
                user, throttle, _open_ceiling(), data=MagicMock(), retriever=MagicMock()
            )
        assert caught.value.retry_after == 1234
        throttle.retry_after.assert_called_once_with(user.id)

    @pytest.mark.asyncio
    async def test_the_throttle_runs_in_a_worker_thread(self):
        """
        GIVEN a throttle that records the thread it is called on
        WHEN the limit dependency runs on the event loop
        THEN the throttle was called on another thread, so a Redis round trip cannot
             stall every other request
        """
        # GIVEN
        threads: list[int] = []

        class _Throttle:
            def charge(self, user_id: UUID) -> Charge:
                threads.append(threading.get_ident())
                return Charge("user", allowed=True)

        # WHEN
        await deps.enforce_message_limit(
            MagicMock(id=uuid4()),
            _Throttle(),
            _open_ceiling(),
            data=MagicMock(),
            retriever=MagicMock(),
        )

        # THEN
        assert threads
        assert threads[0] != threading.get_ident()

    @pytest.mark.asyncio
    async def test_retry_after_runs_in_a_worker_thread(self):
        """
        GIVEN a refusing throttle that records the thread retry_after is called on
        WHEN the limit dependency runs on the event loop
        THEN retry_after ran on another thread, so a Redis round trip cannot stall the loop
        """
        # GIVEN
        threads: list[int] = []

        class _Throttle:
            def charge(self, user_id: UUID) -> Charge:
                return Charge("user", allowed=False)

            def retry_after(self, user_id: UUID) -> int:
                threads.append(threading.get_ident())
                return 5

        # WHEN
        with pytest.raises(AssistantRateLimitedError):
            await deps.enforce_message_limit(
                MagicMock(id=uuid4()),
                _Throttle(),
                _open_ceiling(),
                data=MagicMock(),
                retriever=MagicMock(),
            )

        # THEN
        assert threads
        assert threads[0] != threading.get_ident()

    @pytest.mark.asyncio
    async def test_the_global_ceiling_is_spent_under_its_own_key_after_the_users_budget(self):
        """
        GIVEN a user within budget and a global throttle that allows the message
        WHEN the limit dependency runs
        THEN the user's budget was hit once and the ceiling once, under the global key
        """
        # GIVEN
        throttle = MagicMock()
        throttle.charge.return_value = Charge("user", allowed=True)
        ceiling = _open_ceiling()
        user = MagicMock(id=uuid4())

        # WHEN
        await deps.enforce_message_limit(
            user, throttle, ceiling, data=MagicMock(), retriever=MagicMock()
        )

        # THEN
        throttle.charge.assert_called_once_with(user.id)
        ceiling.charge_key.assert_called_once_with(GLOBAL_KEY)

    @pytest.mark.asyncio
    async def test_a_spent_user_budget_leaves_the_global_ceiling_untouched(self):
        """
        GIVEN a user whose own budget is spent
        WHEN the limit dependency runs
        THEN the 429 is raised and the global ceiling was never hit, so an account with a
             spent budget cannot drain the shared one
        """
        # GIVEN
        throttle = MagicMock()
        throttle.charge.return_value = Charge("user", allowed=False)
        throttle.retry_after.return_value = 60
        ceiling = _open_ceiling()

        # WHEN/THEN
        with pytest.raises(AssistantRateLimitedError):
            await deps.enforce_message_limit(
                MagicMock(id=uuid4()), throttle, ceiling, data=MagicMock(), retriever=MagicMock()
            )
        assert ceiling.mock_calls == []

    @pytest.mark.asyncio
    async def test_a_reached_ceiling_raises_busy_with_the_seconds_until_its_window_closes(self):
        """
        GIVEN a user within budget and a global ceiling that is reached
        WHEN the limit dependency runs
        THEN AssistantBusyError is raised for the global reason, carrying the seconds the
             ceiling reports under the global key
        """
        # GIVEN
        throttle = MagicMock()
        throttle.charge.return_value = Charge("user", allowed=True)
        ceiling = MagicMock()
        ceiling.charge_key.return_value = Charge(GLOBAL_KEY, allowed=False)
        ceiling.retry_after_key.return_value = 1800

        # WHEN/THEN
        with pytest.raises(AssistantBusyError) as caught:
            await deps.enforce_message_limit(
                MagicMock(id=uuid4()), throttle, ceiling, data=MagicMock(), retriever=MagicMock()
            )
        assert caught.value.reason == "global"
        assert caught.value.retry_after == 1800
        ceiling.retry_after_key.assert_called_once_with(GLOBAL_KEY)

    @pytest.mark.asyncio
    async def test_a_reached_ceiling_gives_the_users_message_back_before_it_refuses(self):
        """
        GIVEN a user with a budget of three and one message already spent, and a global
              ceiling of one that is already spent
        WHEN the limit dependency runs
        THEN AssistantBusyError is raised and the user's count is what it was before the call
        """
        # GIVEN
        throttle = InMemoryAssistantThrottle(max_per_hour=3)
        ceiling = InMemoryAssistantThrottle(max_per_hour=1)
        user = MagicMock(id=uuid4())
        assert throttle.hit(user.id) is True
        assert ceiling.hit_key(GLOBAL_KEY) is True
        key = rate_limit._digest(user.id)
        before = throttle._counts[key][0]

        # WHEN
        with pytest.raises(AssistantBusyError):
            await deps.enforce_message_limit(
                user, throttle, ceiling, data=MagicMock(), retriever=MagicMock()
            )

        # THEN
        assert before == 1
        assert throttle._counts[key][0] == before

    @pytest.mark.asyncio
    async def test_a_second_turn_refused_during_a_refused_ceiling_does_not_block_the_user(self):
        """
        GIVEN a user with a budget of one and a global ceiling that refuses the first turn after
              that turn spent the user's message, while a second turn of the same user arrives
        WHEN the second turn is refused for the budget and the first turn's message is given back
        THEN the user's count is zero and the next message is allowed
        """
        # GIVEN
        throttle = InMemoryAssistantThrottle(max_per_hour=1)
        user = MagicMock(id=uuid4())
        second_outcome: list[BaseException] = []

        class _Ceiling(InMemoryAssistantThrottle):
            def charge_key(self, key: str) -> Charge:
                # The second turn runs here, after the first turn's user charge and before
                # the first turn's refund.
                try:
                    asyncio.run(
                        deps.enforce_message_limit(
                            user, throttle, _open_ceiling(), data=MagicMock(), retriever=MagicMock()
                        )
                    )
                except AssistantRateLimitedError as exc:
                    second_outcome.append(exc)
                return Charge(key, allowed=False)

        ceiling = _Ceiling(max_per_hour=1)

        # WHEN
        with pytest.raises(AssistantBusyError):
            await deps.enforce_message_limit(
                user, throttle, ceiling, data=MagicMock(), retriever=MagicMock()
            )

        # THEN
        assert len(second_outcome) == 1
        assert throttle._counts[rate_limit._digest(user.id)][0] == 0
        assert throttle.hit(user.id) is True

    @pytest.mark.asyncio
    async def test_a_refund_follows_the_refused_ceiling_and_runs_in_a_worker_thread(self):
        """
        GIVEN a user within budget and a global ceiling that is reached, with a user throttle
              that records the thread its refund is called on
        WHEN the limit dependency runs on the event loop
        THEN the refund got the user's own charge, on another thread
        """
        # GIVEN
        refunds: list[tuple[Charge, int]] = []
        charge = Charge("user", allowed=True)

        class _Throttle:
            def charge(self, user_id: UUID) -> Charge:
                return charge

            def refund(self, spent: Charge) -> None:
                refunds.append((spent, threading.get_ident()))

        ceiling = MagicMock()
        ceiling.charge_key.return_value = Charge(GLOBAL_KEY, allowed=False)
        ceiling.retry_after_key.return_value = 5

        # WHEN
        with pytest.raises(AssistantBusyError):
            await deps.enforce_message_limit(
                MagicMock(id=uuid4()),
                _Throttle(),
                ceiling,
                data=MagicMock(),
                retriever=MagicMock(),
            )

        # THEN
        assert len(refunds) == 1
        assert refunds[0][0] is charge
        assert refunds[0][1] != threading.get_ident()

    @pytest.mark.asyncio
    async def test_a_spent_user_budget_gives_nothing_back(self):
        """
        GIVEN a user whose own budget is spent
        WHEN the limit dependency runs
        THEN the 429 is raised and no refund is made
        """
        # GIVEN
        throttle = MagicMock()
        throttle.charge.return_value = Charge("user", allowed=False)
        throttle.retry_after.return_value = 60

        # WHEN/THEN
        with pytest.raises(AssistantRateLimitedError):
            await deps.enforce_message_limit(
                MagicMock(id=uuid4()),
                throttle,
                _open_ceiling(),
                data=MagicMock(),
                retriever=MagicMock(),
            )
        throttle.refund.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_message_that_passes_both_budgets_stays_spent(self):
        """
        GIVEN a user within budget and an open global ceiling
        WHEN the limit dependency runs
        THEN nothing is refunded
        """
        # GIVEN
        throttle = MagicMock()
        throttle.charge.return_value = Charge("user", allowed=True)

        # WHEN
        await deps.enforce_message_limit(
            MagicMock(id=uuid4()),
            throttle,
            _open_ceiling(),
            data=MagicMock(),
            retriever=MagicMock(),
        )

        # THEN
        throttle.refund.assert_not_called()

    @pytest.mark.asyncio
    async def test_the_ceiling_runs_in_a_worker_thread(self):
        """
        GIVEN a refusing global throttle that records the threads it is called on
        WHEN the limit dependency runs on the event loop
        THEN charge_key and retry_after_key both ran on another thread
        """
        # GIVEN
        threads: list[int] = []

        class _Ceiling:
            def charge_key(self, key: str) -> Charge:
                threads.append(threading.get_ident())
                return Charge(key, allowed=False)

            def retry_after_key(self, key: str) -> int:
                threads.append(threading.get_ident())
                return 5

        # WHEN
        with pytest.raises(AssistantBusyError):
            await deps.enforce_message_limit(
                MagicMock(id=uuid4()),
                MagicMock(charge=MagicMock(return_value=Charge("user", allowed=True))),
                _Ceiling(),
                data=MagicMock(),
                retriever=MagicMock(),
            )

        # THEN
        assert len(threads) == 2
        assert threading.get_ident() not in threads

    @pytest.mark.asyncio
    async def test_an_unreachable_user_store_raises_unavailable_and_spends_nothing(self):
        """
        GIVEN a user throttle whose store cannot be reached
        WHEN the limit dependency runs
        THEN AssistantUnavailableError is raised, the ceiling is never charged and no retry
             time is asked, since the refusal is not a spent budget
        """
        # GIVEN
        throttle = MagicMock()
        throttle.charge.side_effect = AssistantUnavailableError("store down")
        ceiling = _open_ceiling()

        # WHEN
        with pytest.raises(AssistantUnavailableError):
            await deps.enforce_message_limit(
                MagicMock(id=uuid4()), throttle, ceiling, data=MagicMock(), retriever=MagicMock()
            )

        # THEN
        ceiling.charge_key.assert_not_called()
        throttle.retry_after.assert_not_called()

    @pytest.mark.asyncio
    async def test_an_unreachable_ceiling_store_gives_the_users_message_back_and_raises(self):
        """
        GIVEN a user with a budget of three and one message already spent, and a global
              throttle whose store cannot be reached
        WHEN the limit dependency runs
        THEN AssistantUnavailableError is raised and the user's count is what it was before
        """
        # GIVEN
        throttle = InMemoryAssistantThrottle(max_per_hour=3)
        ceiling = MagicMock()
        ceiling.charge_key.side_effect = AssistantUnavailableError("store down")
        user = MagicMock(id=uuid4())
        assert throttle.hit(user.id) is True
        key = rate_limit._digest(user.id)

        # WHEN
        with pytest.raises(AssistantUnavailableError):
            await deps.enforce_message_limit(
                user, throttle, ceiling, data=MagicMock(), retriever=MagicMock()
            )

        # THEN
        assert throttle._counts[key][0] == 1
        ceiling.retry_after_key.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_failing_give_back_does_not_replace_the_unavailable_error(self):
        """
        GIVEN an unreachable global throttle and a user throttle whose refund raises
        WHEN the limit dependency runs
        THEN AssistantUnavailableError still propagates and the failure is logged
        """
        # GIVEN
        throttle = MagicMock()
        throttle.charge.return_value = Charge("user", allowed=True)
        throttle.refund.side_effect = RuntimeError("refund broke")
        ceiling = MagicMock()
        ceiling.charge_key.side_effect = AssistantUnavailableError("store down")

        # WHEN
        with (
            captured_log_records("api.security") as records,
            pytest.raises(AssistantUnavailableError, match="store down"),
        ):
            await deps.enforce_message_limit(
                MagicMock(id=uuid4()),
                throttle,
                ceiling,
                data=MagicMock(),
                retriever=MagicMock(),
            )

        # THEN
        assert [r.event for r in records if hasattr(r, "event")] == ["assistant_refund_failed"]


class TestTurnSlots:
    """The slot table counts turns in the process and per user, and never waits."""

    def test_turns_within_both_caps_are_admitted(self):
        """
        GIVEN a table of three slots with two allowed per user
        WHEN two users take a slot each
        THEN both are admitted
        """
        # GIVEN
        slots = deps.TurnSlots(max_total=3, max_per_user=2)

        # WHEN/THEN
        assert slots.acquire(uuid4()) is None
        assert slots.acquire(uuid4()) is None

    def test_a_full_process_refuses_whoever_asks(self):
        """
        GIVEN a table of two slots, both taken by different users
        WHEN a third user asks
        THEN the refusal names the process cap
        """
        # GIVEN
        slots = deps.TurnSlots(max_total=2, max_per_user=2)
        slots.acquire(uuid4())
        slots.acquire(uuid4())

        # WHEN/THEN
        assert slots.acquire(uuid4()) == "process"

    def test_one_user_cannot_hold_more_than_their_share_while_others_get_in(self):
        """
        GIVEN a table of four slots with two allowed per user, and one user holding two
        WHEN that user asks again, then another user asks
        THEN the first is refused with the user cap and the second is admitted
        """
        # GIVEN
        slots = deps.TurnSlots(max_total=4, max_per_user=2)
        greedy = uuid4()
        slots.acquire(greedy)
        slots.acquire(greedy)

        # WHEN/THEN
        assert slots.acquire(greedy) == "user"
        assert slots.acquire(uuid4()) is None

    def test_a_refusal_takes_nothing(self):
        """
        GIVEN a table of one slot that is taken
        WHEN a refused turn asks and the holder then releases
        THEN the slot is free again, so the refusal had not counted
        """
        # GIVEN
        slots = deps.TurnSlots(max_total=1, max_per_user=1)
        holder = uuid4()
        slots.acquire(holder)
        assert slots.acquire(uuid4()) == "process"

        # WHEN
        slots.release(holder)

        # THEN
        assert slots.acquire(uuid4()) is None

    def test_release_frees_the_process_slot_and_the_users_share(self):
        """
        GIVEN a user who reached their cap of one
        WHEN they release and ask again
        THEN they are admitted
        """
        # GIVEN
        slots = deps.TurnSlots(max_total=5, max_per_user=1)
        user = uuid4()
        slots.acquire(user)
        assert slots.acquire(user) == "user"

        # WHEN
        slots.release(user)

        # THEN
        assert slots.acquire(user) is None

    def test_a_users_entry_is_dropped_when_it_reaches_zero(self):
        """
        GIVEN two users holding one slot each
        WHEN both release
        THEN the table keeps no entry for either, so it does not grow with the users it has seen
        """
        # GIVEN
        slots = deps.TurnSlots(max_total=5, max_per_user=2)
        first, second = uuid4(), uuid4()
        slots.acquire(first)
        slots.acquire(second)

        # WHEN
        slots.release(first)
        slots.release(second)

        # THEN
        assert slots.holders == {}

    def test_releasing_a_slot_never_taken_changes_nothing(self):
        """
        GIVEN a table of two slots with one held by another user
        WHEN a user who holds none releases
        THEN nothing is raised, no entry appears, and the process still has exactly one slot
             free, so the total was not corrupted
        """
        # GIVEN
        slots = deps.TurnSlots(max_total=2, max_per_user=2)
        holder = uuid4()
        slots.acquire(holder)

        # WHEN
        slots.release(uuid4())

        # THEN
        assert slots.holders == {holder: 1}
        assert slots.acquire(uuid4()) is None
        assert slots.acquire(uuid4()) == "process"

    def test_it_is_sized_from_settings_and_rebuilt_after_clear_caches(self):
        """
        GIVEN a cap of three turns in the settings
        WHEN the cached table is asked for twice, and again after clear_caches
        THEN the first two are the same object sized from the settings, and the third is new
        """
        # GIVEN
        settings = _settings(assistant_max_concurrent_turns=3)
        with patch.object(deps, "get_settings", return_value=settings):
            # WHEN
            first = deps.get_turn_slots()
            second = deps.get_turn_slots()
            deps.clear_caches()
            third = deps.get_turn_slots()

        # THEN
        assert first is second
        assert first.max_total == 3
        assert first.max_per_user == deps.MAX_TURNS_PER_USER
        assert third is not first


class TestHoldTurnSlot:
    """The dependency holds a slot for the turn and refuses at once when none is free."""

    @pytest.fixture
    def records(self):
        with captured_log_records("api.assistant.deps") as captured:
            yield captured

    @pytest.mark.asyncio
    async def test_the_slot_is_held_inside_and_released_after_a_normal_exit(self):
        """
        GIVEN a table of one slot
        WHEN the dependency runs and the response completes
        THEN the slot was taken while it ran, and is free after
        """
        # GIVEN
        slots = deps.TurnSlots(max_total=1, max_per_user=1)
        user = MagicMock(id=uuid4())

        # WHEN
        async with asynccontextmanager(deps.hold_turn_slot)(user, slots):
            held = slots.acquire(uuid4())

        # THEN
        assert held == "process"
        assert slots.acquire(uuid4()) is None

    @pytest.mark.asyncio
    async def test_the_slot_is_released_when_the_turn_raises(self):
        """
        GIVEN a table of one slot
        WHEN the turn raises inside the dependency
        THEN the error goes on and the slot is free again
        """
        # GIVEN
        slots = deps.TurnSlots(max_total=1, max_per_user=1)
        user = MagicMock(id=uuid4())

        # WHEN
        with pytest.raises(RuntimeError, match="turn failed"):
            async with asynccontextmanager(deps.hold_turn_slot)(user, slots):
                raise RuntimeError("turn failed")

        # THEN
        assert slots.holders == {}
        assert slots.acquire(uuid4()) is None

    @pytest.mark.asyncio
    async def test_a_full_process_is_refused_with_the_wait_and_the_reason_and_no_record(
        self, records
    ):
        """
        GIVEN a table of one slot that another user holds
        WHEN the dependency runs
        THEN AssistantBusyError carries the retry wait and the process reason, the holder's slot
             is untouched, and the dependency writes no record: the handler writes the one
        """
        # GIVEN
        slots = deps.TurnSlots(max_total=1, max_per_user=1)
        holder = uuid4()
        slots.acquire(holder)
        user = MagicMock(id=uuid4())

        # WHEN
        with pytest.raises(AssistantBusyError) as caught:
            async with asynccontextmanager(deps.hold_turn_slot)(user, slots):
                pytest.fail("a refused turn must not run")

        # THEN
        assert caught.value.retry_after == deps.TURN_SLOT_RETRY_SECONDS == 5
        assert caught.value.reason == "process"
        assert slots.holders == {holder: 1}
        assert records == []

    @pytest.mark.asyncio
    async def test_a_user_at_their_share_is_refused_while_the_process_has_room(self):
        """
        GIVEN a table of ten slots and a user already holding their two
        WHEN the dependency runs for that user, and then for another
        THEN the first is refused with the user reason, and the second runs
        """
        # GIVEN
        slots = deps.TurnSlots(max_total=10, max_per_user=2)
        greedy = MagicMock(id=uuid4())
        slots.acquire(greedy.id)
        slots.acquire(greedy.id)

        # WHEN/THEN
        with pytest.raises(AssistantBusyError) as caught:
            async with asynccontextmanager(deps.hold_turn_slot)(greedy, slots):
                pytest.fail("a refused turn must not run")
        async with asynccontextmanager(deps.hold_turn_slot)(MagicMock(id=uuid4()), slots):
            pass
        assert caught.value.reason == "user"


class _FakeClient:
    """Stands in for UserApiClient: records how it was built and whether it was closed."""

    instances: ClassVar[list["_FakeClient"]] = []

    def __init__(self, app: Any, access_token: str, client_ip: str) -> None:
        self.app = app
        self.access_token = access_token
        self.client_ip = client_ip
        self.closed = 0
        _FakeClient.instances.append(self)

    async def aclose(self) -> None:
        self.closed += 1


@pytest.fixture
def fake_client():
    """Replace UserApiClient in the deps module with a recording fake."""
    _FakeClient.instances = []
    with patch.object(deps, "UserApiClient", _FakeClient):
        yield _FakeClient


class TestChargeAddressTurn:
    """The address cap takes one message per request and gives it back unless the turn owns it."""

    @staticmethod
    def _charge(throttle: Any, request: Request | None = None):
        return asynccontextmanager(deps.charge_address_turn)(request or _request(), throttle)

    @staticmethod
    def _key(client_host: str = "203.0.113.5") -> str:
        return rate_limit.address_key(client_host)

    @pytest.mark.asyncio
    async def test_it_charges_the_address_key_once_and_keeps_the_charge_on_a_normal_exit(self):
        """
        GIVEN a cap of two messages per address
        WHEN the dependency runs and the response completes, twice from one address
        THEN each run charged the keyed address, nothing was given back, and a third is refused
        """
        # GIVEN
        throttle = InMemoryAssistantThrottle(max_per_hour=2)

        # WHEN
        for _ in range(2):
            async with self._charge(throttle) as held:
                # THEN
                assert held.charge.key == self._key()
                assert held.charge.allowed is True
                assert held.throttle is throttle
                assert held.taken_over is False
        with pytest.raises(AssistantRateLimitedError):
            async with self._charge(throttle):
                pass

    @pytest.mark.asyncio
    async def test_a_spent_cap_refuses_with_the_address_reason_and_a_retry_time(self):
        """
        GIVEN a cap of one message, spent by this address
        WHEN the address asks again
        THEN the error carries the reason address and the seconds until the window closes, the
            body never runs, and another address is still let through
        """
        # GIVEN
        throttle = InMemoryAssistantThrottle(max_per_hour=1)
        async with self._charge(throttle):
            pass
        ran: list[str] = []

        # WHEN
        with pytest.raises(AssistantRateLimitedError) as caught:
            async with self._charge(throttle):
                ran.append("body")

        # THEN
        assert ran == []
        assert caught.value.reason == "address"
        assert 1 <= caught.value.retry_after <= rate_limit.WINDOW_SECONDS
        async with self._charge(throttle, _request("198.51.100.9")):
            pass

    @pytest.mark.asyncio
    async def test_an_error_thrown_in_before_the_turn_took_over_gives_the_charge_back(self):
        """
        GIVEN a cap of one message and a request that fails after the cap took its charge, as a
            full turn slot or a spent user budget would
        WHEN the error is thrown into the dependency
        THEN it propagates and the charge was given back, so the same address is let through
        """
        # GIVEN
        throttle = InMemoryAssistantThrottle(max_per_hour=1)

        # WHEN
        with pytest.raises(RuntimeError, match="boom"):
            async with self._charge(throttle):
                raise RuntimeError("boom")

        # THEN
        async with self._charge(throttle):
            pass

    @pytest.mark.asyncio
    async def test_an_error_after_the_turn_took_over_leaves_the_refund_to_the_turn(self):
        """
        GIVEN a cap of one message and a turn that took over the charge
        WHEN an error is thrown into the dependency
        THEN it propagates and the dependency gave nothing back, so the turn's own refund is the
            only one
        """
        # GIVEN
        throttle = MagicMock()
        throttle.charge_key.return_value = ADDRESS_CHARGE

        # WHEN
        with pytest.raises(RuntimeError, match="boom"):
            async with self._charge(throttle) as held:
                held.taken_over = True
                raise RuntimeError("boom")

        # THEN
        throttle.refund.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_cancellation_keeps_the_charge(self):
        """
        GIVEN a charged request that is cancelled before the turn took over
        WHEN the cancellation is thrown into the dependency
        THEN nothing is given back, as for the user's and the ceiling's charges
        """
        # GIVEN
        throttle = MagicMock()
        throttle.charge_key.return_value = ADDRESS_CHARGE

        # WHEN
        with pytest.raises(asyncio.CancelledError):
            async with self._charge(throttle):
                raise asyncio.CancelledError

        # THEN
        throttle.refund.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_failing_refund_is_logged_and_does_not_replace_the_error(self):
        """
        GIVEN a request that fails after the cap took its charge, and a throttle whose refund
            raises
        WHEN the error is thrown into the dependency
        THEN the original error propagates and the failed refund is logged as an event without
            the key or the address
        """
        # GIVEN
        throttle = MagicMock()
        throttle.charge_key.return_value = ADDRESS_CHARGE
        throttle.refund.side_effect = ConnectionError("store down")

        # WHEN
        with (
            captured_log_records("api.security") as records,
            pytest.raises(RuntimeError, match="boom"),
        ):
            async with self._charge(throttle):
                raise RuntimeError("boom")

        # THEN
        (record,) = [r for r in records if getattr(r, "event", None) == "assistant_refund_failed"]
        assert record.levelno == logging.WARNING
        assert "203.0.113.5" not in record.getMessage()
        assert ADDRESS_CHARGE.key not in record.getMessage()
        assert not any(ADDRESS_CHARGE.key in str(value) for value in vars(record).values())

    @pytest.mark.asyncio
    async def test_two_addresses_in_one_ipv6_network_share_the_cap(self):
        """
        GIVEN a cap of one message
        WHEN two IPv6 addresses of one /64 ask, and then one of another /64
        THEN the second is refused and the third is let through
        """
        # GIVEN
        throttle = InMemoryAssistantThrottle(max_per_hour=1)

        # WHEN
        async with self._charge(throttle, _request("2001:db8:1:2::1")):
            pass
        with pytest.raises(AssistantRateLimitedError):
            async with self._charge(throttle, _request("2001:db8:1:2:ffff::9")):
                pass

        # THEN
        async with self._charge(throttle, _request("2001:db8:1:3::1")):
            pass

    @pytest.mark.asyncio
    async def test_an_unreachable_store_raises_unavailable_and_never_runs_the_body(self):
        """
        GIVEN an address throttle whose store cannot be reached
        WHEN the dependency runs
        THEN AssistantUnavailableError is raised, the body never runs and no retry time is asked
        """
        # GIVEN
        throttle = MagicMock()
        throttle.charge_key.side_effect = AssistantUnavailableError("store down")
        ran: list[str] = []

        # WHEN
        with pytest.raises(AssistantUnavailableError):
            async with self._charge(throttle):
                ran.append("body")

        # THEN
        assert ran == []
        throttle.retry_after_key.assert_not_called()
        throttle.refund.assert_not_called()


class TestOpenChatTurn:
    """The client and the context are built for one request and the client is always closed."""

    @staticmethod
    def _open(
        data: AssistantChatRequest,
        request: Request,
        retriever: Any,
        throttle: Any = None,
        ceiling: Any = None,
        address: Any = None,
    ):
        counted = deps.CountedRequest(
            data, Charge("user", allowed=True), Charge(GLOBAL_KEY, allowed=True)
        )
        return asynccontextmanager(deps.open_chat_turn)(
            request,
            counted,
            "token-abc",
            retriever,
            throttle or MagicMock(),
            ceiling or MagicMock(),
            address or deps.AddressCharge(MagicMock(), ADDRESS_CHARGE),
        )

    @pytest.mark.asyncio
    async def test_builds_a_client_for_this_caller_and_a_context_around_it(self, fake_client):
        """
        GIVEN a request naming a project and a locale
        WHEN the turn is opened
        THEN the client carries the caller's token and address, and the context holds
             that client, the given retriever, the project id as a string and the locale
        """
        # GIVEN
        request = _request("203.0.113.5")
        retriever = MagicMock()
        data = AssistantChatRequest(message="hi", project_id=UUID(PROJECT_ID), locale="cs")

        # WHEN
        async with self._open(data, request, retriever) as turn:
            # THEN
            assert turn.request is data
            ctx = turn.context
            assert isinstance(ctx, AssistantContext)
            (client,) = fake_client.instances
            assert client.app is request.app
            assert client.access_token == "token-abc"
            assert client.client_ip == "203.0.113.5"
            assert ctx.client is client
            assert ctx.retriever is retriever
            assert ctx.current_project_id == PROJECT_ID
            assert isinstance(ctx.current_project_id, str)
            assert ctx.locale == "cs"
            assert ctx.tool_outputs == []

    @pytest.mark.asyncio
    async def test_a_request_without_a_project_has_no_current_project(self, fake_client):
        """
        GIVEN a request that names no project
        WHEN the turn is opened
        THEN the context has no current project
        """
        # WHEN
        async with self._open(AssistantChatRequest(message="hi"), _request(), MagicMock()) as turn:
            # THEN
            assert turn.context.current_project_id is None

    @pytest.mark.asyncio
    async def test_closes_the_client_when_the_turn_ends(self, fake_client):
        """
        GIVEN an opened turn
        WHEN the block ends normally
        THEN the client was closed exactly once
        """
        # WHEN
        async with self._open(AssistantChatRequest(message="hi"), _request(), MagicMock()):
            (client,) = fake_client.instances
            assert client.closed == 0

        # THEN
        assert client.closed == 1

    @pytest.mark.asyncio
    async def test_a_failure_while_building_the_client_leaves_the_address_charge_unowned(self):
        """
        GIVEN a client class that raises when it is built
        WHEN the turn is opened
        THEN the error propagates and the address holder was not taken over, so the charge is
             still given back by the dependency that took it
        """
        # GIVEN
        address = deps.AddressCharge(MagicMock(), ADDRESS_CHARGE)

        # WHEN
        with (
            patch.object(deps, "UserApiClient", side_effect=RuntimeError("no client")),
            pytest.raises(RuntimeError, match="no client"),
        ):
            async with self._open(
                AssistantChatRequest(message="hi"), _request(), MagicMock(), address=address
            ):
                pass

        # THEN
        assert address.taken_over is False

    @pytest.mark.asyncio
    async def test_closes_the_client_when_the_turn_fails(self, fake_client):
        """
        GIVEN an opened turn
        WHEN the block raises
        THEN the client was still closed exactly once and the failure leaves the turn
        """
        # WHEN
        with pytest.raises(AssistantTurnFailedError):
            async with self._open(AssistantChatRequest(message="hi"), _request(), MagicMock()):
                raise RuntimeError("boom")

        # THEN
        (client,) = fake_client.instances
        assert client.closed == 1

    @pytest.mark.asyncio
    async def test_a_failure_before_preparation_finished_gives_all_three_messages_back(
        self, fake_client
    ):
        """
        GIVEN an opened turn whose context was not marked prepared
        WHEN the block raises an ordinary error
        THEN each charge is refunded on the throttle that took it, the address's included, the
             failure leaves the turn and the client was still closed
        """
        # GIVEN
        throttle, ceiling = MagicMock(), MagicMock()
        address = deps.AddressCharge(MagicMock(), ADDRESS_CHARGE)
        data = AssistantChatRequest(message="hi")

        # WHEN
        with pytest.raises(AssistantTurnFailedError):
            async with self._open(data, _request(), MagicMock(), throttle, ceiling, address):
                raise RuntimeError("boom")

        # THEN
        throttle.refund.assert_called_once_with(Charge("user", allowed=True))
        ceiling.refund.assert_called_once_with(Charge(GLOBAL_KEY, allowed=True))
        address.throttle.refund.assert_called_once_with(ADDRESS_CHARGE)
        assert address.taken_over is True
        (client,) = fake_client.instances
        assert client.closed == 1

    @pytest.mark.asyncio
    async def test_a_failing_refund_neither_replaces_the_error_nor_skips_the_other(
        self, fake_client
    ):
        """
        GIVEN an opened turn that is not marked prepared and a user throttle whose refund raises
        WHEN the block raises an ordinary error
        THEN the failure leaves the turn, the ceiling is still refunded and the failed refund is
             logged as an event without the charge
        """
        # GIVEN
        throttle, ceiling = MagicMock(), MagicMock()
        throttle.refund.side_effect = ConnectionError("store down")

        # WHEN
        with (
            captured_log_records("api.security") as records,
            pytest.raises(AssistantTurnFailedError),
        ):
            async with self._open(
                AssistantChatRequest(message="hi"), _request(), MagicMock(), throttle, ceiling
            ):
                raise RuntimeError("boom")

        # THEN
        ceiling.refund.assert_called_once_with(Charge(GLOBAL_KEY, allowed=True))
        (record,) = [r for r in records if getattr(r, "event", None) == "assistant_refund_failed"]
        assert record.levelno == logging.WARNING
        assert record.exc_info is not None
        assert "user" not in record.getMessage()
        (client,) = fake_client.instances
        assert client.closed == 1

    @pytest.mark.asyncio
    async def test_a_failure_after_preparation_finished_keeps_every_message(self, fake_client):
        """
        GIVEN an opened turn whose context was marked prepared
        WHEN the block raises an ordinary error, as a failing answer model would
        THEN nothing is refunded and the failure leaves the turn
        """
        # GIVEN
        throttle, ceiling = MagicMock(), MagicMock()
        address = deps.AddressCharge(MagicMock(), ADDRESS_CHARGE)

        # WHEN
        with pytest.raises(AssistantTurnFailedError):
            async with self._open(
                AssistantChatRequest(message="hi"),
                _request(),
                MagicMock(),
                throttle,
                ceiling,
                address,
            ) as turn:
                turn.context.prepared = True
                raise RuntimeError("boom")

        # THEN
        throttle.refund.assert_not_called()
        ceiling.refund.assert_not_called()
        address.throttle.refund.assert_not_called()

    @pytest.mark.asyncio
    async def test_an_unmapped_failure_leaves_as_its_type_and_place_without_its_text(
        self, fake_client
    ):
        """
        GIVEN an opened turn on an app with no handler for RuntimeError
        WHEN the block raises a RuntimeError whose message holds text
        THEN the turn raises AssistantTurnFailedError naming RuntimeError and where it was
             raised, in its attributes and in its own message (the part a traceback or an
             error report shows), and neither it nor the chain it hangs on holds that text
        """
        # WHEN
        with pytest.raises(AssistantTurnFailedError) as raised:
            async with self._open(AssistantChatRequest(message="hi"), _request(), MagicMock()):
                raise RuntimeError("the user asked about SENTINEL-TEXT")

        # THEN
        failure = raised.value
        assert failure.failed_type == "RuntimeError"
        assert failure.where.startswith("tests/unit/api/assistant/test_deps.py:")
        assert "RuntimeError" in str(failure)
        assert failure.where in str(failure)
        assert "SENTINEL-TEXT" not in str(failure)
        assert failure.__cause__ is None
        assert failure.__suppress_context__ is True

    @pytest.mark.asyncio
    async def test_a_failure_the_app_has_a_handler_for_leaves_as_it_is(self, fake_client):
        """
        GIVEN an opened turn on an app with a handler for AssistantUnavailableError, and one
            that is registered for Exception only
        WHEN the block raises AssistantUnavailableError, and then a RuntimeError
        THEN the first propagates unchanged, so its handler answers it, and the second is
             replaced, since the handler for Exception is the catch-all and does not count
        """
        # GIVEN
        request = _request()
        request.app.add_exception_handler(AssistantUnavailableError, assistant_unavailable_handler)
        request.app.add_exception_handler(Exception, lambda *_: None)
        outage = AssistantUnavailableError("down")

        # WHEN / THEN
        with pytest.raises(AssistantUnavailableError) as mapped:
            async with self._open(AssistantChatRequest(message="hi"), request, MagicMock()):
                raise outage
        assert mapped.value is outage
        with pytest.raises(AssistantTurnFailedError):
            async with self._open(AssistantChatRequest(message="hi"), request, MagicMock()):
                raise RuntimeError("boom")

    @pytest.mark.asyncio
    async def test_a_subclass_of_a_failure_the_app_has_a_handler_for_leaves_as_it_is(
        self, fake_client
    ):
        """
        GIVEN an opened turn on an app with a handler for BeCoMeAPIError only
        WHEN the block raises a subclass of BeCoMeAPIError that has no handler of its own
        THEN it propagates unchanged, since the handler of its parent class answers it
        """

        # GIVEN
        class _RefusedError(BeCoMeAPIError):
            """A domain error of a class no handler names."""

        request = _request()
        request.app.add_exception_handler(BeCoMeAPIError, lambda *_: None)
        refused = _RefusedError("no")

        # WHEN
        with pytest.raises(_RefusedError) as raised:
            async with self._open(AssistantChatRequest(message="hi"), request, MagicMock()):
                raise refused

        # THEN
        assert raised.value is refused

    @pytest.mark.asyncio
    async def test_a_turn_that_ends_without_an_error_keeps_every_message(self, fake_client):
        """
        GIVEN an opened turn that is never marked prepared, as when the client goes away and
            the route returns without raising
        WHEN the block ends normally
        THEN nothing is refunded
        """
        # GIVEN
        throttle, ceiling = MagicMock(), MagicMock()
        address = deps.AddressCharge(MagicMock(), ADDRESS_CHARGE)

        # WHEN
        async with self._open(
            AssistantChatRequest(message="hi"), _request(), MagicMock(), throttle, ceiling, address
        ):
            pass

        # THEN
        throttle.refund.assert_not_called()
        ceiling.refund.assert_not_called()
        address.throttle.refund.assert_not_called()

    @pytest.mark.asyncio
    async def test_a_cancelled_turn_keeps_every_message(self, fake_client):
        """
        GIVEN an opened turn that is not marked prepared
        WHEN the block is cancelled
        THEN nothing is refunded, since a cancellation is not a failure of preparation
        """
        # GIVEN
        throttle, ceiling = MagicMock(), MagicMock()
        address = deps.AddressCharge(MagicMock(), ADDRESS_CHARGE)

        # WHEN
        with pytest.raises(asyncio.CancelledError):
            async with self._open(
                AssistantChatRequest(message="hi"),
                _request(),
                MagicMock(),
                throttle,
                ceiling,
                address,
            ):
                raise asyncio.CancelledError

        # THEN
        throttle.refund.assert_not_called()
        ceiling.refund.assert_not_called()
        address.throttle.refund.assert_not_called()

    @pytest.mark.asyncio
    async def test_each_turn_gets_its_own_client_and_source_registry(self, fake_client):
        """
        GIVEN two turns opened one after the other
        WHEN their contexts are compared
        THEN neither the client nor the source registry is shared, so one caller's token
             never reaches another caller's request
        """
        # WHEN
        async with self._open(AssistantChatRequest(message="a"), _request(), MagicMock()) as one:
            pass
        async with self._open(AssistantChatRequest(message="b"), _request(), MagicMock()) as two:
            pass

        # THEN
        assert one.context.client is not two.context.client
        assert one.context.sources is not two.context.sources
        assert one.context.tool_outputs is not two.context.tool_outputs


class TestMessageLength:
    """A message longer than assistant_max_message_chars is refused before anything is built."""

    def test_a_message_of_the_configured_length_passes(self):
        """
        GIVEN a limit of ten characters
        WHEN a message of exactly ten is checked
        THEN the same request comes back
        """
        # GIVEN
        data = AssistantChatRequest(message="x" * 10)

        # WHEN
        checked = deps.get_chat_request(data, _settings(assistant_max_message_chars=10))

        # THEN
        assert checked is data

    def test_one_character_more_is_refused_without_echoing_the_text(self):
        """
        GIVEN a limit of ten characters
        WHEN a message of eleven is checked
        THEN the domain ValidationError is raised, naming the limit and not the text
        """
        # GIVEN
        data = AssistantChatRequest(message="secret text")

        # WHEN/THEN
        with pytest.raises(ValidationError, match="10") as raised:
            deps.get_chat_request(data, _settings(assistant_max_message_chars=10))
        assert "secret text" not in str(raised.value)

    def test_the_default_limit_lets_the_schema_ceiling_through(self):
        """
        GIVEN the default settings
        WHEN a message of 4000 characters, the schema's own ceiling, is checked
        THEN it passes
        """
        # GIVEN
        data = AssistantChatRequest(message="x" * 4000)

        # WHEN/THEN
        assert deps.get_chat_request(data, _settings()) is data


class TestBuildFailures:
    """A backend that is down while a process-wide object is built is unavailable, not a bug."""

    @pytest.fixture
    def records(self):
        with captured_log_records("api.assistant.deps") as captured:
            yield captured

    @pytest.mark.parametrize(
        ("failure", "role"),
        [
            (
                OperationalError("SELECT 1", {}, Exception("connection refused by secret-host")),
                "vector_db",
            ),
            (ConnectionRefusedError("secret-host refused"), "vector_db"),
            (
                tagged(
                    openai.APIConnectionError(request=httpx.Request("GET", "http://secret-host/")),
                    "query",
                ),
                "query",
            ),
            (CollectionUnavailableError("collection 'secret_table' cannot be opened"), "vector_db"),
        ],
        ids=lambda e: type(e).__name__,
    )
    def test_the_retriever_being_built_against_a_down_backend_is_unavailable(
        self, failure, role, records
    ):
        """
        GIVEN a store that cannot be opened because its backend is down
        WHEN the retriever is requested
        THEN AssistantUnavailableError is raised, the engine's pool is closed, and one
             warning records the event, the mode, the error class and the role of the
             server (the document index unless the error was tagged at another source),
             never the error's text
        """
        # GIVEN
        settings = _settings()
        engine = _engine()

        # WHEN
        with (
            patch.object(deps, "get_settings", return_value=settings),
            patch.object(deps, "make_engine", return_value=engine),
            patch.object(deps, "make_embeddings"),
            patch.object(deps, "open_store", side_effect=failure),
            pytest.raises(AssistantUnavailableError),
        ):
            deps.get_docs_retriever()

        # THEN
        engine.close.assert_awaited_once()
        (record,) = records
        assert record.levelno == logging.WARNING
        assert (record.event, record.mode, record.reason) == (
            "assistant_dependency_unavailable",
            settings.assistant_mode,
            type(failure).__name__,
        )
        assert record.role == role
        assert not any(
            "secret-host" in str(value) or "secret_table" in str(value)
            for value in vars(record).values()
        )

    def test_an_error_outside_the_list_still_surfaces_as_itself(self):
        """
        GIVEN a store that fails with a programming error while it is opened
        WHEN the retriever is requested
        THEN that error propagates and is not turned into unavailability
        """
        # WHEN/THEN
        with (
            patch.object(deps, "get_settings", return_value=_settings()),
            patch.object(deps, "make_engine", return_value=_engine()),
            patch.object(deps, "make_embeddings"),
            patch.object(deps, "open_store", side_effect=RuntimeError("bug")),
            pytest.raises(RuntimeError, match="bug"),
        ):
            deps.get_docs_retriever()

    def test_a_missing_vector_database_url_is_unavailable_and_names_the_setting(self, records):
        """
        GIVEN no ASSISTANT_VECTOR_DB_URL
        WHEN the retriever is requested
        THEN AssistantUnavailableError is raised without an engine being made, and one warning
             names the missing setting and nothing else
        """
        # GIVEN
        settings = _settings(assistant_vector_db_url="")

        # WHEN
        with (
            patch.object(deps, "get_settings", return_value=settings),
            patch.object(deps, "make_engine") as make_engine,
            pytest.raises(AssistantUnavailableError),
        ):
            deps.get_docs_retriever()

        # THEN
        make_engine.assert_not_called()
        (record,) = records
        assert record.levelno == logging.WARNING
        assert (record.event, record.setting) == (
            "assistant_setting_missing",
            "ASSISTANT_VECTOR_DB_URL",
        )

    def test_a_failed_build_is_not_cached(self):
        """
        GIVEN a retriever that failed to build because the database was down
        WHEN the database is back and the retriever is requested again, without clearing
             any cache
        THEN it is built on a fresh engine, and the failed attempt's engine was closed
        """
        # GIVEN
        settings = _settings()
        first, second = _engine(), _engine()
        with (
            patch.object(deps, "get_settings", return_value=settings),
            patch.object(deps, "get_query_model", return_value=MagicMock()),
            patch.object(deps, "make_engine", side_effect=[first, second]),
            patch.object(deps, "make_embeddings"),
            patch.object(
                deps, "open_store", side_effect=[ConnectionRefusedError("down"), MagicMock()]
            ),
            patch.object(deps, "DocsRetriever", side_effect=lambda **_: MagicMock()),
        ):
            with pytest.raises(AssistantUnavailableError):
                deps.get_docs_retriever()

            # WHEN
            retriever = deps.get_docs_retriever()

        # THEN
        assert retriever is not None
        first.close.assert_awaited_once()
        second.close.assert_not_awaited()

    def test_a_failure_after_the_store_opened_still_closes_the_engine(self):
        """
        GIVEN a store that opened, and a retriever that fails to build after it
        WHEN the retriever is requested
        THEN the engine is closed and the error goes on, unchanged
        """
        # GIVEN
        engine = _engine()
        with (
            patch.object(deps, "get_settings", return_value=_settings()),
            patch.object(deps, "get_query_model", return_value=MagicMock()),
            patch.object(deps, "make_engine", return_value=engine),
            patch.object(deps, "make_embeddings"),
            patch.object(deps, "open_store", return_value=MagicMock()),
            patch.object(deps, "DocsRetriever", side_effect=RuntimeError("bad config")),
            # WHEN/THEN
            pytest.raises(RuntimeError, match="bad config"),
        ):
            deps.get_docs_retriever()

        engine.close.assert_awaited_once()

    def test_a_failing_close_does_not_replace_the_original_error(self):
        """
        GIVEN a database that is down and an engine whose close fails too
        WHEN the retriever is requested
        THEN the outage is what is reported, not the failure to close
        """
        # GIVEN
        engine = _engine()
        engine.close.side_effect = RuntimeError("close failed")
        with (
            patch.object(deps, "get_settings", return_value=_settings()),
            patch.object(deps, "make_engine", return_value=engine),
            patch.object(deps, "make_embeddings"),
            patch.object(deps, "open_store", side_effect=ConnectionRefusedError("down")),
            # WHEN/THEN
            pytest.raises(AssistantUnavailableError),
        ):
            deps.get_docs_retriever()

        engine.close.assert_awaited_once()

    def test_a_failing_close_is_logged_and_the_original_error_still_propagates(self, records):
        """
        GIVEN a store that fails to open with a programming error and an engine whose close fails
        WHEN the retriever is requested
        THEN the programming error is what propagates, and one warning records the failed close
             with the error class only, never its text
        """
        # GIVEN
        engine = _engine()
        engine.close.side_effect = ConnectionError("close failed at secret-host")

        # WHEN
        with (
            patch.object(deps, "get_settings", return_value=_settings()),
            patch.object(deps, "make_engine", return_value=engine),
            patch.object(deps, "make_embeddings"),
            patch.object(deps, "open_store", side_effect=RuntimeError("bug")),
            pytest.raises(RuntimeError, match="bug"),
        ):
            deps.get_docs_retriever()

        # THEN
        (record,) = records
        assert record.levelno == logging.WARNING
        assert (record.event, record.reason) == ("assistant_engine_close_failed", "ConnectionError")
        assert not any("secret-host" in str(value) for value in vars(record).values())

    def test_concurrent_cold_requests_publish_one_retriever_and_close_the_rest(self):
        """
        GIVEN a slow engine build and several threads asking for the retriever at once
        WHEN they all start together on a cold process
        THEN every thread gets the same retriever, the engine published with it stays open,
             and every other engine that was built is closed
        """
        # GIVEN
        threads_count = 4
        start = threading.Barrier(threads_count, timeout=10)
        engines: list[MagicMock] = []
        results: list[Any] = []

        def _slow_engine(*args: Any, **kwargs: Any) -> MagicMock:
            time.sleep(0.05)
            engine = _engine()
            engines.append(engine)
            return engine

        def _ask() -> None:
            start.wait()
            results.append(deps.get_docs_retriever())

        with (
            patch.object(deps, "get_settings", return_value=_settings()),
            patch.object(deps, "get_query_model", return_value=MagicMock()),
            patch.object(deps, "make_engine", side_effect=_slow_engine),
            patch.object(deps, "make_embeddings"),
            patch.object(deps, "open_store", return_value=MagicMock()),
            patch.object(deps, "DocsRetriever", side_effect=lambda **_: MagicMock()),
        ):
            # WHEN
            workers = [threading.Thread(target=_ask) for _ in range(threads_count)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=10)

        # THEN
        assert not any(worker.is_alive() for worker in workers)
        assert len(results) == threads_count
        assert all(result is results[0] for result in results)
        assert deps._docs_resources is not None
        published = deps._docs_resources[1]
        assert published in engines
        published.close.assert_not_awaited()
        for engine in engines:
            if engine is not published:
                engine.close.assert_awaited_once()

    def test_a_losing_engine_that_fails_to_close_is_logged(self, records):
        """
        GIVEN a retriever already published by another thread, and a build that finishes after
            it, on an engine whose close fails
        WHEN the late build is published
        THEN the published retriever is returned, and one warning records the failed close
        """
        # GIVEN
        winner = (MagicMock(name="published"), _engine())
        loser_engine = _engine()
        loser_engine.close.side_effect = ConnectionError("close failed at secret-host")

        def _late_build() -> tuple[Any, Any]:
            deps._docs_resources = winner
            return MagicMock(name="late"), loser_engine

        # WHEN
        with patch.object(deps, "_build_docs_retriever", side_effect=_late_build):
            retriever = deps.get_docs_retriever()

        # THEN
        assert retriever is winner[0]
        winner[1].close.assert_not_awaited()
        (record,) = records
        assert (record.event, record.reason) == ("assistant_engine_close_failed", "ConnectionError")

    def test_failing_builds_are_not_serialised(self):
        """
        GIVEN the vector database down, and two threads that each need the other's build to
            overlap with its own to finish
        WHEN both ask for the retriever at once
        THEN both fail with the outage, so neither waited for the other's build to end
        """
        # GIVEN
        overlap = threading.Barrier(2, timeout=10)
        outcomes: list[str] = []

        def _store_down(*args: Any, **kwargs: Any) -> None:
            overlap.wait()
            raise ConnectionRefusedError("down")

        def _ask() -> None:
            try:
                deps.get_docs_retriever()
            except AssistantUnavailableError:
                outcomes.append("unavailable")
            except Exception as exc:
                outcomes.append(type(exc).__name__)

        with (
            patch.object(deps, "get_settings", return_value=_settings()),
            patch.object(deps, "make_engine", side_effect=lambda *a, **k: _engine()),
            patch.object(deps, "make_embeddings"),
            patch.object(deps, "open_store", side_effect=_store_down),
        ):
            # WHEN
            workers = [threading.Thread(target=_ask) for _ in range(2)]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(timeout=10)

        # THEN
        assert not any(worker.is_alive() for worker in workers)
        assert outcomes == ["unavailable", "unavailable"]
        assert deps._docs_resources is None


class TestCloseEngine:
    """The loop an unused engine is closed on has the application's exception handler."""

    def test_the_close_runs_on_a_loop_with_the_application_handler(self):
        """
        GIVEN an engine whose close coroutine records the handler of the loop it runs on
        WHEN the engine is closed from a worker thread, as a lost build race does
        THEN that loop's exception handler is ``loop_exception_handler``
        """
        # GIVEN
        seen: list[Any] = []

        async def close() -> None:
            seen.append(asyncio.get_running_loop().get_exception_handler())

        engine = MagicMock(name="engine", close=close)

        # WHEN
        worker = threading.Thread(target=deps._close_engine, args=(engine,))
        worker.start()
        worker.join(timeout=10)

        # THEN
        assert seen == [loop_exception_handler]


class _MissingError(Exception):
    """A domain error that the mini app's handler turns into a 404, like ProjectNotFoundError."""


def _mini_app() -> tuple[FastAPI, list[Any]]:
    """Build an app whose one route takes the turn dependency and reports what it saw."""
    app = FastAPI()
    opened: list[Any] = []

    def _counting_retriever() -> Any:
        return MagicMock()

    app.dependency_overrides[deps.get_docs_retriever] = _counting_retriever

    def _budget_that_passes(data: deps.ChatRequestDep) -> deps.CountedRequest:
        return deps.CountedRequest(
            data, Charge("user", allowed=True), Charge(GLOBAL_KEY, allowed=True)
        )

    app.dependency_overrides[deps.enforce_message_limit] = _budget_that_passes
    app.state.throttle, app.state.ceiling, app.state.address = MagicMock(), MagicMock(), MagicMock()
    app.state.address.charge_key.return_value = ADDRESS_CHARGE
    app.dependency_overrides[get_assistant_throttle] = lambda: app.state.throttle
    app.dependency_overrides[get_assistant_global_throttle] = lambda: app.state.ceiling
    app.dependency_overrides[get_assistant_address_throttle] = lambda: app.state.address

    @app.exception_handler(_MissingError)
    async def _missing(request: Request, exc: _MissingError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": "missing"})

    @app.post("/turn")
    async def turn_route(turn: deps.PreparedTurnDep) -> dict[str, Any]:
        opened.append(turn)
        return {"message": turn.request.message, "project": turn.context.current_project_id}

    @app.post("/missing")
    async def missing_route(turn: deps.PreparedTurnDep) -> None:
        raise _MissingError

    @app.post("/after-preparation")
    async def after_preparation_route(turn: deps.PreparedTurnDep) -> None:
        turn.context.prepared = True
        raise _MissingError

    return app, opened


class TestPreparedTurnThroughFastAPI:
    """The body is read and validated once, and the route sees what the dependency built."""

    def test_the_body_is_validated_once_and_reaches_route_and_context(self, fake_client):
        """
        GIVEN a route that takes the turn dependency
        WHEN a valid body is posted with a bearer token
        THEN the client was built once with that token, and the route's request and the
             context's project come from the same body
        """
        # GIVEN
        app, opened = _mini_app()

        # WHEN
        response = TestClient(app).post(
            "/turn",
            json={"message": "hi", "project_id": PROJECT_ID},
            headers={"Authorization": "Bearer token-xyz"},
        )

        # THEN
        assert response.status_code == 200
        assert response.json()["message"] == "hi"
        assert response.json()["project"] == PROJECT_ID
        assert len(opened) == 1
        (client,) = fake_client.instances
        assert client.access_token == "token-xyz"  # pragma: allowlist secret
        assert client.closed == 1

    def test_an_invalid_body_is_refused_once_and_builds_no_client(self, fake_client):
        """
        GIVEN a route that takes the turn dependency
        WHEN a body with an unknown field is posted
        THEN the answer is one 422 error for that field, and no client was built
        """
        # GIVEN
        app, opened = _mini_app()

        # WHEN
        response = TestClient(app).post(
            "/turn",
            json={"message": "hi", "unknown": 1},
            headers={"Authorization": "Bearer token-xyz"},
        )

        # THEN
        assert response.status_code == 422
        assert [error["loc"] for error in response.json()["detail"]] == [["body", "unknown"]]
        assert opened == []
        assert fake_client.instances == []

    def test_an_error_the_app_turns_into_a_404_reaches_the_dependency_and_is_refunded(
        self, fake_client
    ):
        """
        GIVEN a route that raises an error the application's handler answers with 404
        WHEN a valid body is posted
        THEN the answer is that 404, the three charges were refunded once each and the client
            closed
        """
        # GIVEN
        app, _ = _mini_app()

        # WHEN
        response = TestClient(app).post(
            "/missing", json={"message": "hi"}, headers={"Authorization": "Bearer token-xyz"}
        )

        # THEN
        assert response.status_code == 404
        app.state.throttle.refund.assert_called_once_with(Charge("user", allowed=True))
        app.state.ceiling.refund.assert_called_once_with(Charge(GLOBAL_KEY, allowed=True))
        app.state.address.refund.assert_called_once_with(ADDRESS_CHARGE)
        (client,) = fake_client.instances
        assert client.closed == 1

    def test_the_same_error_after_preparation_refunds_nothing(self, fake_client):
        """
        GIVEN a route that marks its turn prepared and then raises the same 404 error
        WHEN a valid body is posted
        THEN the answer is the 404 and no charge was refunded
        """
        # GIVEN
        app, _ = _mini_app()

        # WHEN
        response = TestClient(app).post(
            "/after-preparation",
            json={"message": "hi"},
            headers={"Authorization": "Bearer token-xyz"},
        )

        # THEN
        assert response.status_code == 404
        app.state.throttle.refund.assert_not_called()
        app.state.ceiling.refund.assert_not_called()
        app.state.address.refund.assert_not_called()

    def test_a_request_without_a_token_builds_no_client(self, fake_client):
        """
        GIVEN a route that takes the turn dependency
        WHEN a valid body is posted with neither a cookie nor a bearer token
        THEN the answer is 401 and no client was built
        """
        # GIVEN
        app, _ = _mini_app()

        # WHEN
        response = TestClient(app).post("/turn", json={"message": "hi"})

        # THEN
        assert response.status_code == 401
        assert fake_client.instances == []


def _store_down_throttle() -> RedisAssistantThrottle:
    """Return a Redis throttle whose count fails with a store error, with a budget of five."""
    client = MagicMock()
    client.pipeline.return_value.execute.side_effect = redis.RedisError("down")
    return RedisAssistantThrottle(client, max_per_hour=5)


def _spent(throttle: InMemoryAssistantThrottle) -> int:
    """Return how many messages an in-memory throttle holds across all its keys."""
    return sum(count for count, _ in throttle._counts.values())


def _throttled_app(user: Any, ceiling: Any, address: Any) -> tuple[FastAPI, list[str]]:
    """Build an app whose route takes the address charge and the message limit, as the chat does."""
    app = FastAPI()
    ran: list[str] = []
    app.dependency_overrides[deps.get_docs_retriever] = lambda: MagicMock()
    app.dependency_overrides[deps.get_assistant_user] = lambda: MagicMock(id=uuid4())
    app.dependency_overrides[get_assistant_throttle] = lambda: user
    app.dependency_overrides[get_assistant_global_throttle] = lambda: ceiling
    app.dependency_overrides[get_assistant_address_throttle] = lambda: address
    app.add_exception_handler(AssistantUnavailableError, assistant_unavailable_handler)  # type: ignore[arg-type]

    @app.post("/turn", dependencies=[Depends(deps.charge_address_turn)])
    async def turn_route(counted: deps.CountedChatRequestDep) -> dict[str, str]:
        ran.append("body")
        return {"message": counted.request.message}

    return app, ran


class TestThrottleStoreFailureThroughFastAPI:
    """A store error on any of the three throttles refuses the turn as unavailable."""

    @pytest.mark.parametrize("down", ["user", "ceiling", "address"])
    def test_the_refusal_is_the_fixed_503_and_earlier_charges_are_given_back(self, down):
        """
        GIVEN one of the three throttles with a Redis store that fails on the count and two
              in-memory throttles that count the other charges of the request
        WHEN a valid chat request is posted
        THEN the answer is the 503 with the fixed unavailable body and no Retry-After, the
             route never ran, and every charge taken before the failing one is back to zero
        """
        # GIVEN
        user = _store_down_throttle() if down == "user" else InMemoryAssistantThrottle(5)
        ceiling = _store_down_throttle() if down == "ceiling" else InMemoryAssistantThrottle(5)
        address = _store_down_throttle() if down == "address" else InMemoryAssistantThrottle(5)
        app, ran = _throttled_app(user, ceiling, address)

        # WHEN
        response = TestClient(app).post("/turn", json={"message": "hi"})

        # THEN
        assert response.status_code == 503
        assert response.json() == {"detail": UNAVAILABLE_DETAIL}
        assert "Retry-After" not in response.headers
        assert ran == []
        for throttle in (user, ceiling, address):
            if isinstance(throttle, InMemoryAssistantThrottle):
                assert _spent(throttle) == 0

    def test_a_give_back_that_hits_a_store_error_is_only_logged(self):
        """
        GIVEN a global throttle whose store fails on the count, and a user throttle in Redis
              whose give-back script also fails
        WHEN a valid chat request is posted
        THEN the answer is still the fixed 503, the failed give-back is logged at WARNING, and
             the user's message stays spent in the store until its window closes
        """
        # GIVEN
        fake = fakeredis.FakeStrictRedis()
        user = RedisAssistantThrottle(fake, max_per_hour=5)
        app, ran = _throttled_app(user, _store_down_throttle(), InMemoryAssistantThrottle(5))

        # WHEN
        with (
            patch.object(fake, "eval", side_effect=redis.RedisError("down")),
            captured_log_records("api.security") as records,
        ):
            response = TestClient(app).post("/turn", json={"message": "hi"})

        # THEN
        assert response.status_code == 503
        assert response.json() == {"detail": UNAVAILABLE_DETAIL}
        assert ran == []
        events = [getattr(r, "event", None) for r in records]
        assert "assistant_throttle_refund_unavailable" in events
        (key,) = fake.keys("*")
        assert int(fake.get(key)) == 1

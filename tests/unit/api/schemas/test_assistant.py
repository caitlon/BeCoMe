"""Tests for the assistant chat request and response schemas."""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from api.config import Settings
from api.schemas.assistant import (
    MAX_HISTORY_CONTENT_CHARS,
    MAX_HISTORY_ENTRIES,
    MAX_MESSAGE_CHARS,
    AnswerChecks,
    AssistantChatRequest,
    AssistantChatResponse,
    AssistantConfigResponse,
    ChatTurn,
    SourceRef,
    TurnTiming,
    TurnUsage,
)


def _default(name: str) -> int:
    """Return a Settings field's declared default, ignoring any local .env."""
    return Settings.model_fields[name].default


class TestLimitsMatchSettings:
    """The schema bounds and the Settings defaults describe the same limits."""

    def test_history_bound_is_two_entries_per_configured_exchange(self):
        """
        GIVEN the default assistant_max_history_turns
        WHEN compared with the schema's history bound
        THEN the bound is twice that, one user and one assistant entry per exchange
        """
        assert 2 * _default("assistant_max_history_turns") == MAX_HISTORY_ENTRIES

    def test_message_bound_equals_the_configured_message_limit(self):
        """
        GIVEN the default assistant_max_message_chars
        WHEN compared with the schema's message bound
        THEN they are equal
        """
        assert _default("assistant_max_message_chars") == MAX_MESSAGE_CHARS


class TestChatTurn:
    """A history entry is a bounded user or assistant message."""

    @pytest.mark.parametrize("role", ["user", "assistant"])
    def test_accepts_the_two_chat_roles(self, role):
        """
        GIVEN a user or assistant role
        WHEN a ChatTurn is built
        THEN it is accepted
        """
        assert ChatTurn(role=role, content="hi").role == role

    @pytest.mark.parametrize("role", ["system", "tool", "developer", ""])
    def test_rejects_any_other_role(self, role):
        """
        GIVEN a role that could smuggle in instructions or tool output
        WHEN a ChatTurn is built
        THEN validation fails
        """
        with pytest.raises(ValidationError):
            ChatTurn(role=role, content="hi")

    def test_rejects_content_over_the_history_limit(self):
        """
        GIVEN a history entry one character over the history cap
        WHEN a ChatTurn is built
        THEN validation fails, and content at the cap, longer than a message, is accepted
        """
        assert ChatTurn(role="assistant", content="a" * MAX_HISTORY_CONTENT_CHARS)
        with pytest.raises(ValidationError):
            ChatTurn(role="assistant", content="a" * (MAX_HISTORY_CONTENT_CHARS + 1))

    def test_strips_invisible_characters_from_the_content(self):
        """
        GIVEN history content with a bidi override and a zero-width space
        WHEN a ChatTurn is built
        THEN the content is stored without them
        """
        assert ChatTurn(role="assistant", content="9\u202e1\u200b.4").content == "91.4"

    def test_content_of_only_invisible_characters_becomes_empty(self):
        """
        GIVEN history content made only of invisible characters
        WHEN a ChatTurn is built
        THEN it is accepted and the content is empty
        """
        assert ChatTurn(role="user", content="\u200b\u202e").content == ""

    def test_the_content_limit_applies_to_the_raw_text(self):
        """
        GIVEN content at the cap that is padded with one invisible character
        WHEN a ChatTurn is built
        THEN validation fails although the stripped text would fit
        """
        with pytest.raises(ValidationError):
            ChatTurn(role="user", content="a" * MAX_HISTORY_CONTENT_CHARS + "\u200b")

    def test_a_non_string_content_is_a_type_error(self):
        """
        GIVEN content that is not a string
        WHEN a ChatTurn is built
        THEN validation fails with a type error, not an exception from the stripper
        """
        with pytest.raises(ValidationError) as exc_info:
            ChatTurn.model_validate({"role": "user", "content": 5})

        assert exc_info.value.errors()[0]["type"] == "string_type"

    def test_rejects_unknown_fields(self):
        """
        GIVEN a history entry with a field of its own
        WHEN a ChatTurn is built
        THEN an extra_forbidden error is raised
        """
        with pytest.raises(ValidationError) as exc_info:
            ChatTurn.model_validate({"role": "user", "content": "hi", "name": "x"})

        assert any(err["type"] == "extra_forbidden" for err in exc_info.value.errors())


class TestAssistantChatRequest:
    """The chat request bounds message size and history length."""

    def test_accepts_a_bare_message(self):
        """
        GIVEN only a message
        WHEN the request is built
        THEN history is empty, project_id is None and locale is English
        """
        request = AssistantChatRequest(message="What is Delta max?")

        assert request.history == []
        assert request.project_id is None
        assert request.locale == "en"

    def test_history_default_is_not_shared_between_requests(self):
        """
        GIVEN two requests built without history
        WHEN one history list is appended to
        THEN the other stays empty
        """
        first = AssistantChatRequest(message="a")
        second = AssistantChatRequest(message="b")

        first.history.append(ChatTurn(role="user", content="x"))

        assert second.history == []

    def test_rejects_a_message_of_only_invisible_characters(self):
        """
        GIVEN a message of zero-width spaces, and one of a space and a bidi override
        WHEN the request is built
        THEN validation fails
        """
        with pytest.raises(ValidationError):
            AssistantChatRequest(message="\u200b\u200b")
        with pytest.raises(ValidationError):
            AssistantChatRequest(message=" \u202e\n")

    def test_strips_invisible_characters_from_the_message(self):
        """
        GIVEN a message with a bidi override
        WHEN the request is built
        THEN the message is stored without it
        """
        assert AssistantChatRequest(message="What is 9\u202e1.4?").message == "What is 91.4?"

    def test_the_message_limit_applies_to_the_raw_text(self):
        """
        GIVEN a message at the cap that is padded with one invisible character
        WHEN the request is built
        THEN validation fails although the stripped text would fit
        """
        with pytest.raises(ValidationError):
            AssistantChatRequest(message="a" * MAX_MESSAGE_CHARS + "\u200b")

    def test_a_non_string_message_is_a_type_error(self):
        """
        GIVEN a message that is not a string
        WHEN the request is built
        THEN validation fails with a type error, not an exception from the stripper
        """
        with pytest.raises(ValidationError) as exc_info:
            AssistantChatRequest.model_validate({"message": 5})

        assert exc_info.value.errors()[0]["type"] == "string_type"

    def test_strips_invisible_characters_from_the_history(self):
        """
        GIVEN a history entry with a zero-width space
        WHEN the request is built
        THEN the entry is stored without it
        """
        request = AssistantChatRequest(
            message="hi", history=[ChatTurn(role="user", content="2\u200b3")]
        )

        assert request.history[0].content == "23"

    def test_rejects_an_empty_message(self):
        """
        GIVEN an empty message
        WHEN the request is built
        THEN validation fails
        """
        with pytest.raises(ValidationError):
            AssistantChatRequest(message="")

    @pytest.mark.parametrize("message", [" ", "   ", "\n\t", "\u00a0"])
    def test_rejects_a_whitespace_only_message(self, message):
        """
        GIVEN a message of only whitespace
        WHEN the request is built
        THEN validation fails
        """
        with pytest.raises(ValidationError):
            AssistantChatRequest(message=message)

    def test_a_valid_message_is_kept_exactly_as_sent(self):
        """
        GIVEN a message with leading and trailing whitespace around real text
        WHEN the request is built
        THEN the message is not stripped or otherwise altered
        """
        assert AssistantChatRequest(message="  hi\n").message == "  hi\n"

    def test_a_long_reply_replays_as_history_without_error(self):
        """
        GIVEN a history entry longer than a message may be
        WHEN the request is built
        THEN it is accepted
        """
        turn = ChatTurn(role="assistant", content="a" * (MAX_MESSAGE_CHARS + 1))

        assert AssistantChatRequest(message="and then?", history=[turn])

    def test_message_length_bound(self):
        """
        GIVEN messages at and one over the limit
        WHEN the request is built
        THEN the first is accepted and the second rejected
        """
        assert AssistantChatRequest(message="a" * MAX_MESSAGE_CHARS)
        with pytest.raises(ValidationError):
            AssistantChatRequest(message="a" * (MAX_MESSAGE_CHARS + 1))

    def test_history_length_bound(self):
        """
        GIVEN histories at and one over the limit
        WHEN the request is built
        THEN the first is accepted and the second rejected
        """
        turns = [ChatTurn(role="user", content="hi") for _ in range(MAX_HISTORY_ENTRIES + 1)]

        assert AssistantChatRequest(message="hi", history=turns[:MAX_HISTORY_ENTRIES])
        with pytest.raises(ValidationError):
            AssistantChatRequest(message="hi", history=turns)

    def test_project_id_parses_a_uuid(self):
        """
        GIVEN a UUID string as project_id
        WHEN the request is built
        THEN project_id is a UUID
        """
        project_id = uuid4()

        request = AssistantChatRequest.model_validate(
            {"message": "hi", "project_id": str(project_id)}
        )

        assert request.project_id == project_id

    def test_rejects_a_project_id_that_is_not_a_uuid(self):
        """
        GIVEN a project_id that is not a UUID
        WHEN the request is built
        THEN validation fails
        """
        with pytest.raises(ValidationError):
            AssistantChatRequest(message="hi", project_id="../etc/passwd")

    def test_rejects_an_unknown_locale(self):
        """
        GIVEN a locale the UI does not ship
        WHEN the request is built
        THEN validation fails
        """
        with pytest.raises(ValidationError):
            AssistantChatRequest(message="hi", locale="fr")


class TestSourceRef:
    """A source reference only accepts the two known corpus layers."""

    @pytest.mark.parametrize("layer", ["public", "local"])
    def test_accepts_public_and_local_layers(self, layer):
        """
        GIVEN each corpus layer
        WHEN a SourceRef is built
        THEN it is accepted
        """
        ref = SourceRef(n=1, title="Method", section="Intro", snippet="", url=None, layer=layer)

        assert ref.layer == layer

    def test_rejects_an_unknown_layer(self):
        """
        GIVEN a layer the corpus does not define
        WHEN a SourceRef is built
        THEN validation fails
        """
        with pytest.raises(ValidationError):
            SourceRef(n=1, title="Method", section="Intro", snippet="", url=None, layer="private")

    @pytest.mark.parametrize("url", ["https://becomify.app/docs", None])
    def test_accepts_an_https_url_or_none(self, url):
        """
        GIVEN an https url, or no url at all
        WHEN a SourceRef is built
        THEN it is accepted and keeps the value
        """
        ref = SourceRef(n=1, title="Method", section="", snippet="", url=url, layer="public")

        assert ref.url == url

    @pytest.mark.parametrize(
        "url",
        [
            "javascript:alert(1)",
            "http://becomify.app/docs",
            "data:text/html,x",
            "/docs",
            "",
            "HTTPS://docs.becomify.app/x",
            "https:docs",
            " https://docs.becomify.app/x",
        ],
    )
    def test_rejects_a_url_that_is_not_https(self, url):
        """
        GIVEN a url the browser would render as a link but that is not https
        WHEN a SourceRef is built
        THEN validation fails
        """
        with pytest.raises(ValidationError):
            SourceRef(n=1, title="Method", section="", snippet="", url=url, layer="public")


class TestAssistantChatResponse:
    """The response bundles the answer with its sources, tools, and checks."""

    def test_round_trips_through_model_dump(self):
        """
        GIVEN a response with one source and passing checks
        WHEN it is dumped
        THEN the nested sources, checks and usage appear as plain data
        """
        response = AssistantChatResponse(
            answer="The compromise is 14.31 [1].",
            sources=[
                SourceRef(
                    n=1,
                    title="Worked example",
                    section="Result",
                    snippet="The compromise is 14.31.",
                    url=None,
                    layer="public",
                )
            ],
            tools_used=["search_docs"],
            checks=AnswerChecks(citations_valid=True, numbers_grounded=True, ungrounded_numbers=[]),
            usage=TurnUsage(
                input_tokens=120, output_tokens=30, total_tokens=150, llm_calls=2, complete=False
            ),
            timing=TurnTiming(ttft_ms=None, total_ms=1234),
        )

        dumped = response.model_dump()

        assert dumped["sources"][0]["n"] == 1
        assert dumped["sources"][0]["snippet"] == "The compromise is 14.31."
        assert dumped["checks"]["numbers_grounded"] is True
        assert dumped["tools_used"] == ["search_docs"]
        assert dumped["usage"] == {
            "input_tokens": 120,
            "output_tokens": 30,
            "total_tokens": 150,
            "llm_calls": 2,
            "complete": False,
        }
        assert dumped["timing"] == {"ttft_ms": None, "total_ms": 1234}

    def test_the_response_says_that_an_ai_wrote_the_answer(self):
        """
        GIVEN a response built without naming its digital source type
        WHEN it is dumped
        THEN it carries the IPTC term for text a generative model wrote
        """
        response = AssistantChatResponse(
            answer="x",
            sources=[],
            tools_used=[],
            checks=AnswerChecks(citations_valid=True, numbers_grounded=True, ungrounded_numbers=[]),
            usage=TurnUsage(
                input_tokens=1, output_tokens=1, total_tokens=2, llm_calls=1, complete=True
            ),
            timing=TurnTiming(ttft_ms=None, total_ms=1),
        )

        assert response.model_dump(mode="json")["digital_source_type"] == (
            "http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"
        )

    def test_the_response_takes_no_other_digital_source_type(self):
        """
        GIVEN a response that names another digital source type
        WHEN it is validated
        THEN it is refused
        """
        with pytest.raises(ValidationError, match="digital_source_type"):
            AssistantChatResponse(
                answer="x",
                sources=[],
                tools_used=[],
                checks=AnswerChecks(
                    citations_valid=True, numbers_grounded=True, ungrounded_numbers=[]
                ),
                usage=TurnUsage(
                    input_tokens=1, output_tokens=1, total_tokens=2, llm_calls=1, complete=True
                ),
                timing=TurnTiming(ttft_ms=None, total_ms=1),
                digital_source_type="http://cv.iptc.org/newscodes/digitalsourcetype/digitalCapture",
            )

    def test_the_response_requires_timing(self):
        """
        GIVEN a response built without timing
        WHEN it is validated
        THEN it is refused
        """
        with pytest.raises(ValidationError):
            AssistantChatResponse(
                answer="x",
                sources=[],
                tools_used=[],
                checks=AnswerChecks(
                    citations_valid=True, numbers_grounded=True, ungrounded_numbers=[]
                ),
                usage=TurnUsage(
                    input_tokens=1, output_tokens=1, total_tokens=2, llm_calls=1, complete=True
                ),
            )


class TestAnswerChecks:
    """The checks carry the three lists of numbers that come from a name or a unit."""

    def test_the_copy_lists_default_to_empty_and_are_not_shared(self):
        """
        GIVEN checks built with the three original fields
        WHEN they are read and dumped
        THEN the three lists are empty, own to each check, and in the dump
        """
        first = AnswerChecks(citations_valid=True, numbers_grounded=True, ungrounded_numbers=[])
        second = AnswerChecks(citations_valid=True, numbers_grounded=True, ungrounded_numbers=[])

        first.project_name_numbers.append("7351")
        first.scale_unit_numbers.append("1000")

        dumped = second.model_dump()
        assert dumped["project_name_numbers"] == []
        assert dumped["expert_name_numbers"] == []
        assert dumped["scale_unit_numbers"] == []

    def test_the_unknown_citations_default_to_empty_and_are_not_shared(self):
        """
        GIVEN checks built with the three original fields
        WHEN they are read and dumped
        THEN the list of unknown citations is empty, own to each check, and in the dump
        """
        first = AnswerChecks(citations_valid=True, numbers_grounded=True, ungrounded_numbers=[])
        second = AnswerChecks(citations_valid=True, numbers_grounded=True, ungrounded_numbers=[])

        first.unknown_citations.append("[9]")

        assert second.model_dump()["unknown_citations"] == []


class TestTurnTiming:
    """A turn's timing says how long it took, and when the first token came."""

    def test_the_non_streamed_turn_has_no_first_token_time(self):
        """
        GIVEN a timing with no first-token time
        WHEN it is built
        THEN ttft_ms is None and total_ms is kept
        """
        timing = TurnTiming(ttft_ms=None, total_ms=1234)

        assert timing.ttft_ms is None
        assert timing.total_ms == 1234


class TestAssistantConfigResponse:
    """The config response names where each model role runs, and only local or api."""

    @pytest.mark.parametrize("field", ["answer_provider", "query_provider", "embedding_provider"])
    def test_rejects_a_provider_other_than_local_or_api(self, field):
        """
        GIVEN a config response whose one provider is neither local nor api
        WHEN it is built
        THEN it is refused, naming the field
        """
        # GIVEN
        fields = {
            "enabled": True,
            "model": "m",
            "mode": "workflow",
            "collection": "c",
            "answer_provider": "local",
            "query_provider": "local",
            "embedding_provider": "local",
            field: "cloud",
        }

        # WHEN/THEN
        with pytest.raises(ValidationError, match=field):
            AssistantConfigResponse(**fields)

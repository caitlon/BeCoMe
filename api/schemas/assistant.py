"""Assistant feature request/response schemas."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from api.assistant.rag.corpus import Layer
from api.utils.invisible import strip_invisible

# Hard ceilings on what one request may carry. Kept equal to
# Settings.assistant_max_message_chars and to twice Settings.assistant_max_history_turns
# (one user and one assistant entry per exchange), which the chat service applies as
# limits that can only lower these; a test pins both, so the numbers cannot drift apart
# silently. A history entry has a higher cap than a new message: it may be an assistant
# reply the tab replays, and one longer than the user is allowed to type must not turn
# the next request into a 422.
MAX_MESSAGE_CHARS = 4000
MAX_HISTORY_ENTRIES = 20
MAX_HISTORY_CONTENT_CHARS = 8000


class AssistantConfigResponse(BaseModel):
    """Which model, mode, and document collection currently serve the assistant.

    The three providers say where each model role runs, ``local`` or ``api``. The
    response never carries a key or a URL.
    """

    enabled: bool
    model: str
    mode: str
    collection: str
    answer_provider: Literal["local", "api"]
    query_provider: Literal["local", "api"]
    embedding_provider: Literal["local", "api"]


class ChatTurn(BaseModel):
    """One turn of chat history, as the browser tab replays it with every request.

    Only the two conversational roles are accepted: a client-supplied ``system`` or
    ``tool`` entry would be an instruction channel the server never offered.
    """

    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(max_length=MAX_HISTORY_CONTENT_CHARS)

    @field_validator("content", mode="after")
    @classmethod
    def _strip_invisible_content(cls, value: str) -> str:
        """Remove the characters that render as nothing from the entry.

        The length limit has already been applied to the raw text. An entry made only of
        invisible characters is accepted and becomes the empty string.

        :param value: The submitted content.
        :return: The content without invisible characters.
        """
        return strip_invisible(value)


class AssistantChatRequest(BaseModel):
    """A chat turn, with the recent history the tab is holding."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    history: list[ChatTurn] = Field(default_factory=list, max_length=MAX_HISTORY_ENTRIES)
    project_id: UUID | None = None
    locale: Literal["en", "cs"] = "en"

    @field_validator("message", mode="after")
    @classmethod
    def _reject_blank_message(cls, value: str) -> str:
        """Remove the characters that render as nothing, and refuse a message left blank.

        The length limits have already been applied to the raw text. A message of nothing
        but whitespace or invisible characters is refused.

        :param value: The submitted message.
        :return: The message without invisible characters.
        :raises ValueError: If nothing but whitespace is left.
        """
        value = strip_invisible(value)
        if not value.strip():
            raise ValueError("message must not be blank")
        return value


class SourceRef(BaseModel):
    """One documentation passage the answer may cite as ``[n]``.

    ``snippet`` is the first words of the passage, plain text, at most 240 characters.
    ``url`` is None or an ``https://`` address: the browser renders it as a link.
    """

    n: int
    title: str
    section: str
    snippet: str
    url: str | None
    layer: Layer

    @field_validator("url")
    @classmethod
    def _require_https(cls, value: str | None) -> str | None:
        """Refuse any url that is not an ``https://`` address, returning None unchanged.

        The index is ours, so this is defence in depth against a ``javascript:`` or
        ``data:`` address reaching a link in the browser.

        :param value: The source url, if any.
        :return: The same value, untouched.
        :raises ValueError: If the url does not start with ``https://``.
        """
        if value is not None and not value.startswith("https://"):
            raise ValueError("url must start with https://")
        return value


class AnswerChecks(BaseModel):
    """Post-generation grounding checks run on the answer before it is returned.

    ``ungrounded_numbers`` are the numbers no source supports, and ``numbers_grounded`` is
    true when there are none. The numbers that appear only inside the verbatim name of a
    project (``project_name_numbers``), the verbatim name of an expert
    (``expert_name_numbers``) or the verbatim scale unit of a project
    (``scale_unit_numbers``) are not in that list: they come from a name or a unit, not from
    the data, and the client shows them on a line of their own. A number is listed in one of
    these lists only when a text of that kind that the answer repeats holds it. The four lists
    share no number.

    ``unknown_citations`` are the citations that name a source the answer does not have, each as
    written, such as ``[1, 9]``, once. It is filled when ``citations_valid`` is false, so that the
    client can say which bracket the warning means: the panel draws a marker only for a plain
    ``[n]``.
    """

    citations_valid: bool
    numbers_grounded: bool
    ungrounded_numbers: list[str]
    project_name_numbers: list[str] = Field(default_factory=list)
    expert_name_numbers: list[str] = Field(default_factory=list)
    scale_unit_numbers: list[str] = Field(default_factory=list)
    unknown_citations: list[str] = Field(default_factory=list)


class TurnUsage(BaseModel):
    """The tokens the answer model used in one chat turn, summed over its replies.

    ``complete`` is false when a reply reported no usage: its tokens are then missing from
    the sums, though it is still counted in ``llm_calls``.
    """

    model_config = ConfigDict(frozen=True)

    input_tokens: int
    output_tokens: int
    total_tokens: int
    llm_calls: int
    complete: bool


class TurnTiming(BaseModel):
    """How long one chat turn took, in milliseconds.

    ``ttft_ms`` is the time from the start of the answer model's call to its first piece
    of answer text, known only for a streamed turn; it is None for a turn answered in one
    piece. ``total_ms`` is the whole turn, retrieval included.
    """

    model_config = ConfigDict(frozen=True)

    ttft_ms: int | None
    total_ms: int


class AssistantChatResponse(BaseModel):
    """The assistant's answer to one chat turn.

    ``digital_source_type`` is the machine-readable mark that an AI wrote the answer: the
    ``trainedAlgorithmicMedia`` term of the IPTC Digital Source Type vocabulary, as its URI.
    """

    answer: str
    sources: list[SourceRef]
    tools_used: list[str]
    checks: AnswerChecks
    usage: TurnUsage
    timing: TurnTiming
    digital_source_type: Literal[
        "http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"
    ] = "http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"

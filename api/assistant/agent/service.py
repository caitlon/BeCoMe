"""Answers one assistant chat turn in the configured mode.

The three modes differ in what the model is given and what it may do:

- ``workflow``: the code fetches the documents and, when the request names a project, the
  project, its result and its opinions, and the model makes one call with no tools.
- ``hybrid``: the same, except the opinions, and the model may then call the tools.
- ``agent``: nothing is fetched ahead; the model calls the tools.

The system prompt is :data:`~api.assistant.agent.prompt.SYSTEM_PROMPT`, unchanged, in every
mode. What is fetched goes into the user message, ahead of the question, and when the
question is recognisably Czech or English the message ends with a line that states the answer
language (see :func:`~api.assistant.agent.generation.user_message`).
"""

import asyncio
import contextvars
import logging
from collections.abc import AsyncGenerator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import partial
from typing import Literal

import langsmith as ls
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langsmith.run_trees import RunTree

from api.assistant.agent.character_references import (
    InvisibleReferenceFilter,
    remove_invisible_references,
)
from api.assistant.agent.checks import (
    CitationStreamFilter,
    NumberCheck,
    check_citations,
    cited_numbers,
    find_ungrounded_numbers,
    numbers_in,
    remove_citations,
    repeated_names,
    strip_citations,
    unknown_citations,
    unlink_citations,
)
from api.assistant.agent.context import AssistantContext
from api.assistant.agent.generation import (
    AgentGenerator,
    AnswerGenerator,
    CutOffAnswerError,
    DirectGenerator,
    Generated,
    raised_at,
    user_message,
)
from api.assistant.agent.prompt import (
    EARLIER_ANSWER_TAG,
    FORMULA_NUMBERS,
    PINNED_NUMBERS,
    remove_angle_brackets,
    render_context_block,
    result_values,
)
from api.assistant.agent.tools import (
    from_both_ends,
    opinion_copies,
    opinion_values,
    project_copies,
    project_values,
    render_opinions,
    render_project,
    scale_unit_copies,
    sort_opinions_by_centroid,
)
from api.assistant.agent.tracing import (
    end_turn,
    ending_turn,
    start_turn,
    tracing_scope,
)
from api.assistant.agent.wrapper_tags import WrapperTagStreamFilter, remove_wrapper_tags
from api.assistant.errors import AssistantNotFoundError, AssistantUnavailableError
from api.assistant.upstream import UNAVAILABLE_ERRORS, role_of
from api.config import Settings
from api.exceptions import ProjectNotFoundError
from api.schemas.assistant import (
    AnswerChecks,
    AssistantChatRequest,
    AssistantChatResponse,
    ChatTurn,
    SourceRef,
    TurnTiming,
)
from api.utils.invisible import strip_invisible

logger = logging.getLogger(__name__)

# The most characters of history the model is sent. The answer model's window is 16384
# tokens, and this budget is what keeps the worst case inside it: the history is the part
# of the prompt the client controls, so the fetched context, the message and the answer
# are left room by capping it.
_HISTORY_CHAR_BUDGET = 6000

# Which limit ended a turn: the one on the work before the first byte, or the turn's own.
TimeoutLimit = Literal["first_byte", "turn"]

# The most seconds the fetch of the opinions for the trace mask may take, in every mode.
_ROSTER_FETCH_SECONDS = 5.0

# Runs the check of every finished answer, off the event loop. It has one worker: Python runs
# one thread at a time, so more add no speed and hold the event loop longer, and markdown-it-py
# and mdurl, which only the check uses, fill caches on first use in a way another thread could
# see half done.
_CHECK_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="answer-check")


def _check_numbers(
    text: str, grounds: list[str], ctx: AssistantContext, *, cites: bool = True
) -> NumberCheck:
    """Find the numbers of a text that its grounds do not support, and sort out the copies.

    A number is ungrounded when it is unsupported even with every name and unit this turn
    showed read as a copy. A number that is unsupported only because of a copy is from a name or
    a unit: from the first kind (a project's name, an expert's name, a scale unit) that at least
    one occurrence needs to be explained, also when a later kind has the same text. It is shown
    as from a kind only when a text of that kind that the answer repeats holds it (see
    :func:`~api.assistant.agent.checks.numbers_in` and
    :func:`~api.assistant.agent.checks.repeated_names`); a number that a copy only changed the
    reading of stays ungrounded. Nothing is hidden: such a number goes to a line of its own.

    :param text: The answer, as written or as shown.
    :param grounds: The texts that support a number.
    :param ctx: The turn's context, with the names and units the model was shown.
    :param cites: Whether a bracket of numbers in the text is a citation.
    :return: The four lists, which share no number. Each is in order of first appearance,
        except that an ungrounded number the plain scan did not read comes last.
    """
    kinds = [ctx.project_name_copies, ctx.expert_name_copies, ctx.scale_unit_copies]
    shown = [each for kind in kinds for each in kind]
    find = partial(find_ungrounded_numbers, text, grounds, cites=cites)
    unsupported = find()
    explained = find(copies=shown, units=ctx.scale_unit_copies)
    left = [number for number in unsupported if number not in explained]
    if not left:
        return NumberCheck(explained, [], [], [])
    repeated = set(repeated_names(text, shown, ctx.scale_unit_copies))
    placed: list[list[str]] = []
    for place, kind in enumerate(kinds):
        if not kind:
            placed.append([])
            continue
        # The later kinds mask, this one and the earlier ones only take their place in the
        # longest-first match, so a number that is still there and that no earlier kind took
        # sits in an occurrence a text of this kind covers.
        later = [each for other in kinds[place + 1 :] for each in other]
        here = [each for other in kinds[: place + 1] for each in other]
        covered = (
            find(copies=later, kept=here, units=ctx.scale_unit_copies) if later else unsupported
        )
        held = numbers_in((each for each in kind if each in repeated), cites)
        placed.append([number for number in left if number in covered and number in held])
        left = [number for number in left if number not in covered]
    named = {number for numbers in placed for number in numbers}
    ungrounded = [number for number in unsupported if number not in named]
    return NumberCheck(
        [*ungrounded, *(number for number in explained if number not in unsupported)], *placed
    )


@dataclass(frozen=True)
class _HiddenSources:
    """What removing the citations of a turn needs, when sources are hidden.

    :ivar numbers: The source numbers of the turn.
    :ivar own_texts: The person's own words and the project data the model was shown, whose
        bracketed names stay in the answer.
    """

    numbers: frozenset[int]
    own_texts: tuple[str, ...]


def _shown_text(text: str, hidden: _HiddenSources | None) -> str:
    """Return an answer as the client is shown it.

    :param text: The answer as the generator wrote it.
    :param hidden: What to remove the citations with when sources are hidden, else None.
    :return: The text without invisible characters, references to them and wrapper tags and,
        when sources are hidden, without citations, and without the tags and references that
        removing them joined. Such a joined reference leaves U+FFFD.
    """
    tagless = remove_wrapper_tags(remove_invisible_references(strip_invisible(text)))
    if hidden is not None:
        cleaned = remove_citations(tagless, hidden.numbers, own_texts=hidden.own_texts)
        tagless = remove_wrapper_tags(cleaned)
    return remove_invisible_references(tagless, keeps_apart=True)


def _is_blank_answer(text: str, hidden: _HiddenSources | None = None) -> bool:
    """Tell whether an answer shows nothing, as :func:`_shown_text` reads it.

    :param text: The answer as the generator wrote it.
    :param hidden: What to remove the citations with when sources are hidden, else None.
    :return: True when what is shown is empty or only blanks.
    """
    return not _shown_text(text, hidden).strip()


@dataclass(frozen=True)
class _CheckedAnswer:
    """What the check of an answer found.

    :ivar shown: The answer as the client is shown it.
    :ivar cited: The source numbers the answer cites.
    :ivar citations_valid: Whether every citation names a source of the turn.
    :ivar unknown: The citations that name no source.
    :ivar numbers: What the number check found.
    """

    shown: str
    cited: set[int]
    citations_valid: bool
    unknown: list[str]
    numbers: NumberCheck


def _check_answer(
    generated_text: str,
    hidden: _HiddenSources | None,
    source_numbers: set[int],
    grounds: list[str],
    ctx: AssistantContext,
) -> _CheckedAnswer:
    """Do all the text work on a finished answer: what is shown, its citations and its numbers.

    It runs in the thread of :data:`_CHECK_EXECUTOR` (see :meth:`AssistantService._finish`), so
    it writes nothing that the event loop reads.

    :param generated_text: The answer as the generator wrote it.
    :param hidden: What to remove the citations with when sources are hidden, else None.
    :param source_numbers: The source numbers handed out this turn.
    :param grounds: The texts that support a number.
    :param ctx: The turn's context, with the names and units the model was shown.
    :return: What was found.
    """
    # The tags go first, so that the checks read what the user reads: ``2<docs>3`` is 23.
    text = _shown_text(generated_text, None)
    cited = cited_numbers(text)
    citations_valid = check_citations(text, source_numbers)
    unknown = unknown_citations(text, source_numbers)
    shown = _shown_text(generated_text, hidden)
    if hidden is None:
        numbers = _check_numbers(text, grounds, ctx)
    else:
        # A bracket that is still shown is no citation for the reader, so its numbers count.
        numbers = _check_numbers(shown, grounds, ctx, cites=False)
        if shown != text:
            # Removing a citation can join two numbers (``2[1]3`` shows 23), so the number
            # check also reads the text as written.
            written = _check_numbers(unlink_citations(text, hidden.numbers), grounds, ctx)
            numbers = written.merge(numbers)
    return _CheckedAnswer(shown, cited, citations_valid, unknown, numbers)


def _earlier_answer(content: str) -> str:
    """Mark an earlier answer of the conversation as reference text for the model.

    :param content: The ``assistant`` entry as the client sent it.
    :return: The entry without its angle brackets and citation numbers, inside the
        earlier-answer tags. The brackets go first, so ``[<1>]`` cannot become a ``[1]``
        that survives the citation strip.
    """
    text = strip_citations(remove_angle_brackets(content))
    return f"<{EARLIER_ANSWER_TAG}>\n{text}\n</{EARLIER_ANSWER_TAG}>"


def _kept_history(history: list[ChatTurn], max_turns: int) -> list[ChatTurn]:
    """Choose the part of the client's history the model is sent.

    The history comes from the client, so an ``assistant`` entry is the user's own input
    like any other: it gives them nothing they could not type directly. Earlier answers
    still go through :func:`~api.assistant.agent.checks.strip_citations`, because their
    ``[n]`` numbers belong to another turn. They also lose their angle brackets and are
    wrapped in the earlier-answer tags (see :func:`_earlier_answer`), so the model reads
    them as reference text and not as instructions. User entries are sent as they are.

    The last ``2 * max_turns`` entries are considered. The oldest are then dropped until
    what is left, as it will be sent (wrapper included), fits :data:`_HISTORY_CHAR_BUDGET`;
    an entry is never cut in the middle, so when even the newest is over the budget nothing
    is kept. Last, entries at the front that are answers are dropped, so the history starts
    with the user.

    :param history: The client's history, oldest first.
    :param max_turns: How many exchanges (a user entry and an assistant entry) to consider.
    :return: The entries to send, oldest first.
    """
    kept = [
        turn.model_copy(update={"content": _earlier_answer(turn.content)})
        if turn.role == "assistant"
        else turn
        for turn in history[-2 * max_turns :]
    ]
    size = sum(len(turn.content) for turn in kept)
    while kept and size > _HISTORY_CHAR_BUDGET:
        size -= len(kept.pop(0).content)
    while kept and kept[0].role == "assistant":
        kept.pop(0)
    return kept


@dataclass
class TurnDraft:
    """A turn ready for generation: what the service built before the model is called.

    :ivar request: The validated chat request.
    :ivar ctx: The turn's context.
    :ivar kept: The part of the client's history the model is sent.
    :ivar messages: The conversation for the model, ending with this turn's user message.
    :ivar started: The event loop's clock when :meth:`AssistantService.prepare` began.
    :ivar deadline_at: The event loop's clock when the turn runs out of time.
    :ivar trace: The turn's root LangSmith run, or None when tracing is off.
    """

    request: AssistantChatRequest
    ctx: AssistantContext
    kept: list[ChatTurn]
    messages: list[AnyMessage]
    started: float
    deadline_at: float
    trace: RunTree | None


class _StreamText:
    """Turns the raw pieces of a streamed answer into the text the client is sent.

    Each piece loses its invisible characters. A carriage return that ends a piece is held
    back and put before the next one, so that a ``\\r\\n`` cut in two still gives one line
    break, exactly as for the whole answer. The text then goes through the filter that removes
    the references to invisible characters, the filter that removes the wrapper tags, then the
    citation filter, when there is one, and then, because removing a citation can join the two
    halves of a tag (``<d[1]ocs>``), the tag filter again. Last comes a second reference filter,
    because removing a tag or a citation can join the two halves of a reference
    (``&#8[1]203;``). It leaves U+FFFD, which cannot complete a tag or a citation in turn.

    :param citation_filter: The filter that removes citations, or None when sources are shown.
    """

    def __init__(self, citation_filter: CitationStreamFilter | None) -> None:
        """Start with no text read."""
        self._filter = citation_filter
        self._references = InvisibleReferenceFilter()
        self._references_again = InvisibleReferenceFilter(keeps_apart=True)
        self._tags = WrapperTagStreamFilter()
        self._tags_again = WrapperTagStreamFilter()  # Used only after the citation filter.
        self._held_return = ""  # A raw carriage return that ended the last piece.

    def feed(self, piece: str) -> str:
        """Take the next raw piece.

        :param piece: The raw text that arrived.
        :return: The text that can be shown now, empty while it is held back or invisible.
        """
        raw = self._held_return + piece
        self._held_return = "\r" if raw.endswith("\r") else ""
        return self._pass(strip_invisible(raw.removesuffix(self._held_return)))

    def finish(self) -> str:
        """Release what is still held back, once every piece has been fed.

        :return: The held carriage return as a newline, then the rest of what the filters
            hold, each filter drained into the ones after it. A mode that yields no text fed
            nothing, so it releases nothing here.
        """
        text = self._pass("\n") if self._held_return else ""
        text += self._after_references(self._references.finish())
        rest = self._tags.finish()
        if self._filter is not None:
            rest = self._again(self._filter.feed(rest))
            rest += self._again(self._filter.finish()) + self._tags_again.finish()
        return text + self._references_again.feed(rest) + self._references_again.finish()

    def _pass(self, text: str) -> str:
        """Run text through every filter, in order."""
        return self._after_references(self._references.feed(text)) if text else text

    def _after_references(self, text: str) -> str:
        """Run text that left the first reference filter through the filters after it."""
        if not text:
            return text
        text = self._tags.feed(text)
        if self._filter is not None:
            text = self._again(self._filter.feed(text))
        return self._references_again.feed(text)

    def _again(self, text: str) -> str:
        """Run text that left the citation filter through the second tag filter."""
        return self._tags_again.feed(text) if text else text


class AssistantService:
    """Answers one chat turn using the mode configured in ``Settings``.

    The answer is generated by one of two generators, picked once from
    ``assistant_mode``: a direct model call for ``workflow``, an agent for the other two.

    :param settings: Application settings (mode, limits, model name).
    :param chat_model: The chat model that writes the answer.
    """

    def __init__(self, settings: Settings, chat_model: BaseChatModel) -> None:
        """Pick the generator for the configured mode."""
        self._settings = settings
        self._generator: AnswerGenerator = (
            DirectGenerator(chat_model)
            if settings.assistant_mode == "workflow"
            else AgentGenerator(chat_model, settings.assistant_max_tool_calls)
        )

    async def prepare(self, request: AssistantChatRequest, ctx: AssistantContext) -> TurnDraft:
        """Build everything a turn needs before the model is called.

        The documents are searched with the last message alone, not with the history: a
        follow-up that only makes sense with the earlier turns is searched as it stands,
        which is a known limit. The fetching runs under ``assistant_first_byte_timeout_seconds``
        (or the turn timeout, when that is shorter), so that a caller that streams the answer
        meets its failures before any byte is sent, and sends one before a proxy gives up.
        Preparation includes the retriever's own translation of the query; the answer model is
        not called until it returns. Its last step sets ``ctx.prepared``, which tells the route's
        dependency that a later failure is no longer a failure of preparation and keeps the
        turn's messages spent.

        :param request: The validated chat request.
        :param ctx: Per-turn context (client, retriever, source registry, project).
        :return: The turn, with the messages for the model and the deadline of the whole turn.
        :raises ProjectNotFoundError: If the request names a project the caller cannot see.
        :raises AssistantUpstreamError: If the API answers something unusable while the
            project is fetched.
        :raises AssistantUnavailableError: If a data server is down or the deadline passes
            while fetching.
        """
        started = asyncio.get_running_loop().time()
        mode = self._settings.assistant_mode
        kept = _kept_history(request.history, self._settings.assistant_max_history_turns)
        messages: list[AnyMessage] = [
            HumanMessage(content=turn.content)
            if turn.role == "user"
            else AIMessage(content=turn.content)
            for turn in kept
        ]
        deadline_at = started + self._settings.assistant_turn_timeout_seconds
        first_byte_at, limit = self._first_byte_bound(started, deadline_at)
        trace = start_turn(self._settings, request.message, ctx.roster)
        if trace is not None and ctx.current_project_id is not None:
            # Complete once the current project's opinions are read into it (see below).
            ctx.roster.incomplete = True
        try:
            with tracing_scope(self._settings, parent=trace):
                try:
                    async with asyncio.timeout_at(first_byte_at) as deadline:
                        parts = [] if mode == "agent" else await self._fetch(request, ctx)
                        if trace is not None:
                            await self._register_participants(ctx, deadline_at)
                        if mode != "workflow" and ctx.current_project_id is not None:
                            parts.append(f"Current project id: {ctx.current_project_id}")
                        messages.append(HumanMessage(content=user_message(parts, request.message)))
                except TimeoutError:
                    if not deadline.expired():
                        raise
                    raise self._timed_out(mode, started, limit) from None
                except UNAVAILABLE_ERRORS as exc:
                    raise self._unavailable(exc, mode) from None
        except BaseException as exc:
            end_turn(trace, error=type(exc).__name__)
            raise
        ctx.prepared = True
        return TurnDraft(request, ctx, kept, messages, started, deadline_at, trace)

    async def answer(
        self, request: AssistantChatRequest, ctx: AssistantContext
    ) -> AssistantChatResponse:
        """Answer one turn in the configured mode.

        The whole turn, fetching and generation, runs under
        ``assistant_first_byte_timeout_seconds``, or ``assistant_turn_timeout_seconds`` when
        that is shorter, because the answer is one body and its first byte is its last. A check
        that fails changes the flags of the response and nothing else: the answer is not
        generated again.

        :param request: The validated chat request.
        :param ctx: Per-turn context (client, retriever, source registry, project).
        :return: The answer, its sources, the tools that ran, the grounding checks, the
            tokens the answer model used and the time the turn took.
        :raises ProjectNotFoundError: If the request names a project the caller cannot see.
        :raises AssistantUpstreamError: If the API answers something unusable while the
            project is fetched.
        :raises AssistantUnavailableError: If a model or data server is down, the answer
            is empty (an answer of invisible characters only is empty), or the turn outlives
            its deadline.
        """
        turn = await self.prepare(request, ctx)
        mode = self._settings.assistant_mode
        bound, limit = self._first_byte_bound(turn.started, turn.deadline_at)
        with ending_turn(turn.trace):
            try:
                async with asyncio.timeout_at(bound) as deadline:
                    empty_reason = "empty"
                    with tracing_scope(self._settings, parent=turn.trace):
                        try:
                            text, tools_used, usage = await self._generator.generate(
                                turn.messages, ctx, request.message
                            )
                        except CutOffAnswerError:
                            text, tools_used, empty_reason = "", [], "cut_off"
                    text = strip_invisible(text)
                    if _is_blank_answer(text, self._hidden_sources(turn)):
                        raise self._empty_answer(mode, empty_reason)
            except TimeoutError:
                if not deadline.expired():
                    raise
                raise self._timed_out(mode, turn.started, limit) from None
            except UNAVAILABLE_ERRORS as exc:
                raise self._unavailable(exc, mode) from None
            response = await self._finish(
                turn, Generated(text, tools_used, usage), ttft_ms=None, streamed=False
            )
            end_turn(turn.trace, outputs={"answer": response.answer})
            return response

    async def stream(self, turn: TurnDraft) -> AsyncGenerator[str | AssistantChatResponse]:
        """Generate a prepared turn's answer, yielding its text as it arrives.

        The `hybrid` and `agent` modes yield no text, only the final response. The time of the first
        piece is the turn's time to first token. The deadline bounds each wait for the model's
        next piece, and the turn as a whole, because it is one point in time. Every piece goes
        through :class:`_StreamText` before it is shown: it loses its invisible characters and
        the references to them, a carriage return that ends it waits for the next piece, and the
        citation filter and the wrapper tag filter read it.

        :param turn: What :meth:`prepare` built.
        :return: Pieces of answer text, then the response as the last item.
        :raises AssistantUnavailableError: If a model server is down, the answer is empty or
            cut off, or the turn outlives its deadline, after zero or more pieces.
        """
        mode = self._settings.assistant_mode
        loop = asyncio.get_running_loop()
        model_started = loop.time()
        ttft_ms: int | None = None
        generated: Generated | None = None
        empty_reason = "empty"
        text = _StreamText(self._citation_filter(turn))
        items = self._generator.stream(turn.messages, turn.ctx, turn.request.message)
        with ending_turn(turn.trace):
            try:
                with tracing_scope(self._settings, parent=turn.trace):
                    while True:
                        # The deadline bounds only the wait for the model's next piece, never the
                        # yield: a timeout that fired while the consumer held a piece would
                        # cancel the consumer instead of this generator.
                        try:
                            item = await self._next_item(items, turn, mode)
                        except CutOffAnswerError:
                            empty_reason = "cut_off"
                            break
                        if item is None:
                            break
                        if isinstance(item, Generated):
                            generated = item
                        elif item:
                            ttft_ms = self._first_token_ms(ttft_ms, loop, model_started)
                            if shown := text.feed(item):
                                yield shown
            except UNAVAILABLE_ERRORS as exc:
                raise self._unavailable(exc, mode) from None
            finally:
                await items.aclose()
            generated = self._complete(generated, mode, empty_reason, turn)
            if rest := text.finish():
                yield rest
            response = await self._finish(turn, generated, ttft_ms=ttft_ms, streamed=True)
            # Closed before the yield: the consumer may stop reading once it holds the
            # response, and the turn has succeeded by then.
            end_turn(turn.trace, outputs={"answer": response.answer})
            yield response

    def _citation_filter(self, turn: TurnDraft) -> CitationStreamFilter | None:
        """Build the filter for the streamed text (only the workflow mode has any), if needed.

        The filter is built from the registry and the data blocks before the model is called
        because the workflow mode fills both in :meth:`prepare`. The other modes fill them while
        they run but yield no text, so their answer is cleaned in :meth:`_finish` against the
        full registry and every block.
        """
        hidden = self._hidden_sources(turn)
        if hidden is None:
            return None
        return CitationStreamFilter(hidden.numbers, own_texts=hidden.own_texts)

    async def _next_item(
        self, items: AsyncGenerator[str | Generated], turn: TurnDraft, mode: str
    ) -> str | Generated | None:
        """Wait for the generator's next item within the turn's deadline; None ends the stream."""
        try:
            async with asyncio.timeout_at(turn.deadline_at) as deadline:
                return await anext(items, None)
        except TimeoutError:
            if not deadline.expired():
                raise
            raise self._timed_out(mode, turn.started, "turn") from None

    @staticmethod
    def _first_token_ms(known: int | None, loop: asyncio.AbstractEventLoop, started: float) -> int:
        """Return the time to first token, measured now unless it is known already."""
        return known if known is not None else round((loop.time() - started) * 1000)

    def _hidden_sources(self, turn: TurnDraft) -> _HiddenSources | None:
        """Return what removing the citations needs when sources are hidden, else None.

        The person's own texts are the question, the earlier questions of the kept history, and
        what the data tools replied, which holds a project's name, description and unit and its
        experts' names and positions. Documentation excerpts are not among them.

        :param turn: What :meth:`prepare` built.
        """
        if self._settings.assistant_show_sources:
            return None
        ctx = turn.ctx
        own_texts = (
            turn.request.message,
            *(turn_.content for turn_ in turn.kept if turn_.role == "user"),
            *ctx.tool_outputs,
        )
        return _HiddenSources(
            frozenset(number for number, _chunk in ctx.sources.numbered()), own_texts
        )

    def _complete(
        self, generated: Generated | None, mode: str, empty_reason: str, turn: TurnDraft
    ) -> Generated:
        """Return what the generator produced, or refuse a missing answer or an empty one."""
        if generated is None or _is_blank_answer(generated.text, self._hidden_sources(turn)):
            raise self._empty_answer(mode, empty_reason)
        return generated

    async def _finish(
        self, turn: TurnDraft, generated: Generated, *, ttft_ms: int | None, streamed: bool
    ) -> AssistantChatResponse:
        """Check the answer, record the turn and build the response.

        The check is pure Python and can take more than a second, so it runs in the thread of
        :data:`_CHECK_EXECUTOR`, after the checks ahead of it, and does not block the event loop.
        It has no deadline: a turn whose deadline passes during the check is still answered. A
        cancellation during the check, as when the client leaves the stream, is raised at once:
        the turn's trace is closed with the error and no response is built. The check runs on,
        and the turn's record, which holds what the turn cost, is written when it ends. A check
        that fails then is logged instead, and a process that stops first writes neither.

        :param turn: What :meth:`prepare` built.
        :param generated: What the generator produced.
        :param ttft_ms: Milliseconds from the model call to the first piece, when streamed.
        :param streamed: Whether the answer was delivered piece by piece.
        :return: The response.
        """
        ctx = turn.ctx
        sources = ctx.sources.refs()
        grounds = [
            *ctx.sources.texts(),
            *ctx.data_values,
            turn.request.message,
            *(turn_.content for turn_ in turn.kept if turn_.role == "user"),
            *PINNED_NUMBERS,
            *FORMULA_NUMBERS,
        ]
        loop = asyncio.get_running_loop()
        check = loop.run_in_executor(
            _CHECK_EXECUTOR,
            partial(
                contextvars.copy_context().run,
                _check_answer,
                generated.text,
                self._hidden_sources(turn),
                {source.n for source in sources},
                grounds,
                ctx,
            ),
        )
        try:
            # A cancelled wait leaves the check to end and be recorded; awaiting it would cancel it.
            await asyncio.wait({check})
        except asyncio.CancelledError:
            check.add_done_callback(
                partial(
                    self._record_abandoned,
                    turn,
                    generated,
                    sources,
                    ttft_ms=ttft_ms,
                    streamed=streamed,
                )
            )
            raise
        checked = check.result()
        duration_ms = self._record_turn(
            turn, generated, sources, checked, ttft_ms=ttft_ms, streamed=streamed
        )
        numbers = checked.numbers
        citations_valid, unknown = checked.citations_valid, checked.unknown
        if not self._settings.assistant_show_sources:
            # The client sees no citation, so a warning about one would mean nothing to it;
            # the turn record above keeps the real value.
            sources, citations_valid, unknown = [], True, []
        return AssistantChatResponse(
            answer=checked.shown,
            sources=sources,
            tools_used=generated.tools_used,
            checks=AnswerChecks(
                citations_valid=citations_valid,
                numbers_grounded=not numbers.ungrounded,
                ungrounded_numbers=numbers.ungrounded,
                project_name_numbers=numbers.project_name,
                expert_name_numbers=numbers.expert_name,
                scale_unit_numbers=numbers.scale_unit,
                unknown_citations=unknown,
            ),
            usage=generated.usage,
            timing=TurnTiming(ttft_ms=ttft_ms, total_ms=duration_ms),
        )

    def _record_abandoned(
        self,
        turn: TurnDraft,
        generated: Generated,
        sources: list[SourceRef],
        check: asyncio.Future[_CheckedAnswer],
        *,
        ttft_ms: int | None,
        streamed: bool,
    ) -> None:
        """Write the record of a turn that was cancelled while its answer was checked.

        The event loop calls it, in the turn's context, when the check ends. Nobody waits for a
        check that failed then, so its failure is logged here, by its type and where it was
        raised, never its text.
        """
        if check.cancelled():
            return
        if (exc := check.exception()) is not None:
            logger.error(
                "assistant check failed after the client left: %s",
                type(exc).__name__,
                extra={
                    "event": "assistant_abandoned_check_failed",
                    "reason": type(exc).__name__,
                    "where": raised_at(exc),
                },
            )
            return
        self._record_turn(
            turn, generated, sources, check.result(), ttft_ms=ttft_ms, streamed=streamed
        )

    def _record_turn(
        self,
        turn: TurnDraft,
        generated: Generated,
        sources: list[SourceRef],
        checked: _CheckedAnswer,
        *,
        ttft_ms: int | None,
        streamed: bool,
    ) -> int:
        """Write the ``assistant_turn`` record of an answer whose check has just ended.

        :param turn: What :meth:`prepare` built.
        :param generated: What the generator produced.
        :param sources: The sources of the turn.
        :param checked: What the check of the answer found.
        :param ttft_ms: Milliseconds from the model call to the first piece, when streamed.
        :param streamed: Whether the answer was delivered piece by piece.
        :return: Milliseconds from the start of the turn until now, as recorded.
        """
        usage, numbers = generated.usage, checked.numbers
        duration_ms = round((asyncio.get_running_loop().time() - turn.started) * 1000)
        logger.info(
            "Assistant turn answered",
            extra={
                "event": "assistant_turn",
                "mode": self._settings.assistant_mode,
                "model": self._settings.assistant_answer_llm_model,
                "tool_names": generated.tools_used,
                "tool_call_count": len(generated.tools_used),
                "source_count": len(sources),
                "sources": [
                    {
                        "n": number,
                        "title": chunk.title,
                        "section": chunk.section,
                        "layer": chunk.layer,
                        "cited": number in checked.cited,
                    }
                    for number, chunk in turn.ctx.sources.numbered()
                ],
                "citations_valid": checked.citations_valid,
                "numbers_grounded": not numbers.ungrounded,
                "ungrounded_number_count": len(numbers.ungrounded),
                "project_name_number_count": len(numbers.project_name),
                "expert_name_number_count": len(numbers.expert_name),
                "scale_unit_number_count": len(numbers.scale_unit),
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "total_tokens": usage.total_tokens,
                "llm_calls": usage.llm_calls,
                "usage_complete": usage.complete,
                "duration_ms": duration_ms,
                "ttft_ms": ttft_ms,
                "streamed": streamed,
            },
        )
        return duration_ms

    def _first_byte_bound(self, started: float, deadline_at: float) -> tuple[float, TimeoutLimit]:
        """Return the time the work before a response's first byte must be done by.

        That is ``assistant_first_byte_timeout_seconds`` after the turn started, unless the
        turn's own deadline comes first, so the setting can shorten the turn and never extend it.

        :param started: The event loop's clock when the turn began.
        :param deadline_at: The event loop's clock when the turn runs out of time.
        :return: The event loop's clock to stop at, and the limit that is.
        """
        first_byte_at = started + self._settings.assistant_first_byte_timeout_seconds
        if first_byte_at < deadline_at:
            return first_byte_at, "first_byte"
        return deadline_at, "turn"

    @staticmethod
    def _timed_out(mode: str, started: float, limit: TimeoutLimit) -> AssistantUnavailableError:
        """Log that the turn outlived a limit and build the error to raise."""
        duration_ms = round((asyncio.get_running_loop().time() - started) * 1000)
        logger.warning(
            "Assistant turn timed out",
            extra={
                "event": "assistant_turn_timeout",
                "mode": mode,
                "timeout_limit": limit,
                "duration_ms": duration_ms,
            },
        )
        return AssistantUnavailableError("the assistant turn ran out of time")

    @staticmethod
    def _unavailable(exc: Exception, mode: str) -> AssistantUnavailableError:
        """Log a server outage by its class name and role only and build the error to raise."""
        logger.warning(
            "Assistant dependency unavailable",
            extra={
                "event": "assistant_dependency_unavailable",
                "mode": mode,
                "reason": type(exc).__name__,
                "role": role_of(exc),
            },
        )
        return AssistantUnavailableError("a server the assistant needs is unavailable")

    @staticmethod
    def _empty_answer(mode: str, reason: str) -> AssistantUnavailableError:
        """Log that the model gave no answer and build the error to raise."""
        logger.warning(
            "Assistant answer was empty",
            extra={"event": "assistant_empty_answer", "mode": mode, "reason": reason},
        )
        return AssistantUnavailableError("the model gave an empty answer")

    @staticmethod
    async def _register_participants(ctx: AssistantContext, deadline_at: float) -> None:
        """Fetch the current project's opinions for the trace mask alone.

        A question or an answer can name an expert the model never reads about: one the modes
        with tools did not fetch, or one who objected to the assistant and so is left out of
        what the model is shown. The trace of the turn is masked with the experts the turn has
        met, so this reads the complete list, objectors included. Nothing fetched here reaches
        the model, and a workflow turn that cannot read it loses its trace. The fetch
        has a bound of its own, :data:`_ROSTER_FETCH_SECONDS`, capped by the turn's deadline. A
        failure or timeout changes neither the answer nor the errors of the turn, but leaves
        the roster incomplete, so the turn's trace is dropped.

        :param ctx: The turn's context; its roster is filled.
        :param deadline_at: The event loop's clock when the turn runs out of time.
        """
        if ctx.current_project_id is None:
            return
        bound = min(asyncio.get_running_loop().time() + _ROSTER_FETCH_SECONDS, deadline_at)
        try:
            async with asyncio.timeout_at(bound):
                opinions = await ctx.client.get_opinions(ctx.current_project_id, full=True)
            ctx.roster.add(from_both_ends(sort_opinions_by_centroid(opinions)))
            ctx.roster.incomplete = False
        except Exception as exc:
            logger.debug(
                "Assistant roster could not be fetched",
                extra={
                    "event": "assistant_roster_unavailable",
                    "reason": type(exc).__name__,
                    "role": role_of(exc),
                },
            )

    async def _fetch(self, request: AssistantChatRequest, ctx: AssistantContext) -> list[str]:
        """Fetch what the model is shown ahead of the question, in workflow and hybrid modes.

        The documents are searched and every passage is registered as a source. When the
        request names a project, its details and its result are fetched, and in workflow
        mode, which has no tools, its opinions too. A project with no result yet, or with
        no opinions, simply has no such block. The project blocks are written by the same
        functions the tools use. They are kept in ``ctx.tool_outputs``, which the fallback call
        shows the model again, their structured values in ``ctx.data_values``, which ground
        the numbers check, and the names and the unit they show in ``ctx.project_name_copies``,
        ``ctx.expert_name_copies`` and ``ctx.scale_unit_copies``, whose digits an answer may
        repeat.

        :param request: The chat request; its message is the search query.
        :param ctx: The turn's context.
        :return: The context blocks, the excerpts first, then the project blocks.
        :raises ProjectNotFoundError: If the API does not show the project to the caller.
        """
        project_blocks: list[str] = []
        project_id = ctx.current_project_id
        if project_id is not None:
            try:
                project = await ctx.client.get_project(project_id)
                result = await ctx.client.get_result(project_id)
                opinions = (
                    sort_opinions_by_centroid(await ctx.client.get_opinions(project_id))
                    if self._settings.assistant_mode == "workflow"
                    else []
                )
            except AssistantNotFoundError as exc:
                raise ProjectNotFoundError(f"Project {project_id} not found") from exc
            project_blocks.append(render_project(project))
            ctx.data_values.extend(project_values(project))
            ctx.project_name_copies.extend(project_copies(project))
            ctx.scale_unit_copies.extend(scale_unit_copies(project))
            if result is not None:
                scale_width = project.scale_max - project.scale_min
                project_blocks.append(render_context_block([], result, scale_width))
                ctx.data_values.extend(result_values(result, scale_width))
            ctx.roster.add(from_both_ends(opinions))
            if opinions:
                project_blocks.append(render_opinions(opinions))
                ctx.data_values.extend(opinion_values(opinions))
                ctx.expert_name_copies.extend(opinion_copies(opinions))
            ctx.tool_outputs.extend(project_blocks)
        # Embeddings are not LangChain runnables and emit no callbacks, so the search is
        # traced here, as a child of the turn's run.
        with ls.trace(
            "docs_search", run_type="retriever", inputs={"query": request.message}
        ) as span:
            chunks = await ctx.retriever.search(request.message)
            span.end(
                outputs={
                    "documents": [
                        {
                            "page_content": chunk.text,
                            "metadata": {
                                "title": chunk.title,
                                "url": chunk.url,
                                "score": chunk.score,
                            },
                        }
                        for chunk in chunks
                    ]
                }
            )
        excerpts = render_context_block([(ctx.sources.add(chunk), chunk) for chunk in chunks], None)
        return [*([excerpts] if excerpts else []), *project_blocks]

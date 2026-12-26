"""LangChain tools exposed to the assistant agent, scoped to the caller's own data.

Every reply a tool gives the model is a data block, or one line that starts with one of
three fixed prefixes.

- ``not_found:`` the caller cannot see the project, or the id is not a project id (the
  API client refuses such an id before it sends anything). The text does not say whether
  the project exists.
- ``unavailable:`` a service the tool depends on failed. A failing API is never reported
  as not found.
- ``no_result:`` the request was fine and there is nothing to show. Each case has its
  own text (no result yet, no opinions, no passages, no projects).

No reply carries the text of an exception. Text written by users (project names,
descriptions, expert names) goes through
:func:`~api.assistant.agent.prompt.clean_text` before it enters a reply, so it cannot
close a ``<project_data>`` block or start a line of its own. That includes an expert's
position, which an opinions row shows after the name.

The functions that write a data block for the model and keep it with its numbers and names
(``keep_project``, ``keep_result``, ``keep_opinions``) are public: the chat service calls the
same ones for what it fetches ahead of the model, so a fact is written one way wherever the
model meets it. The functions that only write a block (``render_project``,
``render_project_list``, ``render_opinions``, and ``render_result`` in the prompt module) each
have a companion (``project_values``, ``project_list_values``, ``opinion_values``, and
``result_values`` in the prompt module) that lists only the numbers of the data, written the way
the block writes them. Those values, and not the blocks, ground the number check, so a number
typed into a name or a description grounds nothing. A second companion for each block that shows
names (``project_copies``, ``project_list_copies``, ``opinion_copies``) lists them, as the block
shows them, and ``scale_unit_copies`` lists the scale unit of a project: the digits of one an
answer repeats verbatim are reported as coming from the name or the unit, not from the data. The
description and an expert's position are not copies.
"""

import logging
from collections.abc import Sequence
from operator import attrgetter

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool

from api.assistant.agent.context import AssistantContext
from api.assistant.agent.opinion_spread import describe_spread, listed
from api.assistant.agent.prompt import (
    LABEL_LIMIT,
    PROJECT_DATA_TAG,
    clean_text,
    format_number,
    render_excerpts,
    render_result,
    result_values,
)
from api.assistant.errors import AssistantNotFoundError, AssistantUpstreamError
from api.assistant.upstream import UNAVAILABLE_ERRORS, role_of
from api.assistant.views import OpinionView, ProjectBrief, ProjectView, ResultView
from api.schemas.project import PROJECT_SCALE_UNIT_MAX

logger = logging.getLogger(__name__)

_NOT_FOUND = "not_found: no such project, or you are not a member of it"
# Public because the chat service gives the model this same line when a tool fails in a
# way the tool did not handle.
UNAVAILABLE_REPLY = (
    "unavailable: the data could not be read right now; ask the user to try again later"
)
# The four empty cases share one prefix and each says what is missing, so the model can
# tell the user which thing it is.
_NO_RESULT_YET = "no_result: no result has been calculated for this project yet"
_NO_OPINIONS = (
    "no_result: there are no opinions to show for this project (none submitted yet, "
    "or the participants asked not to share theirs with the assistant)"
)
_NO_PASSAGES = "no_result: no matching passages in the documentation"
_NO_PROJECTS = "no_result: the user is not a member of any project"

# What the model reads about each tool. The docstring below each tool is for developers;
# this text is all the model sees, so it says what the one argument is.
_SEARCH_DOCS_DESCRIPTION = (
    "Search the BeCoMe documentation for passages about the method, the application or "
    "how to read a result. Argument query: what to look for, in the user's own words. "
    "Cite every passage you use with its number, like [1]."
)
_LIST_MY_PROJECTS_DESCRIPTION = (
    "List the projects the user is a member of, with each project's id and the user's "
    "role in it. Takes no arguments."
)
_GET_PROJECT_DESCRIPTION = (
    "Get the name, description and scale of one of the user's projects. Argument "
    "project_id: the project's id, from the project list or the current project."
)
_GET_PROJECT_RESULT_DESCRIPTION = (
    "Get the calculated result of one of the user's projects: the best compromise, the "
    "mean, the median, the maximum error and the confidence level. Argument project_id: "
    "the project's id, from the project list or the current project."
)
_GET_PROJECT_OPINIONS_DESCRIPTION = (
    "Get the individual expert opinions of one of the user's projects, at most 50. "
    "Participants who asked not to share their opinion with the assistant are not listed. "
    "Argument project_id: the project's id, from the project list or the current project."
)

# Limits on the free text a reply carries, in characters. Fifty opinion rows must stay
# small in a 16k-token window, so an expert's name and position are the tightest.
_NAME_LIMIT = 120
_EXPERT_LIMIT = 60
_POSITION_LIMIT = 60
_DESCRIPTION_LIMIT = 1000
_ID_LIMIT = 40

# What the API client can fail with, as far as a tool is concerned: its own refusal of an
# answer, and whatever the in-process transport re-raises from a route that did not handle
# it (a database failure, say), which reaches the tool unchanged.
_BACKEND_FAILURES: tuple[type[Exception], ...] = (AssistantUpstreamError, *UNAVAILABLE_ERRORS)

_MAX_PROJECTS = 50
_MAX_OPINIONS = 50
# A longer list shows this many opinions at each end, so the highest are never cut off.
_OPINIONS_PER_END = _MAX_OPINIONS // 2


def _block(lines: Sequence[str]) -> str:
    """Wrap lines in a ``<project_data>`` block.

    :param lines: The block's lines, already cleaned.
    :return: The finished block.
    """
    return "\n".join([f"<{PROJECT_DATA_TAG}>", *lines, f"</{PROJECT_DATA_TAG}>"])


def render_project(project: ProjectView) -> str:
    """Render one project's details as a data block.

    :param project: The project's allowlisted details.
    :return: The block: name, description, scale and the caller's role.
    """
    scale = f"{format_number(project.scale_min)} to {format_number(project.scale_max)}"
    unit = clean_text(project.scale_unit, PROJECT_SCALE_UNIT_MAX)
    if unit:
        scale += f" {unit}"
    description = clean_text(project.description or "", _DESCRIPTION_LIMIT) or "(none)"
    return _block(
        [
            f"Name: {clean_text(project.name, _NAME_LIMIT)}",
            f"Description: {description}",
            f"Scale: {scale}",
            f"Your role: {clean_text(project.role, LABEL_LIMIT)}",
        ]
    )


def project_values(project: ProjectView) -> list[str]:
    """List the numbers of a project's structured data, as :func:`render_project` writes them.

    :param project: The project's allowlisted details.
    :return: The scale's lower and upper bound; never the name, description or unit. The
        name goes through :func:`project_copies`, the unit through :func:`scale_unit_copies`.
    """
    return [format_number(project.scale_min), format_number(project.scale_max)]


def project_copies(project: ProjectView) -> list[str]:
    """List the name of a project, as :func:`render_project` writes it.

    :param project: The project's allowlisted details.
    :return: The name, cleaned and cut as the block shows it; never the description or the
        role. The unit goes through :func:`scale_unit_copies`.
    """
    return [clean_text(project.name, _NAME_LIMIT)]


def scale_unit_copies(project: ProjectView) -> list[str]:
    """List the scale unit of a project, as :func:`render_project` writes it.

    :param project: The project's allowlisted details.
    :return: The unit, cleaned and cut as the block shows it; nothing when it shows none.
    """
    unit = clean_text(project.scale_unit, PROJECT_SCALE_UNIT_MAX)
    return [unit] if unit else []


def render_project_list(projects: Sequence[ProjectBrief]) -> str:
    """Render the caller's projects as a data block.

    The block has a count line, then at most 50 projects, then ``... and N more
    projects`` when there are more.

    :param projects: The caller's projects.
    :return: The block: each project's id, name and role.
    """
    lines = [f"Number of projects: {len(projects)}"]
    for project in projects[:_MAX_PROJECTS]:
        lines.append(
            f"- {clean_text(project.id, _ID_LIMIT)}: {clean_text(project.name, _NAME_LIMIT)} "
            f"({clean_text(project.role, LABEL_LIMIT)})"
        )
    if len(projects) > _MAX_PROJECTS:
        lines.append(f"... and {len(projects) - _MAX_PROJECTS} more projects")
    return _block(lines)


def project_list_values(projects: Sequence[ProjectBrief]) -> list[str]:
    """List the numbers of a project list, as :func:`render_project_list` writes them.

    :param projects: The caller's projects.
    :return: The count, the id of each project the block shows and, when the block says
        so, how many more there are; never a name. The names go through
        :func:`project_list_copies`.
    """
    values = [str(len(projects))]
    values += [clean_text(project.id, _ID_LIMIT) for project in projects[:_MAX_PROJECTS]]
    if len(projects) > _MAX_PROJECTS:
        values.append(str(len(projects) - _MAX_PROJECTS))
    return values


def project_list_copies(projects: Sequence[ProjectBrief]) -> list[str]:
    """List the names of a project list, as :func:`render_project_list` writes them.

    :param projects: The caller's projects.
    :return: The name of each project the block shows, cleaned and cut as the block shows it.
    """
    return [clean_text(project.name, _NAME_LIMIT) for project in projects[:_MAX_PROJECTS]]


_OPINIONS_ORDER = (
    "The opinions are listed from the lowest value to the highest. "
    "The value of an opinion is its centroid."
)
_OPINION_COUNT_PREFIX = "Number of opinions: "
_SOME_MISSING = (
    "Some experts' opinions are not in this list, so the whole group can look different."
)
# The centroid stands first and every number has its full name: with four bare names in a row
# the model took the upper bound for the peak and ranked the experts by it.
_OPINION_VALUES_TEMPLATE = "centroid {} (lower bound {}, peak {}, upper bound {})"
# Of more experts than this with the same extreme, the block gives their number, not their names.
_MAX_TIED_NAMES = 3


def sort_opinions_by_centroid(opinions: Sequence[OpinionView]) -> list[OpinionView]:
    """Order opinions by centroid, the lowest first, so the model need not compare numbers.

    Equal centroids are ordered by the lower bound, the peak and the upper bound, as
    :meth:`~src.calculators.become_calculator.BeCoMeCalculator.sort_by_centroid` orders them;
    opinions that are equal in all four keep the order they came in.

    :param opinions: The project's opinions.
    :return: A new list in that order.
    """
    return sorted(opinions, key=attrgetter("centroid", "lower_bound", "peak", "upper_bound"))


def _shown_opinions(opinions: Sequence[OpinionView]) -> list[OpinionView]:
    """Pick the opinions a block shows.

    :param opinions: The project's opinions, sorted by centroid.
    :return: All of them, or both ends of a list longer than the block holds.
    """
    if len(opinions) <= _MAX_OPINIONS:
        return list(opinions)
    return [*opinions[:_OPINIONS_PER_END], *opinions[-_OPINIONS_PER_END:]]


def _opinion_head(opinion: OpinionView) -> str:
    """Write what stands between ``- `` and ``: `` in an opinion row.

    :param opinion: The opinion.
    :return: The expert's name and, in parentheses, the position when there is one; each
        cleaned and cut to its limit.
    """
    name = clean_text(opinion.expert_name, _EXPERT_LIMIT)
    position = clean_text(opinion.position, _POSITION_LIMIT)
    return f"{name} ({position})" if position else name


def _who(opinions: Sequence[OpinionView]) -> tuple[str, list[str], list[str]]:
    """Name the experts who share an extreme.

    :param opinions: Their opinions, at least one.
    :return: The names as a list in a sentence, or how many experts there are when they are
        more than :data:`_MAX_TIED_NAMES`; then the numbers and the names written.
    """
    if len(opinions) > _MAX_TIED_NAMES:
        count = str(len(opinions))
        return f"{count} experts", [count], []
    names = [clean_text(opinion.expert_name, _EXPERT_LIMIT) for opinion in opinions]
    return listed(names), [], names


def _width(opinion: OpinionView) -> float:
    """Return the width of an opinion's range, from the lower to the upper bound."""
    return opinion.upper_bound - opinion.lower_bound


def _extremes(opinions: Sequence[OpinionView]) -> tuple[str, list[str], list[str]]:
    """Say who gave the lowest and the highest value and who the widest range.

    The model may not compute, and comparing the widths of the ranges is a computation. Two
    numbers are equal here when the block writes them the same way.

    :param opinions: The project's opinions, sorted by centroid.
    :return: The line, every number in it and every name in it; nothing for fewer than two
        opinions.
    """
    if len(opinions) < 2:
        return "", [], []
    parts, values, names = [], [], []
    for label, end in (("Lowest", opinions[0]), ("Highest", opinions[-1])):
        value = format_number(end.centroid)
        same = [opinion for opinion in opinions if format_number(opinion.centroid) == value]
        who, counts, written = _who(same)
        parts.append(f"{label} value: {who}, {value}.")
        values += [*counts, value]
        names += written
    widest = format_number(max(map(_width, opinions)))
    if widest == format_number(0):
        parts.append("Every opinion is a single number, none has a range.")
        return " ".join(parts), values, names
    same = [opinion for opinion in opinions if format_number(_width(opinion)) == widest]
    who, counts, written = _who(same)
    ends = [format_number(same[0].lower_bound), format_number(same[0].upper_bound)]
    reach, numbers = (" to ".join(ends), ends) if len(same) == 1 else (f"{widest} wide", [widest])
    parts.append(f"Widest range between the bounds: {who}, {reach}.")
    return " ".join(parts), [*values, *counts, *numbers], [*names, *written]


def _spread(opinions: Sequence[OpinionView], scale_width: float | None) -> tuple[str, list[str]]:
    """Describe how all the opinions lie on the scale, the ones left out of the rows too.

    :param opinions: The project's opinions, sorted by centroid.
    :param scale_width: The width of the project's scale, or None when it is not known.
    :return: What :func:`~api.assistant.agent.opinion_spread.describe_spread` returns, and
        an empty text with no numbers without a width.
    """
    if not scale_width:
        return "", []
    return describe_spread([opinion.centroid for opinion in opinions], scale_width)


def render_opinions(
    opinions: Sequence[OpinionView],
    scale_width: float | None = None,
    *,
    some_missing: bool = False,
) -> str:
    """Render a project's expert opinions as a data block.

    The block says the order of the rows, then has a count line, a line on how the opinions
    lie on the scale, a line that names the experts at the extremes, and the rows. Of more
    than 50 opinions only the 25 lowest and the 25 highest are rows, and a sentence above the
    count line says how many are left out. A row is the expert's name, the position in
    parentheses when there is one, and the four numbers.

    :param opinions: The project's opinions, which the caller passes sorted by
        :func:`sort_opinions_by_centroid`.
    :param scale_width: The width of the project's scale. Without it the block leaves out how
        the opinions lie on the scale.
    :param some_missing: Whether the result counts experts whose opinions are not in the list,
        because they keep them from the assistant. A line under the count then says so.
    :return: The block.
    """
    lines = [_OPINIONS_ORDER]
    if len(opinions) > _MAX_OPINIONS:
        lines.append(
            f"The first {_OPINIONS_PER_END} rows are the lowest, the last {_OPINIONS_PER_END} "
            f"are the highest. Left out between them: {len(opinions) - _MAX_OPINIONS}."
        )
    lines.append(f"{_OPINION_COUNT_PREFIX}{len(opinions)}")
    if some_missing:
        lines.append(_SOME_MISSING)
    spread, _ = _spread(opinions, scale_width)
    extremes, _, _ = _extremes(opinions)
    lines += [line for line in (spread, extremes) if line]
    for opinion in _shown_opinions(opinions):
        values = _OPINION_VALUES_TEMPLATE.format(
            format_number(opinion.centroid),
            format_number(opinion.lower_bound),
            format_number(opinion.peak),
            format_number(opinion.upper_bound),
        )
        lines.append(f"- {_opinion_head(opinion)}: {values}")
    return _block(lines)


def opinion_values(opinions: Sequence[OpinionView], scale_width: float | None = None) -> list[str]:
    """List the numbers of an opinions list, as :func:`render_opinions` writes them.

    :param opinions: The project's opinions, sorted as for :func:`render_opinions`.
    :param scale_width: The width of the project's scale, as the block got it.
    :return: The count, the numbers of the lines on how the opinions lie on the scale and on
        the extremes, the four numbers of each opinion the block shows and, when the block says
        it leaves some out, how many it shows at each end and how many are left out; never a
        name or a position. The names go through :func:`opinion_copies`.
    """
    _, spread_values = _spread(opinions, scale_width)
    _, extreme_values, _ = _extremes(opinions)
    values = [str(len(opinions)), *spread_values, *extreme_values]
    for opinion in _shown_opinions(opinions):
        values += [
            format_number(number)
            for number in (opinion.lower_bound, opinion.peak, opinion.upper_bound, opinion.centroid)
        ]
    if len(opinions) > _MAX_OPINIONS:
        values += [str(_OPINIONS_PER_END), str(len(opinions) - _MAX_OPINIONS)]
    return values


def opinion_copies(opinions: Sequence[OpinionView]) -> list[str]:
    """List the expert names of an opinions list, as :func:`render_opinions` writes them.

    :param opinions: The project's opinions, sorted as for :func:`render_opinions`.
    :return: The name of each opinion the block shows, cleaned and cut as the row's head
        cuts it (see :func:`_opinion_head`), and a name that stands only in the line on the
        extremes, because its row is left out; never a position.
    """
    shown = [
        clean_text(opinion.expert_name, _EXPERT_LIMIT) for opinion in _shown_opinions(opinions)
    ]
    _, _, named = _extremes(opinions)
    return [*shown, *(name for name in named if name not in shown)]


def _reply(
    ctx: AssistantContext,
    text: str,
    values: Sequence[str] = (),
    *,
    project_names: Sequence[str] = (),
    expert_names: Sequence[str] = (),
    scale_units: Sequence[str] = (),
) -> str:
    """Keep a reply, and the numbers, names and units of its data, and hand the reply back.

    The reply is kept for the fallback call that shows the model what the tools produced.
    Only ``values`` ground the number check; the names and the units are the copies whose
    digits an answer may repeat as part of one.

    :param ctx: The turn's context.
    :param text: The reply.
    :param values: The structured numbers the reply carries; none for an error line.
    :param project_names: The project names the reply shows; none for an error line.
    :param expert_names: The expert names the reply shows; none for an error line.
    :param scale_units: The scale units the reply shows; none for an error line.
    :return: The same text.
    """
    ctx.tool_outputs.append(text)
    ctx.data_values.extend(values)
    ctx.project_name_copies.extend(project_names)
    ctx.expert_name_copies.extend(expert_names)
    ctx.scale_unit_copies.extend(scale_units)
    return text


def keep_project(ctx: AssistantContext, project: ProjectView) -> str:
    """Write a project for the model, and keep the reply with its data (see :func:`_reply`)."""
    return _reply(
        ctx,
        render_project(project),
        project_values(project),
        project_names=project_copies(project),
        scale_units=scale_unit_copies(project),
    )


def keep_result(ctx: AssistantContext, result: ResultView, scale_width: float | None = None) -> str:
    """Write a result for the model, and keep the reply with its data (see :func:`_reply`)."""
    return _reply(ctx, render_result(result, scale_width), result_values(result, scale_width))


def keep_opinions(
    ctx: AssistantContext,
    opinions: Sequence[OpinionView],
    scale_width: float | None = None,
    *,
    some_missing: bool = False,
) -> str:
    """Write an opinions list for the model, and keep the reply with its data (see :func:`_reply`).

    The parameters after ``ctx`` are those of :func:`render_opinions`.
    """
    return _reply(
        ctx,
        render_opinions(opinions, scale_width, some_missing=some_missing),
        opinion_values(opinions, scale_width),
        expert_names=opinion_copies(opinions),
    )


def _unavailable(tool_name: str, exc: Exception) -> str:
    """Log that a tool could not reach its backend and give the fixed reply.

    The record carries the tool, the exception's class name and the role of the server
    that failed only: never the message, which can name a host or a path, and never a traceback.

    :param tool_name: The tool that failed.
    :param exc: The failure.
    :return: The ``unavailable:`` line.
    """
    logger.warning(
        "assistant tool %s could not reach its backend",
        tool_name,
        extra={
            "event": "assistant_tool_unavailable",
            "tool": tool_name,
            "reason": type(exc).__name__,
            "role": role_of(exc),
        },
    )
    return UNAVAILABLE_REPLY


@tool(description=_SEARCH_DOCS_DESCRIPTION)
async def search_docs(query: str, runtime: ToolRuntime[AssistantContext]) -> str:
    """Search the BeCoMe documentation and return the most relevant passages.

    The passages are registered in the turn's source registry, which is what grounds
    their numbers and yields the response's sources, so the reply is not added to
    ``tool_outputs``.

    :param query: What to search for, in the user's own words.
    :param runtime: Injected request context (hidden from the model).
    :return: The passages as :func:`~api.assistant.agent.prompt.render_excerpts` writes
        them, wrapped in ``<docs>...</docs>`` and numbered for citation, or the
        ``no_result:`` or ``unavailable:`` line.
    """
    ctx = runtime.context
    try:
        chunks = await ctx.retriever.search(query)
    except UNAVAILABLE_ERRORS as exc:
        return _unavailable("search_docs", exc)
    if not chunks:
        return _NO_PASSAGES
    return render_excerpts([(ctx.sources.add(chunk), chunk) for chunk in chunks])


@tool(description=_LIST_MY_PROJECTS_DESCRIPTION)
async def list_my_projects(runtime: ToolRuntime[AssistantContext]) -> str:
    """List the projects the current user is a member of.

    :param runtime: Injected request context (hidden from the model).
    :return: The caller's projects as a data block, or the ``no_result:`` or
        ``unavailable:`` line.
    """
    ctx = runtime.context
    try:
        projects = await ctx.client.list_projects()
    except _BACKEND_FAILURES as exc:
        return _reply(ctx, _unavailable("list_my_projects", exc))
    if not projects:
        return _reply(ctx, _NO_PROJECTS)
    return _reply(
        ctx,
        render_project_list(projects),
        project_list_values(projects),
        project_names=project_list_copies(projects),
    )


@tool(description=_GET_PROJECT_DESCRIPTION)
async def get_project(project_id: str, runtime: ToolRuntime[AssistantContext]) -> str:
    """Get the name, description, and scale of one of the user's own projects.

    :param project_id: The project's id.
    :param runtime: Injected request context (hidden from the model).
    :return: The project's details as a data block, or the ``not_found:`` or
        ``unavailable:`` line.
    """
    ctx = runtime.context
    try:
        project = await ctx.client.get_project(project_id)
    except AssistantNotFoundError:
        return _reply(ctx, _NOT_FOUND)
    except _BACKEND_FAILURES as exc:
        return _reply(ctx, _unavailable("get_project", exc))
    return keep_project(ctx, project)


@tool(description=_GET_PROJECT_RESULT_DESCRIPTION)
async def get_project_result(project_id: str, runtime: ToolRuntime[AssistantContext]) -> str:
    """Get the calculated BeCoMe result for one of the user's own projects.

    :param project_id: The project's id.
    :param runtime: Injected request context (hidden from the model).
    :return: The result as a data block, or the ``not_found:``, ``no_result:`` or
        ``unavailable:`` line.
    """
    ctx = runtime.context
    try:
        result = await ctx.client.get_result(project_id)
    except AssistantNotFoundError:
        return _reply(ctx, _NOT_FOUND)
    except _BACKEND_FAILURES as exc:
        return _reply(ctx, _unavailable("get_project_result", exc))
    if result is None:
        return _reply(ctx, _NO_RESULT_YET)
    return keep_result(ctx, result)


@tool(description=_GET_PROJECT_OPINIONS_DESCRIPTION)
async def get_project_opinions(project_id: str, runtime: ToolRuntime[AssistantContext]) -> str:
    """Get the individual expert opinions submitted to one of the user's own projects.

    :param project_id: The project's id.
    :param runtime: Injected request context (hidden from the model).
    :return: The opinions as a data block, or the ``not_found:``, ``no_result:`` or
        ``unavailable:`` line.
    """
    ctx = runtime.context
    try:
        opinions = sort_opinions_by_centroid(await ctx.client.get_opinions(project_id))
    except AssistantNotFoundError:
        return _reply(ctx, _NOT_FOUND)
    except _BACKEND_FAILURES as exc:
        return _reply(ctx, _unavailable("get_project_opinions", exc))
    if not opinions:
        return _reply(ctx, _NO_OPINIONS)
    return keep_opinions(ctx, opinions)


ASSISTANT_TOOLS: list[BaseTool] = [
    search_docs,
    list_my_projects,
    get_project,
    get_project_result,
    get_project_opinions,
]

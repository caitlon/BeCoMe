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

The functions that write a data block (``render_project``, ``render_project_list``,
``render_opinions``) are public: the chat service calls the same ones for what it
fetches ahead of the model, so a fact is written one way wherever the model meets it.
Each has a companion (``project_values``, ``project_list_values``, ``opinion_values``, and
``result_values`` in the prompt module) that lists only the numbers of the data, written
the way the block writes them. Those values, and not the blocks, ground the number check,
so a number typed into a name or a description grounds nothing. A second companion per
block (``project_copies``, ``project_list_copies``, ``opinion_copies``) lists the names the
block shows, as it shows them, and ``scale_unit_copies`` lists the scale unit of a project: the
digits of one an answer repeats verbatim are reported as coming from the name or the unit, not
from the data. The description and an expert's position are not copies.
"""

import logging
import re
from collections.abc import Sequence
from operator import attrgetter

from langchain.tools import ToolRuntime, tool
from langchain_core.tools import BaseTool

from api.assistant.agent.context import AssistantContext
from api.assistant.agent.masking import (
    EXPERT_LABEL,
    EXPERT_LIMIT,
    ROW_HEAD_END,
    ROW_MARK,
    TurnRoster,
    expert_label,
    opinion_head,
    read_as_shown,
)
from api.assistant.agent.prompt import (
    LABEL_LIMIT,
    PROJECT_DATA_TAG,
    clean_text,
    format_number,
    render_context_block,
    render_excerpts,
    result_values,
)
from api.assistant.errors import AssistantNotFoundError, AssistantUpstreamError
from api.assistant.upstream import UNAVAILABLE_ERRORS, role_of
from api.assistant.views import OpinionView, ProjectBrief, ProjectView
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
    "mean, the median, the maximum error and the agreement level. Argument project_id: "
    "the project's id, from the project list or the current project."
)
_GET_PROJECT_OPINIONS_DESCRIPTION = (
    "Get the individual expert opinions of one of the user's projects, at most 50. "
    "Participants who asked not to share their opinion with the assistant are not listed. "
    "Argument project_id: the project's id, from the project list or the current project."
)

# Limits on the free text a reply carries, in characters. Fifty opinion rows must stay
# small in a 16k-token window, so an expert's name (see ``EXPERT_LIMIT``) is the tightest.
_NAME_LIMIT = 120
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


# The count line above the rows of an opinions block, and the shape of one opinion row,
# written once so that the renderer and the mask applied to LangSmith traces cannot drift
# apart. The mask reads exactly what the renderer writes, the count line with the rows
# directly under it, so any other line of the block stands above the count line. The row's
# literals contain no regex metacharacter, so the template is used as a pattern as it stands.
_OPINIONS_ORDER = "The opinions are listed by centroid, from the lowest to the highest."
_OPINION_COUNT_PREFIX = "Number of opinions: "
_OPINION_VALUES_TEMPLATE = "lower={}, peak={}, upper={}, centroid={}"
_OPINION_COUNT_LINE = re.compile(_OPINION_COUNT_PREFIX + r"\d+")
# A block opens after a line that ends in a count line, whatever stands before it.
_ENDS_IN_COUNT_LINE = re.compile(_OPINION_COUNT_LINE.pattern + r"\Z")
# A count line inside the head of a row opens another block only where a row mark follows it, after
# an escaped line break or one the panel would show. A position may hold the text of a count line,
# and a block no later pass can read is best replaced with the head.
_OPENS_INNER_BLOCK = re.compile(_OPINION_COUNT_LINE.pattern + r"(?:\\+n|\n)" + re.escape(ROW_MARK))
# The pattern is applied with ``fullmatch`` and the fixed tail is anchored at the end of the
# line, so the split between head (name and position) and tail is unique and a head that
# itself contains the tail is masked whole.
_ROW_TAIL = re.escape(ROW_HEAD_END) + _OPINION_VALUES_TEMPLATE.format(*[r"-?\d+\.\d{2}"] * 4)
_OPINION_ROW = re.compile(re.escape(ROW_MARK) + "(?P<head>.*)" + _ROW_TAIL)
# Where the values end inside a longer line; a digit after them would be part of the last one.
_VALUES_END = re.compile(_ROW_TAIL + r"(?!\d)")


def sort_opinions_by_centroid(opinions: Sequence[OpinionView]) -> list[OpinionView]:
    """Order opinions by centroid, the lowest first, so the model need not compare numbers.

    Equal centroids are ordered by the lower bound, the peak and the upper bound, as
    :meth:`~src.calculators.become_calculator.BeCoMeCalculator.sort_by_centroid` orders them;
    opinions that are equal in all four keep the order they came in.

    :param opinions: The project's opinions.
    :return: A new list in that order.
    """
    return sorted(opinions, key=attrgetter("centroid", "lower_bound", "peak", "upper_bound"))


def from_both_ends(opinions: Sequence[OpinionView]) -> list[OpinionView]:
    """Order sorted opinions from both ends inwards: lowest, highest, second lowest and so on.

    A turn's roster registers only the first 100 experts it is given. In this order the ends a
    block shows have places while this is the first list the roster meets and no more than 25
    experts at an end asked not to share their opinion with the assistant.

    :param opinions: The project's opinions, sorted by :func:`sort_opinions_by_centroid`.
    :return: Every opinion once.
    """
    pairs = zip(opinions, reversed(opinions), strict=True)
    return [opinion for pair in pairs for opinion in pair][: len(opinions)]


def _shown_opinions(opinions: Sequence[OpinionView]) -> list[OpinionView]:
    """Pick the opinions a block shows.

    :param opinions: The project's opinions, sorted by centroid.
    :return: All of them, or both ends of a list longer than the block holds.
    """
    if len(opinions) <= _MAX_OPINIONS:
        return list(opinions)
    return [*opinions[:_OPINIONS_PER_END], *opinions[-_OPINIONS_PER_END:]]


def render_opinions(opinions: Sequence[OpinionView]) -> str:
    """Render a project's expert opinions as a data block.

    The block says the order of the rows, then has a count line and the rows. Of more than
    50 opinions only the 25 lowest and the 25 highest are rows, and a sentence above the
    count line says how many are left out. A row is the expert's name, the position in
    parentheses when there is one, and the four numbers.

    :param opinions: The project's opinions, which the caller passes sorted by
        :func:`sort_opinions_by_centroid`.
    :return: The block.
    """
    lines = [_OPINIONS_ORDER]
    if len(opinions) > _MAX_OPINIONS:
        lines.append(
            f"The first {_OPINIONS_PER_END} rows are the lowest, the last {_OPINIONS_PER_END} "
            f"are the highest. Left out between them: {len(opinions) - _MAX_OPINIONS}."
        )
    lines.append(f"{_OPINION_COUNT_PREFIX}{len(opinions)}")
    for opinion in _shown_opinions(opinions):
        values = _OPINION_VALUES_TEMPLATE.format(
            format_number(opinion.lower_bound),
            format_number(opinion.peak),
            format_number(opinion.upper_bound),
            format_number(opinion.centroid),
        )
        lines.append(f"{ROW_MARK}{opinion_head(opinion)}{ROW_HEAD_END}{values}")
    return _block(lines)


def opinion_values(opinions: Sequence[OpinionView]) -> list[str]:
    """List the numbers of an opinions list, as :func:`render_opinions` writes them.

    :param opinions: The project's opinions, sorted as for :func:`render_opinions`.
    :return: The count, the four numbers of each opinion the block shows and, when the
        block says it leaves some out, how many it shows at each end and how many are left
        out; never a name or a position. The names go through :func:`opinion_copies`.
    """
    values = [str(len(opinions))]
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
        cuts it (see :func:`~api.assistant.agent.masking.opinion_head`); never a position.
    """
    return [clean_text(opinion.expert_name, EXPERT_LIMIT) for opinion in _shown_opinions(opinions)]


# What ends a line. A text reaches the mask either as it was written, with real newlines, or
# as ``repr(exc)`` and the like, where each newline is the two characters backslash and ``n``.
# Each further repr doubles every backslash, so in a text that went through ``d`` reprs a newline
# is ``2 ** (d - 1)`` backslashes and an ``n``, and a typed backslash is ``2 ** d`` of them. A run
# of backslashes before an ``n`` is therefore a number of typed backslashes followed by one
# break, and the break is the run's lowest set bit. The text does not say how many reprs it went
# through, so each depth is read in its own pass, from 1 up to the deepest one its longest run of
# backslashes can hold. One string may hold blocks of several depths, so a line of one pass may
# hold a block of another. A pass may also cut a name at a typed backslash and ``n``, once an
# earlier one has masked it.
#
# A pattern starts only where a run starts, which keeps the match linear in the length of the
# text: tried at every backslash of a long run, it would measure the rest of the run each time.
_REAL_LINE_BREAK = re.compile(r"(?P<break>\n)")
_BACKSLASH_RUN = re.compile(r"\\+")


def _escaped_line_break(depth: int) -> re.Pattern[str]:
    """Build the pattern of a text that went through ``depth`` reprs.

    :param depth: The number of reprs, at least 1.
    :return: A pattern that matches a whole run of backslashes before an ``n`` when the run
        is typed backslashes and one break; its ``break`` group is that break.
    """
    return re.compile(rf"(?<!\\)(?:\\{{{2**depth}}})*(?P<break>\\{{{2 ** (depth - 1)}}}n)")


def _escape_depths(text: str) -> range:
    """List the repr depths a text can hold a line break of.

    A break at depth ``d`` needs a run of ``2 ** (d - 1)`` backslashes, so the longest run
    in the text bounds the depth.

    :param text: Any text.
    :return: The depths to read, from 1; empty when the text holds no backslash.
    """
    longest = max(map(len, _BACKSLASH_RUN.findall(text)), default=0)
    return range(1, longest.bit_length() + 1)


def _split_lines(text: str, line_break: re.Pattern[str]) -> tuple[list[str], list[str]]:
    """Cut a text into lines and keep the breaks between them.

    :param text: The text.
    :param line_break: The pattern that finds a line break; its ``break`` group is the break.
        Whatever else it matches, a typed backslash, stays in the line.
    :return: The lines, and the break that follows each of them but the last.
    """
    lines: list[str] = []
    breaks: list[str] = []
    start = 0
    for found in line_break.finditer(text):
        lines.append(text[start : found.start("break")])
        breaks.append(found["break"])
        start = found.end()
    lines.append(text[start:])
    return lines, breaks


def _row_head_end(line: str) -> int | None:
    """Say where the head of a row ends.

    A line that ends in the values is a row as :func:`render_opinions` writes it. Where another
    block opens inside its head (see ``_OPENS_INNER_BLOCK``), the head ends at the last values
    before that block, so that a name that holds the values stays whole and a later pass finds
    the block.

    Any other line with values holds a row whose head ends at the first of them. Where another
    block opens inside that head, also one only the panel would show, or a real line break
    stands in it, the values belong to the block or to other text, and nothing is replaced.

    :param line: A line under a count line or a row.
    :return: The end of the head, the end of the row mark when nothing is to be replaced, or
        None for a line without a row mark or values, which ends the block.
    """
    if not line.startswith(ROW_MARK):
        return None
    start = len(ROW_MARK)
    row = _OPINION_ROW.fullmatch(line)
    if row:
        inner = _OPENS_INNER_BLOCK.search(line, start, row.end("head"))
        before = list(_VALUES_END.finditer(line, start, inner.start())) if inner else []
        return before[-1].start() if before else row.end("head")
    values = _VALUES_END.search(line, start)
    if values is None:
        return None
    head = line[start : values.start()]
    other = "\n" in head or _OPENS_INNER_BLOCK.search(read_as_shown(head))
    return start if other else values.start()


def _label_rows(lines: list[str], roster: TurnRoster | None) -> None:
    """Replace the name of every row of an opinions block in the lines, in place.

    :param lines: The lines of a text.
    :param roster: The turn's participants, or None to number the rows of each block.
    """
    row_number = 0
    in_block = False
    for index, line in enumerate(lines):
        end = _row_head_end(line) if in_block else None
        in_block = end is not None
        if end is not None:
            row_number += 1
            head = line[len(ROW_MARK) : end]
            if line.startswith(ROW_HEAD_END, end) and not EXPERT_LABEL.fullmatch(head):
                label = expert_label(row_number) if roster is None else roster.label_for(head)
                lines[index] = ROW_MARK + label + line[end:]
        if _ENDS_IN_COUNT_LINE.search(line):
            in_block, row_number = True, 0


def _mask_lines(text: str, line_break: re.Pattern[str], roster: TurnRoster | None) -> str:
    """Mask the opinions blocks of a text whose lines end with the given break.

    :param text: The text.
    :param line_break: The pattern that finds a line break, as in :func:`_split_lines`.
    :param roster: The turn's participants, or None to number the rows of each block.
    :return: The text with each block's names replaced, every break as it was.
    """
    lines, breaks = _split_lines(text, line_break)
    _label_rows(lines, roster)
    joined = [lines[0]]
    for line_break_text, line in zip(breaks, lines[1:], strict=True):
        joined += [line_break_text, line]
    return "".join(joined)


def mask_opinion_rows(text: str, roster: TurnRoster | None = None) -> str:
    """Replace the expert names in every opinions block of a text with ``Expert N`` labels.

    A block is found by its shape alone, a line that ends in the count line
    :func:`render_opinions` writes and the rows under it, so no list of names is needed.
    Every row is masked, the asker's own included, because the block does not say which row
    is theirs. The numbers stay. A row whose name is already ``Expert N`` is left as it is,
    so that this mask never renumbers a label given earlier. With a roster this mask runs
    before :func:`~api.assistant.agent.masking.mask_participants`, and gives a known expert's
    row the roster's label itself. A row-shaped line with no count line or row above it is
    left as it is. A line ends with a newline or with a backslash and ``n``, as in
    ``repr(exc)``, or with 2, 4, 8 and so on backslashes and ``n``; the text is read once for
    each form (see :func:`_row_head_end` for a row that holds a block of another form).

    :param text: Any text; one that holds no opinions block comes back unchanged.
    :param roster: The turn's participants. With it, a row of an expert the roster has not
        met is added to it and takes the next free label, so it never shares a label with
        an expert the roster knows; without it, rows are numbered from 1 within the block.
    :return: The text with each block's names replaced.
    """
    if _OPINION_COUNT_PREFIX not in text:
        return text
    masked = _mask_lines(text, _REAL_LINE_BREAK, roster)
    for depth in _escape_depths(masked):
        masked = _mask_lines(masked, _escaped_line_break(depth), roster)
    return masked


def mask_opinion_names(text: str) -> str:
    """Replace the expert names in every opinions block of a text, numbering rows from 1.

    This is :func:`mask_opinion_rows` without a roster, the one-argument form the LangSmith
    client's anonymizer calls.

    :param text: Any text; one that holds no opinions block comes back unchanged.
    :return: The text with each block's names replaced, numbered from 1 within the block.
    """
    return mask_opinion_rows(text)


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
    return _reply(
        ctx,
        render_project(project),
        project_values(project),
        project_names=project_copies(project),
        scale_units=scale_unit_copies(project),
    )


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
    return _reply(ctx, render_context_block([], result), result_values(result))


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
    ctx.roster.add(from_both_ends(opinions))
    if not opinions:
        return _reply(ctx, _NO_OPINIONS)
    return _reply(
        ctx,
        render_opinions(opinions),
        opinion_values(opinions),
        expert_names=opinion_copies(opinions),
    )


ASSISTANT_TOOLS: list[BaseTool] = [
    search_docs,
    list_my_projects,
    get_project,
    get_project_result,
    get_project_opinions,
]

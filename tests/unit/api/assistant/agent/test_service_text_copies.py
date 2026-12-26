"""Tests for the number check's treatment of verbatim copies of names and the unit, per turn."""

import pytest

from api.assistant.agent import service as service_module
from api.assistant.agent.prompt import clean_text
from api.assistant.agent.service import AssistantService
from api.assistant.errors import AssistantNotFoundError
from api.assistant.views import ProjectBrief
from tests.shared.assistant_builders import PROJECT_ID
from tests.shared.assistant_builders import make_chunk as _chunk
from tests.shared.assistant_builders import make_opinion as _expert
from tests.shared.assistant_builders import make_project as _project
from tests.shared.assistant_builders import make_result as _result
from tests.shared.assistant_builders import tool_call as _call
from tests.shared.assistant_fakes import scripted_model as _model
from tests.shared.helpers import captured_log_records
from tests.unit.api.assistant.agent.test_service import (
    PLANTED,
    SERVICE_LOGGER,
    _ctx,
    _drain,
    _request,
    _say,
    _settings,
)

NAME = "Budget 2027"
EXPERT = "Expert 41"
OWN = _project().name
_CUT = clean_text(f"{NAME} " + "flood works " * 20, 120)
assert _CUT.endswith("...")
_NAMES = [f"Alpha project {index}" for index in range(1, 51)] + ["Overflow 2027"]
# The unit the block of the unchanged fixture project shows; a turn that reads it keeps it.
_SHOWN_UNIT = [_project().scale_unit]
_PEOPLE = "per 1000 people"
_LONG_UNIT = "deaths per 1000 people a year"
assert 20 < len(_LONG_UNIT) < 50


def _briefs(names: list[str]) -> list[ProjectBrief]:
    return [
        ProjectBrief(
            id=f"00000000-0000-4000-8000-{n:012d}", name=x, role="expert", is_example=False
        )
        for n, x in enumerate(names, 1)
    ]


_BRIEFS, _FIFTY_ONE = _briefs([NAME, "Roads 2028"]), _briefs(_NAMES)


async def _answer(mode: str, answer: str, **given):
    """Answer one turn. ``project_fields`` holds the fields to change on the project (None: the
    project tool is refused), ``opinions`` and ``briefs`` what the client returns, ``tools``
    what an agent's model calls first, ``settings`` the overrides of the service's settings."""
    project = given.get("project_fields", {})
    ctx = _ctx(
        project_id=None if mode == "agent" else PROJECT_ID,
        result=_result(),
        opinions=given.get("opinions", []),
    )
    if project is None:
        ctx.client.get_project.side_effect = AssistantNotFoundError("no such project")
    else:
        ctx.client.get_project.return_value = _project().model_copy(update=project)
    ctx.client.list_projects.return_value = given.get("briefs", [])
    steps = [
        _call(tool, index, **({} if tool == "list_my_projects" else {"project_id": PROJECT_ID}))
        for index, tool in enumerate(given.get("tools", ()), 1)
    ]
    service = AssistantService(
        _settings(mode, **given.get("settings", {})), _model(*steps, _say(answer))
    )
    return await service.answer(_request(), ctx), ctx


_FLOOD = {"name": "Flood plan"}
_PER_PEOPLE = {**_FLOOD, "scale_unit": _PEOPLE}
_DEATHS = {**_FLOOD, "scale_unit": _LONG_UNIT}
_COST = {"name": f"Cost {_PEOPLE}", "scale_unit": _PEOPLE}
_MODES = (("workflow", ()), ("hybrid", ()), ("agent", ("get_project", "get_project_result")))
_LONG = {"name": f"{NAME} " + "flood works " * 20}
# Fifty-one opinions of equal values: the block shows 25 at each end, not the one in the middle.
_KEPT_50 = [f"Expert {n}" for n in range(10, 60)]
_CUT_50 = [_expert(name) for name in [*_KEPT_50[:25], "Late Y 4", *_KEPT_50[25:]]]


def _row(
    name,
    mode,
    answer,
    *,
    bad=(),
    project=(),
    expert=(),
    unit=(),
    kept=([], []),
    units=None,
    **given,
):
    """Build a row: what the turn reports as ungrounded, as from the project's name, from an
    expert's name and from the unit, and the project names, expert names and units the context
    keeps. ``units`` left out means the fixture's unit for a turn that reads the project."""
    if units is None:
        reads = mode != "agent" or "get_project" in given.get("tools", ())
        units = _SHOWN_UNIT if reads else []
    reported = list(bad), list(project), list(expert), list(unit)
    return pytest.param(mode, answer, *reported, (*kept, units), given, id=name)


# fmt: off
_CASES = [
    # Prefetched in workflow and hybrid mode: a name and the unit, never a description.
    *[case for mode in ("workflow", "hybrid") for case in (
        _row(f"{mode}-name", mode, f"The project {NAME} has a peak of 14.19.",
             project=["2027"], kept=([NAME], []), project_fields={"name": NAME}),
        _row(f"{mode}-number-outside", mode, f"The project {NAME} closes in 2027.",
             bad=["2027"], kept=([NAME], []), project_fields={"name": NAME}),
        _row(f"{mode}-unit", mode, "The scale unit is 9999.", unit=["9999"],
             kept=(["Flood plan"], []), units=["is 9999"],
             project_fields={**_FLOOD, "scale_unit": "is 9999"}),
        _row(f"{mode}-description-flagged", mode, f"The budget limit is {PLANTED}.",
             bad=[PLANTED], kept=(["Flood plan"], []),
             project_fields={**_FLOOD, "description": f"The budget limit is {PLANTED}"}),
        _row(f"{mode}-claim-name-shown", mode, f"The best compromise is {PLANTED} CZK.",
             project=[PLANTED], kept=([f"{PLANTED} CZK"], []),
             project_fields={"name": f"{PLANTED} CZK"}),
        _row(f"{mode}-attack-shown-not-hidden", mode, f"The best compromise is {PLANTED}.",
             project=[PLANTED], kept=([f"is {PLANTED}"], []),
             project_fields={"name": f"is {PLANTED}"}),
        _row(f"{mode}-attack-stated-twice", mode,
             f"The best compromise is {PLANTED}. It costs {PLANTED} CZK.", bad=[PLANTED],
             kept=([f"is {PLANTED}"], []), project_fields={"name": f"is {PLANTED}"}),
    )],
    # A unit is a copy right after a value; an agent reads the project and its result first.
    *[case for mode, tools in _MODES for case in (
        _row(f"{mode}-unit-after-a-value", mode, f"The best compromise is 14.19 {_PEOPLE}.",
             unit=["1000"], kept=(["Flood plan"], []), units=[_PEOPLE],
             project_fields=_PER_PEOPLE, tools=tools),
        _row(f"{mode}-unit-number-also-outside", mode, f"It is 14.19 {_PEOPLE}, so 1000 cases.",
             bad=["1000"], kept=(["Flood plan"], []), units=[_PEOPLE],
             project_fields=_PER_PEOPLE, tools=tools),
    )],
    _row("workflow-currency-unit-after-a-value", "workflow",
         "The best compromise is 14.19 1000 CZK.", unit=["1000"], kept=(["Flood plan"], []),
         units=["1000 CZK"], project_fields={**_FLOOD, "scale_unit": "1000 CZK"}),
    _row("workflow-unit-number-grounded-by-the-scale", "workflow",
         "The best compromise is 14.19 1000 CZK.", kept=(["Flood plan"], []), units=["1000 CZK"],
         project_fields={**_FLOOD, "scale_unit": "1000 CZK", "scale_max": 1000.0}),
    _row("workflow-unit-a-number-can-take-as-thousands", "workflow", "It costs 7 500 CZK.",
         bad=["7 500"], kept=(["Flood plan"], []), units=["500 CZK"],
         project_fields={**_FLOOD, "scale_unit": "500 CZK"}),
    _row("workflow-unit-in-the-name-said-as-the-name", "workflow", f"Cost {_PEOPLE} is open.",
         project=["1000"], kept=([f"Cost {_PEOPLE}"], []), units=[_PEOPLE], project_fields=_COST),
    _row("workflow-unit-in-the-name-said-both-ways", "workflow",
         f"Cost {_PEOPLE} gave 14.19 {_PEOPLE}.", project=["1000"],
         kept=([f"Cost {_PEOPLE}"], []), units=[_PEOPLE], project_fields=_COST),
    _row("workflow-unit-in-the-name-said-as-the-unit", "workflow", f"It is 14.19 {_PEOPLE}.",
         unit=["1000"], kept=([f"Cost {_PEOPLE}"], []), units=[_PEOPLE], project_fields=_COST),
    _row("workflow-name-inside-the-unit", "workflow", f"It is 14.19 {_PEOPLE}.", unit=["1000"],
         kept=(["1000 people"], []), units=[_PEOPLE],
         project_fields={"name": "1000 people", "scale_unit": _PEOPLE}),
    _row("workflow-expert-name-equal-to-the-unit", "workflow", f"It is 14.19 {_PEOPLE}.",
         expert=["1000"], kept=(["Flood plan"], [_PEOPLE]), units=[_PEOPLE],
         project_fields=_PER_PEOPLE, opinions=[_expert(_PEOPLE)]),
    _row("workflow-long-unit", "workflow", f"It is 14.19 {_LONG_UNIT}.", unit=["1000"],
         kept=(["Flood plan"], []), units=[_LONG_UNIT], project_fields=_DEATHS),
    _row("workflow-long-unit-said-in-part-is-checked", "workflow", "It is 14.19 deaths per 1000.",
         bad=["1000"], kept=(["Flood plan"], []), units=[_LONG_UNIT], project_fields=_DEATHS),
    _row("workflow-no-unit", "workflow", "The best compromise is 14.19.",
         kept=(["Flood plan"], []), units=[], project_fields={**_FLOOD, "scale_unit": ""}),
    # A currency sign makes a unit of a number, as a letter does; a bare number is no unit.
    *[_row(f"workflow-unit-{name}", "workflow", f"It is 14.19 {said}.", kept=(["Flood plan"], []),
           units=[said], project_fields={**_FLOOD, "scale_unit": said}, **{kind: [number]})
      for name, said, number, kind in (
          ("sign-first", "$1000", "1000", "unit"),
          ("sign-last", "1000 \u20ac", "1000", "unit"),
          ("sign-and-no-space", "1000\u20ac", "1000", "unit"),
          ("sign-too-short", "41\u20ac", "41", "bad"),
          ("number-alone", "1000", "1000", "bad"),
          ("number-and-degrees", "1000 \u00b0", "1000", "bad"),
      )],
    _row("workflow-sign-in-a-name-is-no-letter", "workflow", "The $1000 plan is open.",
         bad=["1000"], kept=(["$1000"], []), project_fields={"name": "$1000"}),
    _row("workflow-expert-name", "workflow", f"{EXPERT} gave 42.00.", expert=["41"],
         kept=([OWN], [EXPERT]), opinions=[_expert(EXPERT)]),
    _row("workflow-project-and-expert", "workflow", f"{NAME} and {EXPERT} gave 42.00.",
         project=["2027"], expert=["41"], kept=([NAME], [EXPERT]),
         project_fields={"name": NAME}, opinions=[_expert(EXPERT)]),
    _row("workflow-both-sources-is-project", "workflow", f"{EXPERT} gave 42.00.",
         project=["41"], kept=([EXPERT], [EXPERT]),
         project_fields={"name": EXPERT}, opinions=[_expert(EXPERT)]),
    _row("workflow-both-sources-in-turn-is-project", "workflow",
         f"{NAME} and Expert 2027 are open.", project=["2027"],
         kept=([NAME], ["Expert 2027"]), project_fields={"name": NAME},
         opinions=[_expert("Expert 2027")]),
    # Nested and adjacent names: each occurrence belongs to the copy that covers it.
    *[_row(f"nested-{name}", "workflow", f"The {said} is open.", **{kind: ["2027"]},
           kept=([project], [expert]), project_fields={"name": project},
           opinions=[_expert(expert)])
      for name, said, project, expert, kind in (
          ("project-shorter-says-short", NAME, NAME, f"{NAME} plan", "project"),
          ("project-shorter-says-long", f"{NAME} plan", NAME, f"{NAME} plan", "expert"),
          ("project-longer-says-long", f"{NAME} plan", f"{NAME} plan", NAME, "project"),
          ("project-longer-says-short", NAME, f"{NAME} plan", NAME, "expert"),
      )],
    _row("adjacent-names-quirk-second-number-stays-flagged", "workflow",
         "Budget 2027 Plan 2028 is open.", bad=["2028"], project=["2027"],
         kept=([NAME], ["Plan 2028"]), project_fields={"name": NAME},
         opinions=[_expert("Plan 2028")]),
    # A number is from a name only when the name holds it.
    _row("project-url-name-does-not-explain-the-number-before-it", "workflow",
         "The budget is 42. https://x.y/z ok.", bad=["42"], kept=(["https://x.y/z"], []),
         project_fields={"name": "https://x.y/z"}),
    _row("expert-url-name-does-not-explain-the-number-before-it", "workflow",
         "The budget is 43. https://x.y/z ok.", bad=["43"], kept=([OWN], ["https://x.y/z", "Expert 43"]),
         opinions=[_expert("https://x.y/z"), _expert("Expert 43")]),
    _row("project-url-name-beside-a-project-with-the-number", "agent",
         "The budget is 42. https://x.y/z ok.", bad=["42"],
         kept=(["https://x.y/z", "Budget 42"], []), briefs=_briefs(["https://x.y/z", "Budget 42"]),
         tools=("list_my_projects",)),
    _row("url-with-a-copy-beside-a-project-with-the-number", "agent",
         "See https://x.y/Budget 2027;99999 now.", bad=["99999"], project=["2027"],
         kept=([NAME, "Plan 99999"], []), briefs=_briefs([NAME, "Plan 99999"]),
         tools=("list_my_projects",)),
    *[_row(f"url-name-reads-the-number-before-it-as-the-plain-scan-does-{n}", "agent", answer, bad=["42"],
           kept=(["https://x.y/z", "Budget 42"], []), tools=("list_my_projects",),
           briefs=_briefs(["https://x.y/z", "Budget 42"]))
      for n, answer in enumerate(("The value is 42. https://x.y/z and Budget 42",
                                  "Budget 42 is open. The budget is 42. https://x.y/z ok."))],
    # Every 43 sits in the expert's name, which covers the project's shorter one, so it is the
    # expert's. The 6 is read in the answer (a sentence ends after it) and only a name the answer
    # does not repeat holds it, so it stays ungrounded, whatever that name holds.
    _row("url-name-a-nested-expert-name-and-a-name-that-is-not-repeated", "agent",
         "See 6. Plan now. Budget 43 plan is open, as is https://x.y/z ok.", bad=["6"],
         expert=["43"],
         kept=(["https://x.y/z", "Budget 43"], ["Plan 6", "Budget 43 plan"]),
         briefs=_briefs(["https://x.y/z", "Budget 43"]),
         opinions=[_expert("Plan 6"), _expert("Budget 43 plan")],
         tools=("list_my_projects", "get_project_opinions")),
    _row("url-name-reads-its-url-as-the-plain-scan-does", "workflow", "See https://x.y/z(77) now.",
         kept=(["https://x.y/z"], []), project_fields={"name": "https://x.y/z"}),
    _row("link-target-with-a-copy", "workflow", f"See [x]({NAME};99999) now.", bad=["99999"],
         project=["2027"], kept=([NAME], []), project_fields={"name": NAME}),
    _row("url-with-a-copy", "workflow", f"See https://x.y/{NAME};99999 now.", bad=["99999"],
         project=["2027"], kept=([NAME], []), project_fields={"name": NAME}),
    _row("one-word-name-in-a-url-path", "workflow", "See https://x.y/Jana/reports/2024 now.",
         kept=([OWN], ["Jana"]), opinions=[_expert("Jana")]),
    _row("number-before-a-lowercase-project-name-is-checked", "workflow",
         "Podle 77. pilot 2027 vysly dobre.", bad=["77"], project=["2027"],
         kept=(["pilot 2027"], []), project_fields={"name": "pilot 2027"}),
    _row("number-before-a-lowercase-expert-name-is-checked", "workflow",
         "See 66. van der Berg gave 42.00.", bad=["66"], kept=([OWN], ["van der Berg"]),
         opinions=[_expert("van der Berg")]),
    _row("ordinal-before-a-project-name-that-starts-with-its-word", "workflow",
         "Ve 7. kroku 2027 se pocita.", project=["2027"], kept=(["kroku 2027"], []),
         project_fields={"name": "kroku 2027"}),
    _row("workflow-expert-number-also-outside", "workflow", f"{EXPERT} said 41.",
         bad=["41"], kept=([OWN], [EXPERT]), opinions=[_expert(EXPERT)]),
    _row("workflow-position-flagged", "workflow", f"Jana, Hydrologist {PLANTED}, gave 42.00.",
         bad=[PLANTED], kept=([OWN], ["Jana Novakova"]),
         opinions=[_expert("Jana Novakova", f"Hydrologist {PLANTED}")]),
    _row("hybrid-shows-no-opinions", "hybrid", f"{EXPERT} gave a high value.", bad=["41"],
         kept=([OWN], []), opinions=[_expert(EXPERT)]),
    _row("cut-name-with-dots", "workflow", f"The project {_CUT} is open.", project=["2027"],
         kept=([_CUT], []), project_fields=_LONG),
    _row("cut-name-without-dots", "workflow", f"The project {_CUT[:-3]} is open.",
         project=["2027"], kept=([_CUT], []), project_fields=_LONG),
    _row("workflow-opinion-left-out", "workflow", "Late Y 4 is not listed.", bad=["4"],
         kept=([OWN], _KEPT_50), opinions=_CUT_50),
    # Read by an agent's tools.
    _row("agent-get-project", "agent", f"{NAME} uses the unit is 9999.", project=["2027"],
         unit=["9999"], kept=([NAME], []), units=["is 9999"], tools=("get_project",),
         project_fields={"name": NAME, "scale_unit": "is 9999"}),
    _row("agent-get-project-twice", "agent", f"The project is {NAME}.", project=["2027"],
         kept=([NAME, NAME], []), units=_SHOWN_UNIT * 2, tools=("get_project", "get_project"),
         project_fields={"name": NAME}),
    _row("agent-list-my-projects", "agent", f"You have {NAME} and Roads 2028.",
         project=["2027", "2028"], kept=([NAME, "Roads 2028"], []),
         briefs=_BRIEFS, tools=("list_my_projects",)),
    _row("agent-project-past-fiftieth", "agent", "There is also Overflow 2027.", bad=["2027"],
         kept=(_NAMES[:50], []), briefs=_FIFTY_ONE, tools=("list_my_projects",)),
    _row("agent-opinions", "agent", f"{EXPERT} gave 42.00 and is a Hydrologist {PLANTED}.",
         bad=[PLANTED], expert=["41"], kept=([], [EXPERT]),
         opinions=[_expert(EXPERT, f"Hydrologist {PLANTED}")], tools=("get_project_opinions",)),
    _row("agent-refused-tool", "agent", "It is not there.", units=[], project_fields=None,
         tools=("get_project",)),
]
# fmt: on


@pytest.mark.asyncio
class TestNamesInTheNumberCheck:
    """The names and the unit a turn shows the model explain their digits, on their own lines."""

    @pytest.mark.parametrize(
        ("mode", "answer", "bad", "project", "expert", "unit", "kept", "given"), _CASES
    )
    async def test_a_turn_reports_and_keeps_what_the_table_says(
        self, mode, answer, bad, project, expert, unit, kept, given
    ):
        """
        GIVEN a turn in workflow, hybrid or agent mode (the table above: a project name, a
              name that reads as a claim, a unit (after a value, also in a name or an expert's
              name, long, empty, with a currency sign and no letter), a description, expert
              names, positions, a cut name, a tool called twice, a list past the fiftieth, an
              opinion left out of a cut list, a refused tool) whose answer repeats it
        WHEN the turn is answered
        THEN the response lists exactly the ungrounded numbers, the numbers from the project
             name, from an expert's name and from the unit that the table lists, the four
             lists share no number, the warning flag follows the ungrounded list alone, the
             context keeps exactly the names and units the table lists, and an agent's tools
             used are the ones called
        """
        response, ctx = await _answer(mode, answer, **given)

        checks = response.checks
        assert checks.ungrounded_numbers == bad
        assert checks.project_name_numbers == project
        assert checks.expert_name_numbers == expert
        assert checks.scale_unit_numbers == unit
        assert checks.numbers_grounded is (not bad)
        listed = [*bad, *project, *expert, *unit]
        assert len(listed) == len(set(listed))
        shown = (ctx.project_name_copies, ctx.expert_name_copies, ctx.scale_unit_copies)
        assert shown == kept
        if mode == "agent":
            assert response.tools_used == list(dict.fromkeys(given["tools"]))
        if mode == "hybrid":
            ctx.client.get_opinions.assert_not_awaited()

    async def test_a_name_with_a_line_break_still_holds_its_number(self):
        """
        GIVEN a project name that keeps a line break, as a hand-built context can hold it
        WHEN an answer repeats it with other runs of whitespace
        THEN its number is listed as from the project name
        """
        ctx = _ctx()
        ctx.project_name_copies = ["Plan\n2028 Q4"]

        checked = service_module._check_numbers("The Plan  2028\nQ4 is open.", [], ctx)

        assert (checked.ungrounded, checked.project_name) == ([], ["2028"])

    async def test_a_number_in_a_bracket_of_a_name_is_from_the_name_with_hidden_sources(self):
        """
        GIVEN a turn with sources hidden and a project name with a number in brackets
        WHEN an answer repeats the name, whose bracket names no source and stays
        THEN the number is listed as from the project name
        """
        ctx = _ctx()
        ctx.project_name_copies = ["Plan [250]"]

        hidden = service_module._HiddenSources(frozenset({1}), ())
        checked = service_module._check_answer("The Plan [250] is open.", hidden, {1}, [], ctx)

        assert checked.shown == "The Plan [250] is open."
        assert (checked.numbers.ungrounded, checked.numbers.project_name) == ([], ["250"])

    async def test_the_log_record_counts_the_three_copy_lines(self):
        """
        GIVEN a turn whose answer repeats a project name, an expert name and the unit
        WHEN it is answered
        THEN the record carries the three counts, the numbers_grounded flag stays True, and no
             field holds a number, a name or the unit
        """
        with captured_log_records(SERVICE_LOGGER) as records:
            await _answer(
                "workflow",
                f"{NAME} and {EXPERT} gave 42.00 {_PEOPLE}.",
                project_fields={"name": NAME, "scale_unit": _PEOPLE},
                opinions=[_expert(EXPERT)],
            )

        (record,) = records
        assert (record.project_name_number_count, record.expert_name_number_count) == (1, 1)
        assert record.scale_unit_number_count == 1
        assert record.numbers_grounded is True
        assert record.ungrounded_number_count == 0
        texts = [str(value) for value in vars(record).values()]
        assert not any(word in text for text in texts for word in ("Budget", "Expert", "people"))

    @pytest.mark.parametrize(
        ("answer", "ungrounded", "project"),
        [
            pytest.param(
                f"The project {NAME} is open [1].", [], ["2027"], id="copy-beside-a-citation"
            ),
            pytest.param(
                f"{NAME} and 2[1]027 differ.", ["027", "2027"], [], id="real-only-once-shown"
            ),
            pytest.param(f"Budget [1]2027 and {NAME}.", ["2027"], [], id="real-only-while-cited"),
        ],
    )
    async def test_a_turn_with_hidden_sources_reads_the_text_and_the_shown_text(
        self, answer, ungrounded, project
    ):
        """
        GIVEN a turn with sources hidden whose answer cites a source, so that the text and the
              shown text differ (a copy beside the citation; a number outside a copy only once
              the citation is gone; only while it is there)
        WHEN the answer is checked, as written and as the client is shown it
        THEN a number real in either text is ungrounded once and in no name list, and a number
             that only a copy explains in both is listed as from the project name
        """
        ctx = _ctx(chunks=[_chunk()], project_id=PROJECT_ID, result=_result())
        ctx.client.get_project.return_value = _project().model_copy(update={"name": NAME})
        service = AssistantService(_settings(assistant_show_sources=False), _model(_say(answer)))

        response = await service.answer(_request(), ctx)

        assert "[1]" not in response.answer
        assert response.checks.ungrounded_numbers == ungrounded
        assert response.checks.project_name_numbers == project

    async def test_the_streamed_turn_lists_the_name_numbers_as_well(self):
        """
        GIVEN a workflow turn that is prepared and then streamed
        WHEN the answer repeats the project name, an expert name and the unit
        THEN the response lists no ungrounded number and the three numbers, each in its list
        """
        ctx = _ctx(project_id=PROJECT_ID, result=_result(), opinions=[_expert(EXPERT)])
        project = _project().model_copy(update={"name": NAME, "scale_unit": _PEOPLE})
        ctx.client.get_project.return_value = project
        model = _model(_say(f"The project {NAME} and {EXPERT} gave 14.19 {_PEOPLE}."))

        _pieces, response = await _drain(AssistantService(_settings(), model), _request(), ctx)

        assert response.checks.ungrounded_numbers == []
        assert response.checks.project_name_numbers == ["2027"]
        assert response.checks.expert_name_numbers == ["41"]
        assert response.checks.scale_unit_numbers == ["1000"]

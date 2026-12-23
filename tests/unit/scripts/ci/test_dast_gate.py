"""Unit tests for the DAST gate: what blocks, what only warns and what the public output holds."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[4]
PROJECT_ID = "6c1f0a52-7f7e-4a5e-9f0e-0d6a3a8f1b11"


def _load():
    """Import the gate by path, since `.github/dast/` is not a package."""
    spec = importlib.util.spec_from_file_location(
        "dast_gate", ROOT / ".github" / "dast" / "gate.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["dast_gate"] = module
    spec.loader.exec_module(module)
    return module


gate = _load()

SERVER_ERROR = "schemathesis:not_a_server_error:GET /api/v1/projects"
STYLE_SRC = "CSP: style-src unsafe-inline"
SCRIPT_SRC = "CSP: script-src unsafe-inline"
HEALTH = "http://127.0.0.1:8000/api/v1/health"
HEALTH_PRINT = "GET /api/v1/health"
WEB_ROOT = "http://127.0.0.1:8081/"
SCHEMATHESIS_FILE = "schemathesis/json-20261125T000000Z.json"
ZERO = {"blocking": 0, "warnings": 0, "low": 0, "info": 0}
BLOCKED = {**ZERO, "blocking": 1}
LOW_ONLY = {**ZERO, "warnings": 1, "low": 1}
MISSING = object()
FAULT_ROUTE = "/api/v1/dast-control/fault"
FAULT = f"GET {FAULT_ROUTE}"
MISSED = "::error::control run: a scanner did not finish or missed the planted fault"
NOT_STORED = "::warning::DAST reports were not stored, only the totals of this run are left"
WEEKLY_NOT_STORED = (
    "::error::the weekly run could not store its DAST reports, "
    "check the Store step and DAST_REPORTS_TOKEN"
)


def _schemathesis_report(failures: list[Any], **overrides: Any) -> dict[str, Any]:
    """Build a Schemathesis JSON report of a run that finished."""
    report = {
        "complete": True,
        "stop_reason": "completed",
        "operations": {"tested": 25},
        "failures": failures,
    }
    return report | overrides


def _failure(code: str, *operations: str) -> dict[str, Any]:
    """Build one failure group of a Schemathesis report."""
    return {"code": code, "operations": list(operations)}


def _alert(plugin: str, risk: int, uri: str = HEALTH, method: str = "GET", **fields: Any):
    """Build one ZAP alert with one instance; the risk code is a string, as in the report."""
    instance = {"uri": uri, "method": method}
    return {"pluginid": plugin, "riskcode": str(risk), "instances": [instance]} | fields


def _zap_report(*alerts: dict[str, Any]) -> dict[str, Any]:
    """Build a ZAP JSON report with one reached site."""
    return {"site": [{"@name": "http://127.0.0.1:8000", "alerts": list(alerts)}]}


def _clean_run(out: Path, **overrides: Any) -> None:
    """Lay out a run with nothing to report, then apply overrides.

    ``None`` leaves that file out, a string is written as it is, ``rcs`` holds the exit codes.
    """
    spec_paths = {
        f"/api/v1/projects/{PROJECT_ID}/opinions/{{opinion_id}}": {},
        "/api/v1/health": {},
    }
    parts: dict[str, Any] = {
        "schemathesis": _schemathesis_report([]),
        "zap_api": _zap_report(),
        "zap_web": _zap_report(),
        "spec": {"paths": spec_paths},
        "rcs": (0, 0, 0),
    }
    assert overrides.keys() <= parts.keys()
    parts |= overrides
    files = {
        SCHEMATHESIS_FILE: parts["schemathesis"],
        "zap/report.json": parts["zap_api"],
        "zap-web/report.json": parts["zap_web"],
        "zap/openapi.pruned.json": parts["spec"],
    }
    for relative, data in files.items():
        (out / relative).parent.mkdir(parents=True, exist_ok=True)
        if data is not None:
            (out / relative).write_text(data if isinstance(data, str) else json.dumps(data))
    for name, rc in zip(("schemathesis", "zap-api", "zap-web"), parts["rcs"], strict=True):
        if rc is not None:
            (out / f"{name}.rc").write_text(f"{rc}\n")


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Return a function that lays out a run, judges it and returns the detail file."""

    def run_gate(fingerprints: str | None = None, *, lay_out: bool = True, **overrides: Any):
        if lay_out:
            _clean_run(tmp_path, **overrides)
        if fingerprints is None:
            monkeypatch.delenv("DAST_OPEN_FINGERPRINTS", raising=False)
        else:
            monkeypatch.setenv("DAST_OPEN_FINGERPRINTS", fingerprints)
        monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "github_output"))
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "github_summary"))
        gate.main(tmp_path)
        return json.loads((tmp_path / "gate.json").read_text())

    return run_gate


def test_clean_run_does_not_block(run, tmp_path):
    """No failure and no alert leaves nothing to block, and the output says so."""
    assert run()["blocking"] == 0
    assert (tmp_path / "github_output").read_text() == "blocking=0\n"


def test_only_the_blocking_checks_block(run, tmp_path):
    """Server errors, ignored auth and broken object-level authorization block; the rest warn."""
    failures = [
        _failure("ST101", "GET /api/v1/projects"),
        _failure("ST102", "POST /api/v1/projects"),
        _failure("ST401", "GET /api/v1/projects/{project_id}"),
        _failure("ST402", "GET /api/v1/projects/{project_id}"),
        _failure("ST108", "GET /api/v1/projects", "GET /api/v1/projects/{project_id}"),
        _failure("ST103", "GET /api/v1/invitations"),
    ]

    detail = run(schemathesis=_schemathesis_report(failures))

    tool = detail["tools"]["schemathesis"]
    assert tool["blocking"] == [
        "schemathesis:ignored_auth:GET /api/v1/projects/{project_id}",
        SERVER_ERROR,
        "schemathesis:not_a_server_error:POST /api/v1/projects",
        "schemathesis:object_level_authorization:GET /api/v1/projects/{project_id}",
    ]
    assert tool["counts"] == {"blocking": 4, "warnings": 3}
    assert detail["blocking"] == 4
    assert (tmp_path / "github_output").read_text() == "blocking=4\n"


@pytest.mark.parametrize(
    ("overrides", "errored"),
    [
        ({"operations": {"tested": 20, "errored": 3}, "errors": [{"title": "Connection"}]}, 3),
        ({"errors": [{"title": "Timeout", "count": 1}]}, 1),
    ],
    ids=["errored-operations", "errors-list-alone"],
)
def test_errored_schemathesis_operations_are_warnings(run, overrides, errored):
    """Operations Schemathesis could not test are counted and recorded, and do not block."""
    detail = run(schemathesis=_schemathesis_report([], **overrides), rcs=(1, 0, 0))

    tool = detail["tools"]["schemathesis"]
    assert detail["blocking"] == 0
    assert tool["errored"] == errored
    assert tool["counts"] == {"blocking": 0, "warnings": errored}


def test_schemathesis_failure_without_operations_and_odd_codes(run):
    """A failure without operations counts, lowercase codes count and a block is never lowered."""
    failures = [
        _failure("st401"),
        _failure("NOT_A_SERVER_ERROR", "GET /api/v1/projects"),
        _failure("ST101", "GET /api/v1/projects"),
        _failure("not_a_server_error", "GET /api/v1/projects"),
    ]

    tool = run(schemathesis=_schemathesis_report(failures))["tools"]["schemathesis"]

    assert tool["blocking"] == [
        "schemathesis:ignored_auth:<no operation>",
        SERVER_ERROR,
    ]
    assert tool["warnings"] == []


def test_zap_medium_blocks_and_low_only_warns(run):
    """A Medium alert blocks; a Low or Informational one is a warning."""
    uri = f"http://127.0.0.1:8000/api/v1/projects/{PROJECT_ID}/opinions/1"
    medium = run(zap_api=_zap_report(_alert("90022", 2, uri)))["tools"]["zap-api"]
    low = run(zap_api=_zap_report(_alert("100001", 1), _alert("100000", 0)))["tools"]["zap-api"]

    assert medium["blocking"] == ["zap-api:90022:GET /api/v1/projects/{id}/opinions/{id}"]
    assert medium["counts"] == BLOCKED
    assert low["counts"] == {**ZERO, "warnings": 2, "low": 1, "info": 1}


# fmt: off
IGNORE_CASES = [
    ("zap_web", [_alert("10055", 2, WEB_ROOT, name=STYLE_SRC)], []),
    ("zap_web", [_alert("10055", 2, WEB_ROOT, alert=STYLE_SRC)], []),
    ("zap_web", [_alert("10055", 2, WEB_ROOT, name="CSP: style-src unsafe-hashes")],
     ["zap-web:10055:GET /"]),
    ("zap_api", [_alert("10055", 2, WEB_ROOT, name=STYLE_SRC)], ["zap-api:10055:GET <unmatched>"]),
    ("zap_web", [_alert("10055", 2, WEB_ROOT, name=STYLE_SRC.upper()),
                 _alert("10055", 2, WEB_ROOT, name=SCRIPT_SRC, alertRef="10055-1")],
     ["zap-web:10055-1:GET /"]),
]
# fmt: on


@pytest.mark.parametrize(
    ("tool", "alerts", "blocking"),
    IGNORE_CASES,
    ids=["web-style-src", "alert-field", "unsafe-hashes", "api-ignores-nothing", "script-src"],
)
def test_ignore_rule_of_the_web_scan_drops_the_style_src_alert_only(run, tool, alerts, blocking):
    """Plugin 10055 is ignored by rules-web.conf only, and the gate narrows it to style-src."""
    detail = run(**{tool: _zap_report(*alerts)})

    tool_detail = detail["tools"][tool.replace("_", "-")]
    assert tool_detail["blocking"] == blocking
    assert tool_detail["warnings"] == []
    assert detail["blocking"] == len(blocking)


CLIENT_ERROR = "A Client Error response code was returned by the server"
SERVER_ALERT = "A Server Error response code was returned by the server"
ERROR_PRINT = f"zap-api:100000:{HEALTH_PRINT}"


@pytest.mark.parametrize(
    ("risk", "name", "blocking", "warnings"),
    [
        (0, CLIENT_ERROR, [], []),
        (1, CLIENT_ERROR, [], [ERROR_PRINT]),
        (2, CLIENT_ERROR, [ERROR_PRINT], []),
        (1, SERVER_ALERT, [], [ERROR_PRINT]),
        (2, SERVER_ALERT, [ERROR_PRINT], []),
    ],
    ids=[
        "client-dropped",
        "low-client-counted",
        "medium-client-blocks",
        "server-counted",
        "medium-server-blocks",
    ],
)
def test_ignore_rule_of_the_api_scan_drops_the_client_error_alert_only(
    run, risk, name, blocking, warnings
):
    """Plugin 100000 also reports server errors; only an informational client one is by design."""
    alert = _alert("100000", risk, name=name)

    tool = run(zap_api=_zap_report(alert))["tools"]["zap-api"]

    assert tool["blocking"] == blocking
    assert tool["warnings"] == warnings


def _with(key: str, value: Any, base: dict[str, Any]) -> dict[str, Any]:
    """Put a value under a key of a report object, or leave the key out for ``MISSING``."""
    if value is MISSING:
        return {name: item for name, item in base.items() if name != key}
    return base | {key: value}


# Every value of the reports that may be left out, each as the overrides of a run that holds it.
# fmt: off
PLACES = {
    "errors": lambda v: {"schemathesis": _with("errors", v, _schemathesis_report([]))},
    "failures": lambda v: {"schemathesis": _with("failures", v, _schemathesis_report([]))},
    "failure-operations": lambda v: {
        "schemathesis": _schemathesis_report([_with("operations", v, {"code": "ST101"})])
    },
    "operations": lambda v: {"schemathesis": _with("operations", v, _schemathesis_report([]))},
    "tested": lambda v: {
        "schemathesis": _schemathesis_report([], operations=_with("tested", v, {}))
    },
    "errored": lambda v: {
        "schemathesis": _schemathesis_report([], operations=_with("errored", v, {"tested": 3}))
    },
    "site": lambda v: {"zap_api": _with("site", v, {})},
    "alerts": lambda v: {"zap_api": {"site": [_with("alerts", v, {})]}},
    "instances": lambda v: {
        "zap_api": {"site": [{"alerts": [_with("instances", v, {"riskcode": "2"})]}]}
    },
}
# fmt: on
FALSY = ("", 0, False, None)
NOT_A_LIST = (*FALSY, {})
# No None: see ``read_operations`` in the gate.
NOT_A_DICT = ("", 0, False, [])
NOT_A_COUNT = ("", False, None, [], {}, "3", True, 2.5)
WRONG_VALUES = {
    "errors": NOT_A_LIST,
    "failures": NOT_A_LIST,
    "failure-operations": NOT_A_LIST,
    "operations": NOT_A_DICT,
    "tested": NOT_A_COUNT,
    "errored": NOT_A_COUNT,
    "site": NOT_A_LIST,
    "alerts": NOT_A_LIST,
    "instances": NOT_A_LIST,
}


def _unjudgeable_cases():
    """List the runs the gate cannot judge, each with the one fixed reason it must give."""
    shape, no_finish = "report has an unexpected shape", "scan did not finish"
    tools = ("schemathesis", "zap_api", "zap_web")
    report = _schemathesis_report
    # fmt: off
    cases = [
        ({"rcs": (2, 0, 0)}, "unexpected exit code"),
        ({"rcs": (0, 3, 0)}, "unexpected exit code"),
        ({"rcs": (0, 0, 3)}, "unexpected exit code"),
        ({"zap_web": {"site": []}}, "target not reached"),
        ({"schemathesis": report([], stop_reason="server_unavailable")}, no_finish),
        ({"schemathesis": report([], complete=False)}, no_finish),
        ({"schemathesis": report([], operations={"tested": 0})}, no_finish),
        ({"zap_api": {"site": "text"}}, shape),
        ({"zap_api": {"site": [{"alerts": "text"}]}}, shape),
        ({"zap_api": {"site": [{"alerts": [{"instances": "text", "riskcode": "2"}]}]}}, shape),
        ({"zap_web": {"site": [{"alerts": [1]}]}}, shape),
        ({"zap_web": {"site": [1]}}, shape),
        ({"schemathesis": report([], operations=[1])}, shape),
        ({"schemathesis": report("text")}, shape),
        ({"schemathesis": report([1])}, shape),
        ({"schemathesis": report([{"code": "ST101", "operations": 5}])}, shape),
        ({"schemathesis": report([{"code": "ST101", "operations": "GET /x"}])}, shape),
        ({"schemathesis": report([], errors="text")}, shape),
        ({"schemathesis": report([], operations={"tested": 3, "errored": "x"})}, shape),
    ]
    # fmt: on
    cases += [(PLACES[place](v), shape) for place, values in WRONG_VALUES.items() for v in values]
    # An instance is an object: nothing else in its place reads as an alert without one.
    cases += [(PLACES["instances"]([v]), shape) for v in (None, "", 0, [])]
    # A failure states its code, which decides whether it blocks.
    cases += [
        ({"schemathesis": report([_with("code", v, {"operations": ["GET /x"]})])}, shape)
        for v in (MISSING, "", 0, 5, False, None, [], {})
    ]
    # A broken report is the reason even when the exit code is bad too.
    cases += [
        (PLACES[place](v) | {"rcs": rcs}, shape)
        for place, rcs in (("operations", (2, 0, 0)), ("site", (0, 3, 0)))
        for v in WRONG_VALUES[place]
    ]
    cases += [({tool: None}, "report missing") for tool in tools]
    for bad_rc in (None, "x"):
        cases += [
            ({"rcs": tuple(bad_rc if at == i else 0 for i in range(3))}, "unexpected exit code")
            for at in range(3)
        ]
    cases += [
        ({tool: content}, "report unreadable")
        for tool in tools
        for content in ("{not json", "[]", '"text"', "")
    ]
    specs = (None, "not json", "[]", '{"paths": []}', '{"paths": {}}', '{"info": {}}')
    return cases + [({"spec": spec}, "spec missing") for spec in specs]


@pytest.mark.parametrize(("overrides", "reason"), _unjudgeable_cases())
def test_a_scan_that_cannot_be_judged_blocks_alone(run, tmp_path, overrides, reason):
    """A bad exit code, an unfinished scan or an unusable report blocks one tool, never a crash."""
    detail = run(**overrides)

    assert sorted(t["incomplete"] for t in detail["tools"].values()) == ["", "", reason]
    assert detail["blocking"] == 1
    assert (tmp_path / "github_output").read_text() == "blocking=1\n"


# The empty value of each place, with the reason and the blocking count it gives.
EMPTY_VERDICTS = [
    ("errors", [], "", 0),
    ("failures", [], "", 0),
    ("failure-operations", [], "", 1),
    ("operations", {}, "scan did not finish", 1),
    ("tested", 0, "scan did not finish", 1),
    ("errored", 0, "", 0),
    ("site", [], "target not reached", 1),
    ("alerts", [], "", 0),
    ("instances", [], "", 1),
]


EMPTY_CASES = [
    (place, value, reason, blocking)
    for place, empty, reason, blocking in EMPTY_VERDICTS
    for value in (MISSING, empty)
]
EMPTY_CASES.append(("operations", None, "scan did not finish", 1))


@pytest.mark.parametrize(
    ("place", "value", "reason", "blocking"),
    EMPTY_CASES,
    ids=[f"{c[0]}-{'absent' if c[1] is MISSING else repr(c[1])}" for c in EMPTY_CASES],
)
def test_an_absent_key_reads_like_the_empty_value(run, place, value, reason, blocking):
    """A report may leave a key out; the empty value of the right type means the same."""
    detail = run(**PLACES[place](value))

    assert sorted(t["incomplete"] for t in detail["tools"].values()) == ["", "", reason]
    assert detail["tools"]["schemathesis"]["errored"] == 0
    assert detail["blocking"] == blocking


def test_a_run_that_never_loaded_the_schema_keeps_its_reason_and_its_error(run):
    """Schemathesis then writes ``null`` operations, which is not an odd shape."""
    report = _schemathesis_report(
        [],
        complete=False,
        stop_reason="error",
        operations=None,
        errors=[{"title": "Schema Loading Error", "count": 1}],
    )

    detail = run(schemathesis=report, rcs=(2, 0, 0))

    tool = detail["tools"]["schemathesis"]
    assert (tool["incomplete"], tool["errored"]) == ("unexpected exit code", 1)
    assert detail["blocking"] == 1


@pytest.mark.parametrize("rcs", [(1, 0, 0), (0, 1, 0), (0, 0, 1), (0, 2, 0), (0, 0, 2)])
def test_exit_code_one_or_zap_two_with_a_finished_report_is_not_incomplete(run, rcs):
    """Exit code 1 means failed checks or a FAIL rule, ZAP's 2 a WARN rule: the report decides."""
    report = _schemathesis_report([_failure("ST108", "GET /api/v1/projects")])

    detail = run(schemathesis=report, rcs=rcs)

    assert {t["incomplete"] for t in detail["tools"].values()} == {""}
    assert detail["blocking"] == 0


def test_more_than_one_schemathesis_report_is_incomplete(run, tmp_path):
    """One run writes one report, so a second file means the exit code cannot be tied to one."""
    _clean_run(tmp_path)
    (tmp_path / "schemathesis" / "json-20261125T010000Z.json").write_text("{}")

    detail = run(lay_out=False)

    assert detail["tools"]["schemathesis"]["incomplete"] == "more than one report"
    assert detail["blocking"] == 1


def test_output_directory_is_created_when_missing(tmp_path, monkeypatch):
    """With nothing from the scans at all, the gate still writes its detail and blocks."""
    out = tmp_path / "not" / "there"
    monkeypatch.delenv("DAST_OPEN_FINGERPRINTS", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "github_output"))

    gate.main(out)

    detail = json.loads((out / "gate.json").read_text())
    assert detail["blocking"] == 3
    assert {t["incomplete"] for t in detail["tools"].values()} == {"report missing"}
    assert (tmp_path / "github_output").read_text() == "blocking=3\n"


def test_fingerprints_hold_templates_and_never_a_payload(run):
    """Ids become {id}, an unknown API path becomes <unmatched> and web segments become {x}."""
    host = "http://127.0.0.1:8000/api/v1"
    api = _zap_report(
        _alert("40018", 3, f"{host}/pro%27jects/1/opinions/1?q=<script>", "POST"),
        _alert("40018", 3, f"{host}/projects/%27%20OR%201%3D1--/opinions/1?q=<script>"),
        _alert("40018", 3, f"{host}/projects/{PROJECT_ID}/opinions/77?x=1"),
    )
    web = _zap_report(_alert("10038", 2, "http://127.0.0.1:8081/assets/index-AbC123.js?v=<x>"))

    detail = run(zap_api=api, zap_web=web)

    assert detail["tools"]["zap-api"]["blocking"] == [
        "zap-api:40018:GET /api/v1/projects/{id}/opinions/{id}",
        "zap-api:40018:POST <unmatched>",
    ]
    assert detail["tools"]["zap-web"]["blocking"] == ["zap-web:10038:GET /assets/{x}"]


def test_api_template_prefers_literal_segments_and_never_maps_the_root():
    """Of two templates of one length the literal match wins, and `/` fits no template."""
    spec = ["/api/v1/projects/{id}", "/api/v1/projects/mine", "/{id}"]

    assert gate.api_template("/api/v1/projects/mine", spec) == "/api/v1/projects/mine"
    assert gate.api_template("/", spec) == "<unmatched>"


def test_public_output_holds_totals_and_fixed_reasons_only(run, tmp_path, capsys):
    """The log and the step summary carry counts per tool and a fixed reason, nothing else."""
    failures = [_failure("ST101", "GET /api/v1/projects"), _failure("ST108", HEALTH_PRINT)]
    zap_api = _zap_report(_alert("90022", 2))
    incomplete = "(scan incomplete: target not reached)"

    run(
        schemathesis=_schemathesis_report(failures),
        zap_api=zap_api,
        zap_web={"site": [], "note": "secret-looking-text"},
    )

    for text in (capsys.readouterr().out, (tmp_path / "github_summary").read_text()):
        assert "schemathesis: blocking 1, warnings 1" in text
        assert "zap-api: blocking 1, warnings 0, low 0, info 0" in text
        assert f"zap-web: blocking 1, warnings 0, low 0, info 0 {incomplete}" in text
        for secret in ("/api/", "90022", "ST101", "secret-looking-text"):
            assert secret not in text


@pytest.mark.parametrize(
    ("overrides", "totals"),
    [
        ({}, "schemathesis 0 0 finished; zap-api 0 0 finished; zap-web 0 0 finished"),
        (
            {
                "schemathesis": _schemathesis_report(
                    [_failure("ST101", HEALTH_PRINT), _failure("ST108", HEALTH_PRINT)]
                ),
                "zap_api": _zap_report(_alert("90022", 2)),
                "zap_web": _zap_report(_alert("100001", 1, WEB_ROOT)),
            },
            "schemathesis 1 1 finished; zap-api 1 0 finished; zap-web 0 1 finished",
        ),
        (
            {"zap_web": {"site": []}},
            "schemathesis 0 0 finished; zap-api 0 0 finished; zap-web 1 0 incomplete",
        ),
    ],
    ids=["clean", "findings", "incomplete"],
)
def test_totals_go_into_one_notice_and_not_into_the_step_summary(
    run, tmp_path, capsys, overrides, totals
):
    """The log gets one annotation with counts and states, no route, code or reason."""
    run(**overrides)

    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line.startswith("::")] == [
        f"::notice title=DAST totals::{totals}"
    ]
    assert "::notice" not in (tmp_path / "github_summary").read_text()


def test_parsers_and_shipped_rules(tmp_path):
    """Open fingerprints drop blanks and comments, only IGNORE lines count, and the files agree."""
    rules = tmp_path / "rules.conf"
    rules.write_text("# c\n*\tOUTOFSCOPE\t.*logout.*\n10055\tIGNORE\t(x)\n10010\tWARN\t(y)\n")
    dast = ROOT / ".github" / "dast"

    assert gate.open_fingerprints("") == set()
    assert gate.open_fingerprints("\n  \n# note\n a \nb\n") == {"a", "b"}
    assert gate.ignored_plugins(rules) == {"10055"}
    assert gate.ignored_plugins(tmp_path / "missing.conf") == set()
    assert gate.ignored_plugins(dast / "rules-api.conf") == {"10062", "100000"}
    assert gate.ignored_plugins(dast / "rules-web.conf") == {"10055"}


def test_web_files_of_the_frontend_public_folder_keep_their_names():
    """Static files that exist in frontend/public are routes, not variable segments."""
    names = {path.name for path in (ROOT / "frontend" / "public").iterdir() if path.is_file()}

    assert names
    assert names <= gate.WEB_ROUTES


@pytest.mark.parametrize(
    ("risks", "counts"),
    [((2, 1), BLOCKED), ((1, 2), BLOCKED), ((1, 0), LOW_ONLY), ((0, 1), LOW_ONLY),
     ((3, 2, 0), BLOCKED)],
)  # fmt: skip
def test_alerts_sharing_a_fingerprint_keep_the_highest_risk(run, risks, counts):
    """Whatever the order, one fingerprint is one finding with the highest risk seen."""
    detail = run(zap_api=_zap_report(*(_alert("10055", risk) for risk in risks)))

    assert detail["tools"]["zap-api"]["counts"] == counts
    assert detail["blocking"] == counts["blocking"]


def test_alert_references_make_distinct_findings(run):
    """Two alerts of one plugin with different references are two findings, not one."""
    alerts = (_alert("100000", 1, alertRef="100000-1"), _alert("100000", 0, alertRef="100000-2"))

    tool = run(zap_api=_zap_report(*alerts))["tools"]["zap-api"]

    assert tool["warnings"] == [f"zap-api:100000-{n}:{HEALTH_PRINT}" for n in (1, 2)]
    assert tool["counts"] == {"blocking": 0, "warnings": 2, "low": 1, "info": 1}


@pytest.mark.parametrize("instances", [[], None])
def test_alert_without_instances_still_counts(run, instances):
    """An alert with an empty or missing instance list keeps its risk."""
    alerts = [_alert("90022", 2), _alert("100001", 1)]
    for alert in alerts:
        alert.pop("instances")
        if instances is not None:
            alert["instances"] = instances

    tool = run(zap_api=_zap_report(*alerts))["tools"]["zap-api"]

    assert tool["blocking"] == ["zap-api:90022:- <no instance>"]
    assert tool["warnings"] == ["zap-api:100001:- <no instance>"]


@pytest.mark.parametrize(
    "riskcode",
    [None, "", "high", "4", "-1", "2.5", [2], {"a": 1}, MISSING, 2, True, False, 0.5, 1.5, 2.0],
    ids=lambda value: "missing" if value is MISSING else repr(value),
)
def test_unreadable_or_medium_risk_code_blocks(run, riskcode):
    """A risk the gate cannot read is the worst case, and an integer Medium reads like a string."""
    alert = _alert("90022", 1)
    if riskcode is MISSING:
        del alert["riskcode"]
    else:
        alert["riskcode"] = riskcode

    detail = run(zap_api=_zap_report(alert))

    assert detail["tools"]["zap-api"]["blocking"] == [f"zap-api:90022:{HEALTH_PRINT}"]
    assert detail["blocking"] == 1


SERVER_ERROR_REPORT = _schemathesis_report([_failure("ST101", "GET /api/v1/projects")])
# fmt: off
SUPPRESSION_CASES = [
    ("schemathesis", {"schemathesis": SERVER_ERROR_REPORT},
     f"# known\n\n{SERVER_ERROR}\nzap-web:1:GET /\n", {"blocking": 0, "warnings": 0},
     [SERVER_ERROR]),
    ("zap-api", {"zap_api": _zap_report(_alert("90022", 2), _alert("90022", 3))},
     f"zap-api:90022:{HEALTH_PRINT}", ZERO, [f"zap-api:90022:{HEALTH_PRINT}"]),
    ("zap-api", {"zap_api": _zap_report(_alert("100001", 1), _alert("90022", 2, method="POST"))},
     f"zap-api:100001:{HEALTH_PRINT}", {**LOW_ONLY, "blocking": 1}, []),
    ("zap-web", {"zap_web": {"site": []}}, "zap-web:incomplete\nzap-web:10055:GET /", BLOCKED, []),
]
# fmt: on


@pytest.mark.parametrize(
    ("tool", "overrides", "listed", "counts", "suppressed"),
    SUPPRESSION_CASES,
    ids=["schemathesis-listed", "zap-medium-dropped-once", "zap-low-unchanged", "incomplete-stays"],
)
def test_suppression_reaches_blocking_findings_only(
    run, tool, overrides, listed, counts, suppressed
):
    """A listed Medium drops once; a listed Low and an incomplete scan stay as they are."""
    detail = run(listed, **overrides)["tools"][tool]

    assert detail["suppressed"] == suppressed
    assert detail["counts"] == counts


def test_two_sites_in_one_report_are_both_read(run):
    """A ZAP report can hold several sites; alerts of each one count."""
    sites = [
        _zap_report(_alert(plugin, 2, "http://x/a"))["site"][0] for plugin in ("10038", "10096")
    ]

    detail = run(zap_web={"site": sites})

    assert detail["tools"]["zap-web"]["blocking"] == [
        "zap-web:10038:GET /{x}",
        "zap-web:10096:GET /{x}",
    ]


def _dast_job() -> dict[str, Any]:
    """Read the job of the DAST workflow."""
    yaml = pytest.importorskip("yaml", reason="the docs extra supplies PyYAML")
    workflow = (ROOT / ".github" / "workflows" / "dast.yml").read_text(encoding="utf-8")
    return yaml.safe_load(workflow)["jobs"]["dast"]


@pytest.fixture
def last_step(tmp_path, tmp_path_factory):
    """Return a function that runs the last step of dast.yml on what the gate left behind.

    It gives the exit code of the step and its ``::error::`` and ``::warning::`` lines.
    """
    bash = shutil.which("bash")
    if not bash or not shutil.which("jq"):
        pytest.skip("the step runs in `bash` and reads gate.json with `jq`")
    job_dir = tmp_path_factory.mktemp("job")
    (job_dir / "dast-out").symlink_to(tmp_path)

    def run_step(
        *, control: bool, pushed: str = "ok", event: str = "pull_request"
    ) -> tuple[int, list[str]]:
        step = _dast_job()["steps"][-1]
        (job_dir / "step.sh").write_text(step["run"])
        output = tmp_path / "github_output"
        blocking = output.read_text().strip() if output.exists() else ""
        env = {name: value for name, value in step["env"].items() if "${{" not in value} | {
            "PATH": os.environ["PATH"],
            "CONTROL": "true" if control else "false",
            "BLOCKING": blocking.removeprefix("blocking="),
            "PUSHED": pushed,
            "EVENT_NAME": event,
        }
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell; the workflow's own step
            [bash, "-e", "step.sh"],
            cwd=job_dir,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        lines = done.stdout.splitlines()
        return done.returncode, [x for x in lines if x.startswith(("::error::", "::warning::"))]

    return run_step


def _findings(schemathesis: str = FAULT, zap: str = FAULT) -> dict[str, Any]:
    """Overrides of a run where each API scan blocks on one operation, none when it is empty."""
    failures = [_failure("ST101", schemathesis)] if schemathesis else []
    alerts = []
    if zap:
        method, path = zap.split()
        alerts = [_alert("10098", 2, f"http://127.0.0.1:8000{path}", method)]
    paths = (FAULT_ROUTE, f"{FAULT_ROUTE}/x", "/api/v1/health")
    return {
        "schemathesis": _schemathesis_report(failures),
        "zap_api": _zap_report(*alerts),
        "spec": {"paths": {path: {} for path in paths}},
    }


UNFINISHED = _schemathesis_report([_failure("ST101", FAULT)], complete=False)
WEB_FINDING = _zap_report(_alert("10038", 2, WEB_ROOT))
# fmt: off
CONTROL_CASES = {
    "both-on-the-route": (_findings(), []),
    "web-finding-besides": (_findings() | {"zap_web": WEB_FINDING}, []),
    "schemathesis-missed": (_findings(schemathesis=""), [MISSED]),
    "zap-api-missed": (_findings(zap=""), [MISSED]),
    "other-routes-only": (_findings(HEALTH_PRINT, HEALTH_PRINT), [MISSED]),
    "only-schemathesis-on-the-route": (_findings(FAULT, HEALTH_PRINT), [MISSED]),
    "only-zap-api-on-the-route": (_findings(HEALTH_PRINT, FAULT), [MISSED]),
    "longer-route": (_findings(f"{FAULT}/x", f"{FAULT}/x"), [MISSED]),
    "other-method": (_findings(f"POST {FAULT_ROUTE}", f"POST {FAULT_ROUTE}"), [MISSED]),
    "schemathesis-unfinished": (_findings() | {"schemathesis": UNFINISHED}, [MISSED]),
    "zap-api-unfinished": (_findings() | {"rcs": (0, 3, 0)}, [MISSED]),
}
NORMAL_CASES = {
    "clean": ({}, "ok", []),
    "findings": (_findings(HEALTH_PRINT, HEALTH_PRINT), "ok", ["::error::DAST blocking items: 2"]),
    "planted-route": (_findings(), "ok", ["::error::DAST blocking items: 2"]),
    "not-stored": ({}, "failed", [NOT_STORED]),
    "findings-not-stored": (
        _findings(HEALTH_PRINT, HEALTH_PRINT),
        "failed",
        ["::error::DAST blocking items: 2", NOT_STORED],
    ),
}
# fmt: on


@pytest.mark.parametrize(("overrides", "errors"), CONTROL_CASES.values(), ids=CONTROL_CASES)
def test_control_run_passes_only_when_both_api_scans_report_the_planted_fault(
    run, last_step, overrides, errors
):
    """Each API scan has to finish and to block on the planted route."""
    run(**overrides)

    assert last_step(control=True) == (int(bool(errors)), errors)


@pytest.mark.parametrize(
    "detail", [None, '{"blocking": null, "tools": {}}'], ids=["no-gate-file", "placeholder"]
)
def test_control_run_without_a_judged_detail_fails(last_step, tmp_path, detail):
    """No gate.json, or the stand-in the store step writes, is not a catch."""
    if detail:
        (tmp_path / "gate.json").write_text(detail)

    assert last_step(control=True) == (1, [MISSED])


@pytest.mark.parametrize("pushed", ["failed", ""])
@pytest.mark.parametrize(
    ("overrides", "code", "lines"),
    [(_findings(), 0, [NOT_STORED]), (_findings(zap=""), 1, [MISSED, NOT_STORED])],
    ids=["caught", "missed"],
)
def test_control_run_with_unstored_reports_is_judged_by_the_scans(
    run, last_step, overrides, code, lines, pushed
):
    """A lost store gives a warning and changes no verdict."""
    run(**overrides)

    assert last_step(control=True, pushed=pushed) == (code, lines)


@pytest.mark.parametrize(("overrides", "pushed", "errors"), NORMAL_CASES.values(), ids=NORMAL_CASES)
def test_normal_run_fails_on_blocking_items_only(run, last_step, overrides, pushed, errors):
    """On a pull request any blocking item fails, and a lost store only warns."""
    run(**overrides)

    code = int(any(line.startswith("::error::") for line in errors))
    assert last_step(control=False, pushed=pushed) == (code, errors)


SCANS = {
    "clean": ({}, []),
    "findings": (_findings(HEALTH_PRINT, HEALTH_PRINT), ["::error::DAST blocking items: 2"]),
}


@pytest.mark.parametrize("pushed", ["failed", ""])
@pytest.mark.parametrize(("overrides", "verdict"), SCANS.values(), ids=SCANS)
def test_weekly_run_with_unstored_reports_fails_after_the_verdict(
    run, last_step, overrides, verdict, pushed
):
    """Nobody reads a green weekly run, so a lost store fails it."""
    run(**overrides)

    done = last_step(control=False, pushed=pushed, event="schedule")

    assert done == (1, [*verdict, WEEKLY_NOT_STORED])


@pytest.mark.parametrize(("overrides", "verdict"), SCANS.values(), ids=SCANS)
def test_weekly_run_with_stored_reports_is_judged_by_the_scans(run, last_step, overrides, verdict):
    """A weekly run that stored its reports keeps the verdict of its scans."""
    run(**overrides)

    done = last_step(control=False, event="schedule")

    assert done == (int(bool(verdict)), verdict)


@pytest.mark.parametrize("event", ["workflow_dispatch", "pull_request"])
def test_other_runs_with_unstored_reports_only_warn(run, last_step, event):
    """A run started by hand or by a pull request is read by whoever started it."""
    run()

    assert last_step(control=False, pushed="failed", event=event) == (0, [NOT_STORED])


def test_normal_run_without_a_gate_verdict_fails(last_step):
    """A gate that wrote no number counts as unknown, never as zero."""
    assert last_step(control=False) == (1, ["::error::DAST blocking items: unknown"])


def test_last_step_reads_the_gate_and_the_store_step():
    """The verdict comes from the outputs of the two earlier steps and always runs."""
    job = _dast_job()
    steps = job["steps"]
    by_id = {step["id"]: step for step in steps[:-1] if "id" in step}

    assert steps[-1]["env"]["BLOCKING"] == "${{ steps.gate.outputs.blocking }}"
    assert steps[-1]["env"]["PUSHED"] == "${{ steps.reports.outputs.push }}"
    assert steps[-1]["env"]["EVENT_NAME"] == "${{ github.event_name }}"
    assert steps[-1]["if"] == "always()"
    assert ".github/dast/gate.py" in by_id["gate"]["run"]
    assert 'echo "push=ok" >> "$GITHUB_OUTPUT"' in by_id["reports"]["run"]
    assert job["env"]["CONTROL"] == "${{ inputs.control == true }}"


def test_control_run_looks_for_the_route_the_control_app_plants():
    """The route is read from the source, since importing it changes the shared application."""
    source = (ROOT / ".github" / "dast" / "control_app.py").read_text()

    routes = re.findall(r'@app\.(\w+)\("([^"]+)"', source)

    assert routes == [("get", _dast_job()["steps"][-1]["env"]["FAULT_ROUTE"])]

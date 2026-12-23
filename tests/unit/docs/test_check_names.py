"""Unit tests for the names of the checks that the workflows report on a pull request.

GitHub shows a job under its `name`, and a job of a called workflow under
`<caller name> / <called job name>`. The first part of that name is the group of the check.
"""

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml", reason="the docs extra supplies PyYAML")

ROOT = Path(__file__).resolve().parents[3]
GROUPS = ("Quality", "Tests", "Dependencies", "SAST", "DAST", "PR")
REQUIRED = {
    "Check": {"dev", "prod"},
    "PR / Merge guard": {"dev", "prod"},
    "PR / Promotion chain": {"prod"},
    "SAST / Semgrep": {"dev", "prod"},
}


def _pull_request_checks() -> list[tuple[str, dict]]:
    """Each check that a pull request triggers, with the config of the trigger."""
    checks = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        # PyYAML reads the key `on` as the boolean True.
        on = workflow[True]
        if isinstance(on, str):
            on = [on]
        if isinstance(on, list):
            on = dict.fromkeys(on)
        events = [event for event in ("pull_request", "pull_request_target") if event in on]
        if not events:
            continue
        trigger = on[events[0]] or {}
        for job in workflow["jobs"].values():
            if "uses" not in job:
                checks.append((job["name"], trigger))
                continue
            called = yaml.safe_load((ROOT / job["uses"]).read_text(encoding="utf-8"))
            checks += [
                (f"{job['name']} / {inner['name']}", trigger) for inner in called["jobs"].values()
            ]
    return checks


def test_every_check_but_check_starts_with_a_group() -> None:
    """A check name begins with one of the groups; `Check` collects the others."""
    prefixes = tuple(f"{group} / " for group in GROUPS)

    ungrouped = [name for name, _ in _pull_request_checks() if not name.startswith(prefixes)]

    assert ungrouped == ["Check"]


@pytest.mark.parametrize("required", REQUIRED)
def test_required_check_belongs_to_exactly_one_job(required: str) -> None:
    """Each name that branch protection requires is reported by one job on those branches.

    Branch protection waits forever for a name that no job reports, so a rename here has to
    go together with the branch settings.
    """
    triggers = [trigger for name, trigger in _pull_request_checks() if name == required]

    assert len(triggers) == 1
    assert REQUIRED[required] <= set(triggers[0].get("branches", REQUIRED[required]))
    assert not {"branches-ignore", "paths", "paths-ignore"} & set(triggers[0])
    default_types = {"opened", "synchronize", "reopened"}
    assert default_types <= set(triggers[0].get("types", default_types))

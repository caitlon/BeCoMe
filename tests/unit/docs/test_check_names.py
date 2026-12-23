"""Unit tests for the names of the checks that the workflows report on a pull request.

GitHub shows a job under its `name`, and a job of a called workflow under
`<caller name> / <called job name>`. The first part of that name is the group of the check.
"""

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml", reason="the docs extra supplies PyYAML")

ROOT = Path(__file__).resolve().parents[3]
GROUPS = ("Quality", "Tests", "Dependencies", "SAST", "DAST", "PR")
REQUIRED = ("Check", "PR / Merge guard", "PR / Promotion chain", "SAST / Semgrep")


def _pull_request_check_names() -> list[str]:
    """Names of the checks of every workflow that a pull request triggers."""
    names = []
    for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        # PyYAML reads the key `on` as the boolean True.
        if not {"pull_request", "pull_request_target"} & set(workflow[True]):
            continue
        for job in workflow["jobs"].values():
            if "uses" not in job:
                names.append(job["name"])
                continue
            called = yaml.safe_load((ROOT / job["uses"]).read_text(encoding="utf-8"))
            names += [f"{job['name']} / {inner['name']}" for inner in called["jobs"].values()]
    return names


def test_every_check_but_check_starts_with_a_group() -> None:
    """A check name begins with one of the groups; `Check` collects the others."""
    prefixes = tuple(f"{group} / " for group in GROUPS)

    ungrouped = [name for name in _pull_request_check_names() if not name.startswith(prefixes)]

    assert ungrouped == ["Check"]


@pytest.mark.parametrize("required", REQUIRED)
def test_required_check_belongs_to_exactly_one_job(required: str) -> None:
    """Each name that branch protection requires is reported by one job.

    Branch protection waits forever for a name that no job reports, so a rename here has to
    go together with the branch settings.
    """
    assert _pull_request_check_names().count(required) == 1

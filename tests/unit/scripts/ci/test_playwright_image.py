"""Unit tests for `scripts/ci/playwright-image.sh pull`: the retry loop and its time limit.

The real script runs with a stub `docker` and a stub `node` first on PATH, so no test pulls
the 1 GB image. The repo's network guard does not see child processes, which is why every run
first checks that `docker` resolves to the stub.
"""

import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import NamedTuple

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "ci" / "playwright-image.sh"
IMAGE = "mcr.microsoft.com/playwright:v1.65.2-noble"
# Three attempts of 1 s limit and 1 s kill-after, no pauses, plus slack for process startup.
WORST_CASE_SECONDS = 15

pytestmark = pytest.mark.skipif(
    shutil.which("timeout") is None, reason="the script needs `timeout` (GNU or BSD) on PATH"
)

DOCKER_STUB = """#!/bin/sh
echo "$*" >> "$STUB_DOCKER_LOG"
counter="$STUB_DOCKER_LOG.count"
n=$(( $(cat "$counter" 2>/dev/null || echo 0) + 1 ))
echo "$n" > "$counter"
word=$(echo "$STUB_DOCKER_PLAN" | awk -v n="$n" '{ print (n <= NF ? $n : $NF) }')
case "$word" in
  ok) exit 0 ;;
  fail) exit 1 ;;
  hang) exec sleep 600 ;;
  stubborn) trap '' TERM; exec sleep 600 ;;
esac
echo "unknown plan word: $word" >&2
exit 99
"""
NODE_STUB = """#!/bin/sh
echo 1.65.2
"""


class Pull(NamedTuple):
    """Outcome of one run of the script."""

    process: subprocess.CompletedProcess[str]
    docker_calls: list[str]
    elapsed: float


@pytest.fixture
def stub_env(tmp_path: Path) -> dict[str, str]:
    """Environment with stub `docker` and `node` first on PATH and small pull knobs."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("docker", DOCKER_STUB), ("node", NODE_STUB)):
        stub = bin_dir / name
        stub.write_text(body, encoding="utf-8")
        stub.chmod(0o755)
    env = dict(os.environ)
    env["PATH"] = str(bin_dir) + os.pathsep + os.environ["PATH"]
    env["STUB_DOCKER_LOG"] = str(tmp_path / "docker.log")
    env.update(
        PLAYWRIGHT_PULL_ATTEMPTS="3",
        PLAYWRIGHT_PULL_TIMEOUT="1",
        PLAYWRIGHT_PULL_KILL_AFTER="1",
        PLAYWRIGHT_PULL_PAUSE="0",
    )
    return env


def _pull(env: dict[str, str], plan: str, **knobs: str) -> Pull:
    """Run `playwright-image.sh pull` with the stub docker following `plan`."""
    env = {**env, "STUB_DOCKER_PLAN": plan, **knobs}
    stub = Path(env["PATH"].split(os.pathsep)[0]) / "docker"
    assert shutil.which("docker", path=env["PATH"]) == str(stub), "docker is not the stub"
    started = time.monotonic()
    process = subprocess.run(  # noqa: S603 - fixed argv, no shell; docker and node are stubs
        [str(SCRIPT), "pull"], env=env, capture_output=True, text=True, timeout=60, check=False
    )
    elapsed = time.monotonic() - started
    log = Path(env["STUB_DOCKER_LOG"])
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return Pull(process, calls, elapsed)


def test_every_attempt_hangs_fails_within_the_limits(stub_env: dict[str, str]) -> None:
    """GIVEN a registry that never answers, WHEN pulling, THEN each attempt is cut and the run fails."""
    result = _pull(stub_env, "hang")

    assert result.process.returncode == 1
    assert result.elapsed < WORST_CASE_SECONDS
    assert len(result.docker_calls) == 3
    assert result.process.stdout.count("timed out after 1s") == 3
    assert f"ERROR: could not pull {IMAGE} in 3 attempts." in result.process.stderr


def test_attempt_ignoring_sigterm_is_killed_after_the_grace_period(
    stub_env: dict[str, str],
) -> None:
    """GIVEN a pull that ignores SIGTERM, WHEN pulling, THEN SIGKILL ends it and the run fails."""
    result = _pull(stub_env, "stubborn")

    assert result.process.returncode == 1
    assert result.elapsed < WORST_CASE_SECONDS
    assert len(result.docker_calls) == 3
    assert result.process.stdout.count("timed out after 1s") == 3
    assert "ERROR: could not pull" in result.process.stderr


def test_slow_attempts_are_retried_until_one_succeeds(stub_env: dict[str, str]) -> None:
    """GIVEN two hanging attempts and a good third, WHEN pulling, THEN the run succeeds."""
    result = _pull(stub_env, "hang hang ok")

    assert result.process.returncode == 0
    assert len(result.docker_calls) == 3
    assert result.process.stdout.count("timed out after 1s") == 2
    assert "Pull attempt 3/3 succeeded after" in result.process.stdout
    assert "ERROR" not in result.process.stderr


def test_failed_attempt_is_reported_with_its_exit_code_and_retried(
    stub_env: dict[str, str],
) -> None:
    """GIVEN a pull that fails once, WHEN pulling, THEN the exit code is logged and it retries."""
    result = _pull(stub_env, "fail ok")

    assert result.process.returncode == 0
    assert len(result.docker_calls) == 2
    assert "Pull attempt 1/3 failed with exit code 1 after" in result.process.stdout
    assert "Pull attempt 2/3 succeeded after" in result.process.stdout


def test_first_attempt_success_pulls_the_pinned_image_once(stub_env: dict[str, str]) -> None:
    """GIVEN a healthy registry, WHEN pulling, THEN docker pull runs once on the pinned tag."""
    result = _pull(stub_env, "ok")

    assert result.process.returncode == 0
    assert result.docker_calls == [f"pull {IMAGE}"]
    assert f"Pull attempt 1/3 of {IMAGE}, limit 1s" in result.process.stdout


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("PLAYWRIGHT_PULL_ATTEMPTS", "0"),
        ("PLAYWRIGHT_PULL_TIMEOUT", "abc"),
        ("PLAYWRIGHT_PULL_KILL_AFTER", "0"),
        ("PLAYWRIGHT_PULL_PAUSE", "-1"),
    ],
)
def test_invalid_knob_is_refused_before_docker_runs(
    stub_env: dict[str, str], variable: str, value: str
) -> None:
    """GIVEN a malformed knob, WHEN pulling, THEN the script exits 2 naming it and never calls docker."""
    result = _pull(stub_env, "ok", **{variable: value})

    assert result.process.returncode == 2
    assert variable in result.process.stderr
    assert f"'{value}'" in result.process.stderr
    assert result.docker_calls == []

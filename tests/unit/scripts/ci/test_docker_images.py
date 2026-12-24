"""Unit tests for the scripts that give CI its container images, and for the jobs that use them.

`docker-mirror.sh` and `start-postgres.sh` run with stub `docker`, `sudo`, `systemctl` and `sleep`
first on PATH, so no test reaches a daemon or a registry.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPTS = ROOT / "scripts" / "ci"
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
MIRROR = "https://mirror.gcr.io"

needs_jq = pytest.mark.skipif(shutil.which("jq") is None, reason="the mirror script needs jq")
needs_timeout = pytest.mark.skipif(
    shutil.which("timeout") is None, reason="the pull runs through the host's `timeout`"
)

# `docker info` prints $STUB_MIRRORS, `docker exec` succeeds from call $STUB_READY_AT on and
# `docker pull` from call $STUB_PULL_AT on.
DOCKER_STUB = """#!/bin/sh
echo "docker $*" >> "$STUB_LOG"
case "$1" in
  info) echo "$STUB_MIRRORS" ;;
  exec) [ "$(grep -c '^docker exec' "$STUB_LOG")" -ge "$STUB_READY_AT" ] ;;
  pull) [ "$(grep -c '^docker pull' "$STUB_LOG")" -ge "$STUB_PULL_AT" ] ;;
  logs) echo "the last words of the server" ;;
  run) exit "${STUB_RUN_EXIT:-0}" ;;
esac
"""
STUBS = {
    "docker": DOCKER_STUB,
    "sudo": '#!/bin/sh\nexec "$@"\n',
    "systemctl": '#!/bin/sh\necho "systemctl $*" >> "$STUB_LOG"\n',
    "sleep": "#!/bin/sh\nexit 0\n",
}


@pytest.fixture
def stub_env(tmp_path: Path) -> dict[str, str]:
    """Environment with the stubs first on PATH and the daemon's config in tmp_path."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in STUBS.items():
        (bin_dir / name).write_text(body, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    env = {
        **os.environ,
        "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"],
        "STUB_LOG": str(tmp_path / "calls.log"),
        "STUB_MIRRORS": f'["{MIRROR}/"]',
        "STUB_READY_AT": "1",
        "STUB_PULL_AT": "1",
        "DOCKER_DAEMON_CONFIG": str(tmp_path / "docker" / "daemon.json"),
    }
    for name in STUBS:
        assert shutil.which(name, path=env["PATH"]) == str(bin_dir / name), f"{name} is no stub"
    return env


def _run(env: dict[str, str], script: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run one script of scripts/ci against the stubs."""
    return subprocess.run(  # noqa: S603 - fixed argv, no shell; the commands it calls are stubs
        [str(SCRIPTS / script), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _calls(env: dict[str, str]) -> list[str]:
    """Return the commands the stubs were called with, in order."""
    return Path(env["STUB_LOG"]).read_text(encoding="utf-8").splitlines()


@needs_jq
@pytest.mark.parametrize(
    ("existing", "mirrors"),
    [
        (None, [MIRROR]),
        ({"exec-opts": ["native.cgroupdriver=cgroupfs"]}, [MIRROR]),
        (
            {"registry-mirrors": ["https://other.example", MIRROR]},
            [MIRROR, "https://other.example"],
        ),
    ],
)
def test_mirror_joins_the_settings_of_the_daemon(
    stub_env: dict[str, str], existing: dict[str, Any] | None, mirrors: list[str]
) -> None:
    """GIVEN a daemon with or without a config, WHEN setting the mirror, THEN it comes first, the
    other settings and mirrors stay, and the daemon is reloaded, not restarted."""
    config = Path(stub_env["DOCKER_DAEMON_CONFIG"])
    if existing is not None:
        config.parent.mkdir()
        config.write_text(json.dumps(existing), encoding="utf-8")

    result = _run(stub_env, "docker-mirror.sh")

    assert result.returncode == 0, result.stderr
    written = json.loads(config.read_text(encoding="utf-8"))
    assert written == {**(existing or {}), "registry-mirrors": mirrors}
    systemctl = [call for call in _calls(stub_env) if call.startswith("systemctl")]
    assert systemctl == ["systemctl reload docker"]


@needs_jq
def test_daemon_that_ignores_the_mirror_fails_the_step(stub_env: dict[str, str]) -> None:
    """GIVEN a daemon that reports no mirror, WHEN setting it, THEN the script fails and says so."""
    result = _run({**stub_env, "STUB_MIRRORS": "null"}, "docker-mirror.sh")

    assert result.returncode == 1
    assert "did not take the registry mirror" in result.stderr


@needs_timeout
def test_postgres_is_pulled_started_and_waited_for(stub_env: dict[str, str]) -> None:
    """GIVEN a server that answers the third time, WHEN starting it, THEN the script waits for it."""
    env = {**stub_env, "STUB_READY_AT": "3"}
    result = _run(env, "start-postgres.sh", "postgres:x@sha256:abc", "some_db")

    assert result.returncode == 0, result.stderr
    pull, tag, run, *checks = _calls(stub_env)
    assert pull == "docker pull postgres:x@sha256:abc"
    assert tag == "docker tag postgres:x@sha256:abc postgres:x"
    assert run.startswith("docker run -d ")
    assert run.endswith(" --pull never postgres:x")
    assert "-p 5432:5432" in run
    assert "POSTGRES_DB=some_db" in run
    assert len(checks) == 3
    assert all("pg_isready -q -h 127.0.0.1" in check for check in checks)


@needs_timeout
def test_postgres_that_never_answers_fails_with_its_log(stub_env: dict[str, str]) -> None:
    """GIVEN a server that never answers, WHEN starting it, THEN the step fails and shows its log."""
    result = _run({**stub_env, "STUB_READY_AT": "99"}, "start-postgres.sh", "postgres:x", "some_db")

    assert result.returncode == 1
    assert "did not answer" in result.stderr
    assert "the last words of the server" in result.stderr


@needs_timeout
def test_official_image_comes_from_the_second_registry_when_the_first_refuses(
    stub_env: dict[str, str],
) -> None:
    """GIVEN a registry that refuses, WHEN pulling an official image, THEN the next attempt asks
    the other registry and the image gets its plain name."""
    result = _run({**stub_env, "STUB_PULL_AT": "2"}, "pull-image.sh", "postgres:x@sha256:abc")

    assert result.returncode == 0, result.stderr
    other = "public.ecr.aws/docker/library/postgres:x@sha256:abc"
    assert _calls(stub_env) == [
        "docker pull postgres:x@sha256:abc",
        f"docker pull {other}",
        f"docker tag {other} postgres:x",
    ]


@needs_timeout
def test_image_with_an_owner_is_retried_under_its_own_name(stub_env: dict[str, str]) -> None:
    """GIVEN a registry that refuses twice, WHEN pulling an image that is not an official one,
    THEN every attempt asks for the same name and nothing is tagged."""
    result = _run({**stub_env, "STUB_PULL_AT": "3"}, "pull-image.sh", "owner/name:x")

    assert result.returncode == 0, result.stderr
    assert _calls(stub_env) == ["docker pull owner/name:x"] * 3


@needs_timeout
def test_base_images_of_a_dockerfile_are_pulled_once_each(
    stub_env: dict[str, str], tmp_path: Path
) -> None:
    """GIVEN a Dockerfile with a repeated base, WHEN pulling its bases, THEN each comes once, and
    an image named only by COPY --from is left to the build."""
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text(
        "FROM b:1 AS build\nCOPY --from=ghcr.io/x/y /z /z\nFROM o/a:2@sha256:abc\nFROM b:1 AS run\n",
        encoding="utf-8",
    )

    result = _run(stub_env, "pull-base-images.sh", str(dockerfile))

    assert result.returncode == 0, result.stderr
    pulls = [call for call in _calls(stub_env) if call.startswith("docker pull")]
    assert pulls == ["docker pull b:1", "docker pull o/a:2@sha256:abc"]


def test_python_job_pulls_the_image_the_origin_lock_tests_run() -> None:
    """GIVEN the job of the Python tests, WHEN reading its pull step, THEN it names their image."""
    tests = (ROOT / "tests/integration/test_frontend_origin_lock.py").read_text(encoding="utf-8")
    [image] = re.findall(r'^_NGINX_IMAGE = "(.+)"$', tests, re.MULTILINE)
    steps = _jobs(ROOT / ".github" / "workflows" / "ci.yml")["python-tests"]["steps"]

    assert f"scripts/ci/pull-image.sh {image}" in [step.get("run") for step in steps]


def _jobs(workflow: Path) -> dict[str, Any]:
    """Return the jobs of a workflow."""
    yaml = pytest.importorskip("yaml", reason="the docs extra supplies PyYAML")
    jobs: dict[str, Any] = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]
    return jobs


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda path: path.name)
def test_no_job_has_an_image_pulled_before_its_first_step(workflow: Path) -> None:
    """GIVEN a workflow, WHEN reading its jobs, THEN none has a `services:` or `container:` image,
    which neither the mirror nor the retries reach."""
    for name, job in _jobs(workflow).items():
        assert "services" not in job, name
        assert "container" not in job, name


def test_the_mirror_is_set_before_the_first_docker_hub_image() -> None:
    """GIVEN the jobs that use a Docker Hub image, WHEN reading their steps, THEN each sets the
    mirror first."""
    uses_an_image = re.compile(
        r"start-postgres\.sh|/pull-(?:base-)?images?\.sh|docker (?:build|buildx|compose|pull|run)"
        r"|check-prerender\.sh --docker|pytest tests/unit/"
    )
    found = set()
    for workflow in WORKFLOWS:
        for name, job in _jobs(workflow).items():
            runs = [str(step.get("run", "")) for step in job.get("steps", [])]
            users = [index for index, run in enumerate(runs) if uses_an_image.search(run)]
            if not users:
                continue
            found.add(f"{workflow.name}:{name}")
            mirrors = [index for index, run in enumerate(runs) if "docker-mirror.sh" in run]
            assert mirrors, f"{workflow.name}: {name} sets no mirror"
            assert mirrors[0] < users[0], f"{workflow.name}: {name} sets the mirror too late"

    assert found == {
        "ci.yml:python-tests",
        "ci.yml:frontend-tests",
        "ci.yml:backend-e2e",
        "ci.yml:e2e-shard",
        "dast.yml:dast",
        "image-scan.yml:scan",
        "regen-snapshots.yml:regen",
        "semgrep.yml:semgrep",
    }


@pytest.mark.parametrize("scan_exit", ["0", "1", "2"])
def test_semgrep_gets_the_pull_request_and_its_exit_code_is_passed_on(
    stub_env: dict[str, str], tmp_path: Path, scan_exit: str
) -> None:
    """GIVEN the step that scans, WHEN it runs, THEN the container gets the checkout, the event
    file, the GITHUB_ variables and the token by name, and the step ends with its exit code."""
    job = _jobs(ROOT / ".github" / "workflows" / "semgrep.yml")["semgrep"]
    [step] = [step for step in job["steps"] if step.get("id") == "scan"]
    output = tmp_path / "output"
    env = {
        **{name: value for name, value in stub_env.items() if not name.startswith("GITHUB_")},
        "STUB_RUN_EXIT": scan_exit,
        "SEMGREP_IMAGE": job["env"]["SEMGREP_IMAGE"],
        "SEMGREP_APP_TOKEN": "the-token-itself",
        "GITHUB_ACTIONS": "true",
        "GITHUB_EVENT_PATH": "/event.json",
        "GITHUB_OUTPUT": str(output),
    }

    result = subprocess.run(  # noqa: S603 - the step's own script; docker is a stub
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],  # noqa: S607
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == int(scan_exit), result.stderr
    assert output.read_text(encoding="utf-8") == f"exit_code={scan_exit}\n"
    [call] = _calls(stub_env)
    assert f"-v {tmp_path.resolve()}:/src " in call
    assert "-v /event.json:/event.json:ro " in call
    assert "-e SEMGREP_APP_TOKEN " in call
    assert "the-token-itself" not in call
    assert "--env=GITHUB_ACTIONS " in call
    assert "--env=GITHUB_EVENT_PATH " in call
    assert call.endswith(f" {env['SEMGREP_IMAGE']} semgrep ci --json-output=semgrep.json")

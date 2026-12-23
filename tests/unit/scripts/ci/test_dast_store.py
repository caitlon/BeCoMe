"""Unit tests for the step of dast.yml that stores the reports, against a local bare repository."""

import base64
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[4]
URL = "https://github.com/caitlon/become-dast-reports.git"
TOKEN = "dummy-reports-token"  # pragma: allowlist secret
STORED = "reports: stored"
GIVEN_UP = "reports: not stored after 10 attempts"
# A new file for each push of the run, so a rival never finds its commit already made.
EACH_PUSH = 'rival/$(wc -l < "$RUNNER_TEMP/pushes" | tr -d " ")'


def _step() -> dict[str, Any]:
    """Read the step of the DAST workflow that stores the reports."""
    yaml = pytest.importorskip("yaml", reason="the docs extra supplies PyYAML")
    workflow = (ROOT / ".github" / "workflows" / "dast.yml").read_text(encoding="utf-8")
    steps = yaml.safe_load(workflow)["jobs"]["dast"]["steps"]
    return next(step for step in steps if step.get("id") == "reports")


@dataclass
class Result:
    """What one run of the step left behind."""

    code: int
    lines: list[str]
    printed: str
    outputs: list[str]
    pushes: int


class Store:
    """A bare repository in place of the private one, and runs of the step against it.

    The wrapper ``git`` of a run counts its pushes and sources a hook of the test before each.
    A stub ``sleep`` returns at once.
    """

    def __init__(self, root: Path, git: str, bash: str) -> None:
        """Make the repository with one commit, a home without identity and the two stubs."""
        self.root, self.git, self.bash = root, git, bash
        self.bare, self.rival = root / "store.git", root / "rival"
        home, stubs = root / "home", root / "bin"
        home.mkdir()
        stubs.mkdir()
        (home / ".gitconfig").write_text(
            f'[url "file://{self.bare}"]\n\tinsteadOf = {URL}\n'
            "[user]\n\tuseConfigOnly = true\n[init]\n\tdefaultBranch = main\n"
        )
        (stubs / "sleep").write_text(f"#!{bash}\nexit 0\n")
        (stubs / "git").write_text(
            f'#!{bash}\nif [ "$1" = push ]; then\n  echo push >> "$RUNNER_TEMP/pushes"\n'
            '  if [ -f "$BEFORE_PUSH" ]; then . "$BEFORE_PUSH"; fi\nfi\n'
            f'exec {shlex.quote(git)} "$@"\n'
        )
        for stub in stubs.iterdir():
            stub.chmod(0o755)
        self.env = {
            "HOME": str(home),
            "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "file",
        }
        self.command("init", "--quiet", "--bare", str(self.bare))
        # Without these a file:// repository ignores the filter of a partial clone.
        for option in ("uploadpack.allowFilter", "uploadpack.allowAnySHA1InWant"):
            self.command("-C", str(self.bare), "config", option, "true")
        self.command("clone", "--quiet", str(self.bare), str(self.rival))
        self.command("-C", str(self.rival), "config", "user.name", "rival")
        self.command("-C", str(self.rival), "config", "user.email", "rival@example.invalid")
        self.command("-C", str(self.rival), "commit", "--quiet", "--allow-empty", "-m", "start")
        self.command("-C", str(self.rival), "push", "--quiet", "origin", "HEAD:main")

    def command(self, *args: str) -> str:
        """Run the real git with the home of the store and return what it printed."""
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell; a local repository
            [self.git, *args],
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        return done.stdout

    def files(self) -> list[str]:
        """List the files of the store."""
        return self.command("-C", str(self.bare), "ls-tree", "-r", "--name-only", "main").split()

    def rival_commit(self, path: str = EACH_PUSH) -> str:
        """Give the shell lines that push another commit, writing ``path``, to the store."""
        git = f"{shlex.quote(self.git)} -C {shlex.quote(str(self.rival))}"
        return (
            f'{git} pull --quiet && mkdir -p "$(dirname "{self.rival}/{path}")" && '
            f'echo rival > "{self.rival}/{path}" && {git} add . && '
            f"{git} commit --quiet -m rival && {git} push --quiet origin HEAD:main\n"
        )

    def prepare(self, run_id: str, **env: str) -> tuple[Path, dict[str, str]]:
        """Lay out the working directory of one run and give its environment."""
        job = self.root / run_id
        (job / "dast-out").mkdir(parents=True)
        (job / "temp").mkdir()
        for name, text in {
            "gate.json": '{"blocking": 0, "tools": {}}',
            "seed.txt": "7",
            "zap-api.rc": "0",
            "auth.json": "{}",
        }.items():
            (job / "dast-out" / name).write_text(text)
        (job / "step.sh").write_text(_step()["run"])
        return job, self.env | {
            "DAST_REPORTS_TOKEN": TOKEN,
            "EVENT_NAME": "pull_request",
            "PR_NUMBER": "7",
            "HEAD_SHA": "b" * 40,
            "CONTROL": "false",
            "GITHUB_OUTPUT": str(job / "output"),
            "GITHUB_RUN_ID": run_id,
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_SHA": "a" * 40,
            "GITHUB_REF": "refs/pull/7/merge",
            "RUNNER_TEMP": str(job / "temp"),
            "BEFORE_PUSH": str(job / "before-push.sh"),
        } | env

    def run(self, run_id: str = "101", hook: str = "", **env: str) -> Result:
        """Run the step as the runner does, with ``hook`` sourced before each of its pushes."""
        job, full_env = self.prepare(run_id, **env)
        (job / "before-push.sh").write_text(hook)
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell; the workflow's own step
            [self.bash, "-e", "step.sh"],
            cwd=job,
            env=full_env,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        pushes, output = job / "temp" / "pushes", job / "output"
        return Result(
            done.returncode,
            done.stdout.splitlines(),
            done.stdout + done.stderr,
            output.read_text().splitlines() if output.exists() else [],
            len(pushes.read_text().splitlines()) if pushes.exists() else 0,
        )


@pytest.fixture
def store(tmp_path):
    """Return an empty store, or skip when a tool the step needs is missing."""
    git, bash = shutil.which("git"), shutil.which("bash")
    if not git or not bash or not shutil.which("jq"):
        pytest.skip("the step runs in `bash` and uses `git` and `jq`")
    return Store(tmp_path, git, bash)


def _assert_stored(result: Result) -> None:
    """The step succeeded and says so."""
    assert (result.code, result.outputs[-1]) == (0, "push=ok")
    assert STORED in result.lines


def _assert_not_stored(result: Result) -> None:
    """The step ended without a failure and without claiming success."""
    assert (result.code, result.outputs) == (0, ["push=failed"])
    assert STORED not in result.lines


def test_two_runs_saving_at_once_are_both_stored(store):
    """The second one finds the store moved on and puts its commit on top."""
    job, env = store.prepare("202")
    assignments = shlex.join(f"{name}={value}" for name, value in env.items())
    hook = (
        f"if [ ! -e {job}/ran ]; then : > {job}/ran; (cd {job} && env -i {assignments} "
        f"{shlex.quote(store.bash)} -e step.sh > printed 2>&1); fi\n"
    )

    second = store.run("101", hook)

    _assert_stored(second)
    assert STORED in (job / "printed").read_text().splitlines()
    assert (job / "output").read_text().splitlines()[-1] == "push=ok"
    stored = [path for path in store.files() if path.endswith("/meta.json")]
    assert sorted(path.split("/")[2] for path in stored) == [
        "101-1-pull_request-pr7",
        "202-1-pull_request-pr7",
    ]


def test_a_race_lost_three_times_still_ends_stored(store):
    """Every rejected push is rebased onto the store and tried again."""
    hook = f'if [ "$(wc -l < "$RUNNER_TEMP/pushes")" -le 3 ]; then {store.rival_commit()}fi\n'

    result = store.run(hook=hook)

    _assert_stored(result)
    assert result.pushes == 4
    assert any(path.endswith("101-1-pull_request-pr7/meta.json") for path in store.files())


def test_the_clone_holds_nothing_of_the_other_runs(store):
    """After a lost race too, another run's file is neither checked out nor downloaded."""
    older = "runs/2026-01-01/1-1-schedule/report.json"
    (store.rival / older).parent.mkdir(parents=True)
    (store.rival / older).write_text("an older report\n")
    for args in (["add", "."], ["commit", "-qm", "older"], ["push", "-q", "origin", "HEAD:main"]):
        store.command("-C", str(store.rival), *args)
    # The first push loses to a rival; before the second one the hook looks at the clone.
    hook = (
        'if [ "$(wc -l < "$RUNNER_TEMP/pushes")" -eq 1 ]; then '
        f"{store.rival_commit('runs/$(date -u +%F)/other-run/report.json')}"
        "else find . -type f -not -path './.git/*' > \"$RUNNER_TEMP/checked-out\"\n"
        f'{shlex.quote(store.git)} rev-list --objects --all --missing=print > "$RUNNER_TEMP/held"\n'
        f'{shlex.quote(store.git)} rev-parse --is-shallow-repository > "$RUNNER_TEMP/shallow"\n'
        "fi\n"
    )

    result = store.run(hook=hook)

    _assert_stored(result)
    assert result.pushes == 2
    temp = store.root / "101" / "temp"
    assert (temp / "shallow").read_text().strip() == "true"
    checked_out = (temp / "checked-out").read_text().splitlines()
    assert checked_out
    assert all("/101-1-pull_request-pr7/" in path for path in checked_out)
    others = [path for path in store.files() if path.endswith("/report.json")]
    assert older in others
    assert len(others) == 2
    blobs = store.command("-C", str(store.bare), "rev-parse", *(f"main:{p}" for p in others))
    held = (temp / "held").read_text().splitlines()
    assert {f"?{blob}" for blob in blobs.split()} <= set(held)


@pytest.mark.parametrize("sent", [True, False], ids=["a-rival-every-time", "push-sends-nothing"])
def test_a_store_that_never_lists_the_run_ends_after_ten_attempts(store, sent):
    """The attempts are bounded, and an exit code of 0 is not taken for a stored run."""
    result = store.run(hook=store.rival_commit() if sent else "exit 0\n")

    _assert_not_stored(result)
    assert (result.pushes, result.lines[-1]) == (10, GIVEN_UP)


def test_a_rival_that_wrote_the_same_path_leaves_the_run_not_stored(store):
    """The rebase conflicts and is given up, so the rival's file is not taken for this run's."""
    path = f"$({shlex.quote(store.git)} show --format= --name-only HEAD | grep '/meta.json$')"
    hook = (
        'if [ "$(wc -l < "$RUNNER_TEMP/pushes")" -le 1 ]; then '
        f'taken="{path}"; {store.rival_commit("$taken")}fi\n'
    )

    result = store.run(hook=hook)

    _assert_not_stored(result)
    assert (result.pushes, result.lines[-1]) == (10, GIVEN_UP)


@pytest.mark.parametrize(
    ("broken", "pushes", "line"),
    [
        ("gone", 0, "reports: clone failed"),
        ("no-token", 0, "reports: no token, not stored"),
        ("refuses", 10, GIVEN_UP),
    ],
)
def test_a_store_that_cannot_be_written_is_not_stored(store, broken, pushes, line):
    """The step says why and leaves the job to go on."""
    env = {"DAST_REPORTS_TOKEN": ""} if broken == "no-token" else {}
    if broken == "gone":
        shutil.rmtree(store.bare)
    if broken == "refuses":
        refusal = store.bare / "hooks" / "pre-receive"
        refusal.write_text(f"#!{store.bash}\nexit 1\n")
        refusal.chmod(0o755)

    result = store.run(**env)

    _assert_not_stored(result)
    assert (result.pushes, result.lines[-1]) == (pushes, line)


def test_neither_the_logins_nor_the_token_leave_the_step(store):
    """auth.json is not copied, and the token shows only in the lines that mask it."""
    result = store.run()

    _assert_stored(result)
    assert any(path.endswith("/seed.txt") for path in store.files())
    assert not any(path.endswith("auth.json") for path in store.files())
    encoded = base64.b64encode(f"x-access-token:{TOKEN}".encode()).decode()
    log = (store.root / "101" / "temp" / "dast-git.log").read_text()
    shown = [
        line
        for line in [*result.printed.splitlines(), *result.outputs, *log.splitlines()]
        if not line.startswith("::add-mask::")
    ]
    assert not [line for line in shown if TOKEN in line or encoded in line]


def test_the_step_cannot_fail_the_job_and_always_runs():
    """The last step judges a lost report, so this one must not fail the job."""
    step = _step()

    assert step["continue-on-error"] is True
    assert step["timeout-minutes"] == 5
    assert step["if"] == "always()"

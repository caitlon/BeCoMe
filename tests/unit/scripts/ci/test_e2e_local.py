"""Unit tests for `scripts/ci/e2e-local.sh`, the local run of the end-to-end tests.

The real script runs with stubs of `docker`, `uv`, `npx` and `curl` first on PATH. No container,
API or browser starts: the stub of the API is a few lines of HTTP on loopback, and the stub of
`curl` hands every call to the real one except the port probes a test wants to see refused.
"""

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "scripts" / "ci" / "e2e-local.sh"

# One file under four names. Every call is written down with the settings it was given.
STUB = f"""#!{sys.executable}
import json, os, socket, subprocess, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

tool = Path(sys.argv[0]).name
args = sys.argv[1:]
state = Path(os.environ["STUB_DIR"])
names = state / "containers"

if tool == "curl":
    refused = state / "refused"
    taken = refused.read_text().splitlines() if refused.exists() else []
    if "--max-time" in args and len(taken) < int(os.environ.get("STUB_TAKEN_PROBES", "0")):
        with refused.open("a") as file:
            file.write(args[-1] + "\\n")
        sys.exit(0)
    os.execv(os.environ["STUB_REAL_CURL"], ["curl", *args])

keys = ("E2E_PORT", "E2E_API_PORT", "E2E_API_LOG", "FRONTEND_BASE_URL", "CORS_ORIGINS",
        "API_PUBLIC_URL", "API_VERSION", "DATABASE_URL")
with (state / "calls").open("a") as file:
    env = {{key: os.environ.get(key) for key in keys}}
    file.write(json.dumps({{"tool": tool, "args": args, "env": env}}) + "\\n")

if tool == "docker":
    existing = names.read_text().split() if names.exists() else []
    if args[0] == "ps":
        wanted = next(arg for arg in args if arg.startswith("name=")).removeprefix("name=")
        found = subprocess.run(["grep", "-E", wanted], input="\\n".join(existing), text=True,
                               capture_output=True).stdout.split()
        print("\\n".join(found), end="")
    elif args[0] == "run":
        names.write_text("\\n".join([*existing, args[args.index("--name") + 1]]))
        sys.exit(int(os.environ.get("STUB_DOCKER_RUN_EXIT", "0")))
    elif args[0] == "rm":
        names.write_text("\\n".join(name for name in existing if name != args[-1]))
    elif args[0] == "port":
        print("127.0.0.1:15432")


class Healthy(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        body = {{"status": "ok", "version": os.environ.get("API_VERSION")}}
        self.wfile.write(json.dumps(body, separators=(",", ":")).encode())

    def log_message(self, *args):
        pass


class OverIPv6(HTTPServer):
    address_family = socket.AF_INET6


class OtherOverIPv6(Healthy):
    def do_GET(self):
        if os.environ["STUB_IPV6_ANSWERS"] == "0":
            (state / "held").touch()
            time.sleep(30)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{{"status":"ok","version":"another"}}')


if tool == "uv" and "uvicorn" in args:
    port = args[args.index("--port") + 1]
    if os.environ.pop("STUB_API_DIES", ""):
        other = subprocess.Popen([sys.argv[0], "run", "uvicorn", "--port", port],
                                 env={{**os.environ, "API_VERSION": "another"}},
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
        (state / "other.pid").write_text(str(other.pid))
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", int(port)), timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)
        # Alive for longer than one round of the wait, while the other one answers.
        time.sleep(3)
        sys.exit(1)
    if "STUB_IPV6_ANSWERS" in os.environ:
        other = OverIPv6(("::1", int(port)), OtherOverIPv6)
        threading.Thread(target=other.serve_forever, daemon=True).start()
    HTTPServer(("127.0.0.1", int(port)), Healthy).serve_forever()
"""


@pytest.fixture
def stubs(tmp_path: Path) -> Iterator[Path]:
    """A directory with the stubs, which also takes what they write down."""
    for tool in ("docker", "uv", "npx", "curl"):
        stub = tmp_path / tool
        stub.write_text(STUB, encoding="utf-8")
        stub.chmod(0o755)
    yield tmp_path
    other = tmp_path / "other.pid"
    if other.exists():
        with suppress(ProcessLookupError):
            os.kill(int(other.read_text()), signal.SIGTERM)


def _run(stubs: Path, *args: str, **settings: str) -> subprocess.CompletedProcess[str]:
    """Run the script with the stubs first on PATH and no port taken from the caller's shell."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("E2E_")}
    env["PATH"] = str(stubs) + os.pathsep + os.environ["PATH"]
    env["STUB_DIR"] = str(stubs)
    env["STUB_REAL_CURL"] = str(shutil.which("curl"))
    env["E2E_API_LOG"] = str(stubs / "api.log")
    # A script that waits in vain must give up and clean up before the timeout below kills it,
    # which would leave the stub server running.
    env["E2E_API_TRIES"] = "10"
    env.update(settings)
    for tool in ("docker", "uv", "npx", "curl"):
        assert shutil.which(tool, path=env["PATH"]) == str(stubs / tool), f"{tool} is not the stub"
    return subprocess.run(  # noqa: S603 - fixed script, no shell; every outside tool is a stub
        [str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=60, check=False
    )


def _calls(stubs: Path, tool: str) -> list[dict[str, Any]]:
    log = stubs / "calls"
    if not log.exists():
        return []
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    return [call for call in calls if call["tool"] == tool]


def _container_name() -> str:
    """The name the script gives the database of this checkout."""
    checksum = subprocess.run(
        ["/usr/bin/cksum"], input=str(ROOT), capture_output=True, text=True, check=True
    )
    return f"become-e2e-db-{checksum.stdout.split()[0]}"


def test_database_container_is_removed_with_its_volume(stubs: Path) -> None:
    """GIVEN a container left behind, WHEN the script starts and ends, THEN each removal takes the volume."""
    name = _container_name()
    (stubs / "containers").write_text(name, encoding="utf-8")

    process = _run(stubs, "backend", STUB_DOCKER_RUN_EXIT="125")

    assert process.returncode == 125, process.stdout + process.stderr
    calls = [" ".join(call["args"]) for call in _calls(stubs, "docker")]
    started = next(i for i, call in enumerate(calls) if call.startswith("run "))
    removals = [i for i, call in enumerate(calls) if call.startswith("rm ")]
    assert [i < started for i in removals] == [True, False], calls
    assert {calls[i] for i in removals} == {f"rm -f -v {name}"}
    assert f"--name {name} " in calls[started]


def test_containers_of_other_checkouts_are_left_alone(stubs: Path) -> None:
    """GIVEN containers whose names only resemble this one, WHEN the script runs, THEN they stay."""
    others = ["become-e2e-db-1", f"{_container_name()}0", "become-e2e-db"]
    (stubs / "containers").write_text("\n".join(others), encoding="utf-8")

    process = _run(stubs, "backend", STUB_DOCKER_RUN_EXIT="125")

    assert process.returncode == 125, process.stdout + process.stderr
    removed = [call["args"][-1] for call in _calls(stubs, "docker") if call["args"][0] == "rm"]
    assert removed == [_container_name()]
    assert (stubs / "containers").read_text(encoding="utf-8").split() == others


def test_run_takes_free_ports_and_tells_the_api_and_the_runner(stubs: Path) -> None:
    """GIVEN two probes that answer, WHEN the script runs, THEN it takes other ports and hands them on."""
    process = _run(stubs, "playwright", STUB_TAKEN_PROBES="2")

    assert process.returncode == 0, process.stdout + process.stderr
    (runner,) = _calls(stubs, "npx")
    (api,) = _calls(stubs, "uv")
    app_port, api_port = runner["env"]["E2E_PORT"], runner["env"]["E2E_API_PORT"]
    assert app_port != api_port
    assert all(20000 <= int(port) <= 29999 for port in (app_port, api_port))
    refused = (stubs / "refused").read_text(encoding="utf-8").splitlines()
    assert not {f"http://localhost:{port}/" for port in (app_port, api_port)} & set(refused)
    assert api["args"][api["args"].index("--port") + 1] == api_port
    assert api["env"]["CORS_ORIGINS"] == f'["https://localhost:{app_port}"]'
    assert api["env"]["FRONTEND_BASE_URL"] == f"https://localhost:{app_port}"
    assert api["env"]["API_PUBLIC_URL"] == f"http://localhost:{api_port}"
    assert api["env"]["API_VERSION"].startswith("e2e-")
    assert api["env"]["DATABASE_URL"].endswith("@localhost:15432/become_test")
    (started,) = [call for call in _calls(stubs, "docker") if call["args"][0] == "run"]
    assert "127.0.0.1::5432" in started["args"]
    line = f"{ROOT}, app https://localhost:{app_port}, API http://localhost:{api_port}"
    assert line in process.stdout


def test_default_api_log_is_named_after_the_port_and_the_run(stubs: Path) -> None:
    """GIVEN no log named by the caller, THEN the log carries the API port and the script's id."""
    process = _run(stubs, "playwright", E2E_API_LOG="")

    assert process.returncode == 0, process.stdout + process.stderr
    (runner,) = _calls(stubs, "npx")
    log = Path(runner["env"]["E2E_API_LOG"])
    log.unlink(missing_ok=True)
    name = rf"become-e2e-api-{runner['env']['E2E_API_PORT']}-\d+\.log"
    assert log.parent == Path("/tmp")  # noqa: S108
    assert re.fullmatch(name, log.name), log


@pytest.mark.parametrize("variable", ["E2E_PORT", "E2E_API_PORT"])
def test_taken_port_named_by_the_caller_is_refused(stubs: Path, variable: str) -> None:
    """GIVEN a named port something listens on, WHEN the script starts, THEN it stops there."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = str(listener.getsockname()[1])

        process = _run(stubs, "playwright", **{variable: port})

    assert process.returncode == 1, process.stdout + process.stderr
    assert f"port {port} is already in use" in process.stdout
    assert not _calls(stubs, "docker")


def test_one_port_for_both_servers_is_refused(stubs: Path) -> None:
    """GIVEN the same port named twice, WHEN the script starts, THEN it stops there."""
    # A port the script never picks itself.
    process = _run(stubs, "playwright", E2E_PORT="31000", E2E_API_PORT="31000")

    assert process.returncode == 1, process.stdout + process.stderr
    assert "must differ" in process.stdout
    assert not _calls(stubs, "docker")


DEFAULT_PROJECTS = ["--project=chromium", "--project=firefox", "--project=webkit"]


@pytest.mark.parametrize(
    ("given", "projects"),
    [
        ([], DEFAULT_PROJECTS),
        (["--repeat-each=3", "e2e/a name with spaces.spec.ts"], DEFAULT_PROJECTS),
        (["--project=firefox", "--workers=2", "e2e/turnstile.spec.ts"], []),
        (["--project", "firefox"], []),
    ],
)
def test_playwright_gets_the_extra_arguments(
    stubs: Path, given: list[str], projects: list[str]
) -> None:
    """GIVEN arguments after the mode, THEN Playwright gets them, and no project it was not asked."""
    process = _run(stubs, "playwright", *given)

    assert process.returncode == 0, process.stdout + process.stderr
    (runner,) = _calls(stubs, "npx")
    assert runner["args"] == ["playwright", "test", *projects, *given]


def test_pytest_gets_the_extra_arguments(stubs: Path) -> None:
    """GIVEN arguments after `backend`, THEN pytest gets them after the usual command."""
    process = _run(stubs, "backend", "-k", "sign in")

    assert process.returncode == 0, process.stdout + process.stderr
    (runner,) = [call for call in _calls(stubs, "uv") if "pytest" in call["args"]]
    assert runner["args"] == [
        *["run", "pytest", "tests/e2e/", "-v", "-m", "e2e", "--no-cov", "-n", "0"],
        *["-k", "sign in"],
    ]


@pytest.mark.parametrize("mode", ["all", "visual", "docs"])
def test_extra_arguments_are_refused_by_the_other_modes(stubs: Path, mode: str) -> None:
    """GIVEN arguments a mode has no runner for, WHEN the script starts, THEN it exits with 2."""
    process = _run(stubs, mode, "--workers=2")

    assert process.returncode == 2, process.stdout + process.stderr
    assert not _calls(stubs, "docker")


def test_answer_of_another_server_is_not_taken_for_the_api(stubs: Path) -> None:
    """GIVEN another server on the API's port while ours starts, THEN no test runs against it."""
    process = _run(stubs, "playwright", STUB_API_DIES="1")

    assert process.returncode == 1, process.stdout + process.stderr
    assert "API server stopped while starting" in process.stdout
    assert "API server ready" not in process.stdout
    assert not _calls(stubs, "npx")
    (api,) = [call for call in _calls(stubs, "uv") if "--project" in call["args"]]
    port = int(api["args"][api["args"].index("--port") + 1])
    socket.create_connection(("127.0.0.1", port), timeout=5).close()


def _has_ipv6_loopback() -> bool:
    try:
        with socket.socket(socket.AF_INET6) as probe:
            probe.bind(("::1", 0))
    except OSError:
        return False
    return True


@pytest.mark.skipif(not _has_ipv6_loopback(), reason="no IPv6 loopback on this machine")
def test_another_server_on_the_other_loopback_address_is_refused(stubs: Path) -> None:
    """GIVEN ours on 127.0.0.1 and another on ::1, THEN `localhost` is not taken for ours."""
    process = _run(stubs, "playwright", STUB_IPV6_ANSWERS="1", E2E_API_TRIES="4")

    assert process.returncode == 1, process.stdout + process.stderr
    assert "another server answers" in process.stdout
    assert "API server ready" not in process.stdout
    assert not _calls(stubs, "npx")


@pytest.mark.skipif(not _has_ipv6_loopback(), reason="no IPv6 loopback on this machine")
def test_another_server_that_never_answers_does_not_hold_the_script(stubs: Path) -> None:
    """GIVEN another server that takes the connection in silence, THEN the script still gives up."""
    started = time.monotonic()

    process = _run(stubs, "playwright", STUB_IPV6_ANSWERS="0", E2E_API_TRIES="3")

    assert process.returncode == 1, process.stdout + process.stderr
    assert not _calls(stubs, "npx")
    assert (stubs / "held").exists(), "the other server was never asked"
    # The other server lets go of a request only after 30 s.
    assert time.monotonic() - started < 25

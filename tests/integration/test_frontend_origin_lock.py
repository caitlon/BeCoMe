"""Tests for the frontend image's Cloudflare origin lock.

The API refuses a request without the Cloudflare origin secret (api/middleware/origin_lock.py),
and the SPA's nginx has to do the same, or a request sent straight to the Railway origin
skips Cloudflare and Cloudflare Access. frontend/nginx.conf answers 403 when ``$origin_allowed``
is 0, and frontend/docker-entrypoint.d/40-origin-lock.sh writes the maps that set it from the
container's environment at start, so the secret is never part of the image.

The static tests read the two files the way test_frontend_csp.py does. The behavioural tests
run the generator script with a temporary output path and read what it wrote. The tests of
``TestOriginLockInNginx`` have nginx itself read the generated file and answer real requests,
and are skipped without a Docker daemon. The helper that starts nginx has tests of its own
that run against a stub docker executable and need no daemon.
"""

import contextlib
import http.client
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator
from email.message import Message
from pathlib import Path
from typing import NoReturn

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_NGINX_CONF = _PROJECT_ROOT / "frontend" / "nginx.conf"
_DOCKERFILE = _PROJECT_ROOT / "frontend" / "Dockerfile"
_SCRIPT = _PROJECT_ROOT / "frontend" / "docker-entrypoint.d" / "40-origin-lock.sh"

_SECRET = "Current-Secret_0123456789-abcdefghij"  # pragma: allowlist secret
_PREVIOUS = "Previous-Secret_9876543210-ABCDEFGHIJ"  # pragma: allowlist secret
_NGINX_IMAGE = "nginxinc/nginx-unprivileged:alpine"
# Seconds a docker call may take; it covers the pull of the image on first use.
_DOCKER_TIMEOUT = 300
# Secrets that start with "-" and "_", the two non-alphanumeric characters a value may hold.
_DASH_SECRET = "-aB3" * 10  # pragma: allowlist secret
_UNDERSCORE_SECRET = "_cD4" * 10  # pragma: allowlist secret

# A secret map key: an anchored regex in quotes, followed by the value 1.
_SECRET_KEY = re.compile(r'^"~\^([^"]*)\$"\s+1;$', re.MULTILINE)


def _run_script(tmp_path: Path, **variables: str) -> tuple[subprocess.CompletedProcess, Path]:
    """Run the generator with an output path in ``tmp_path`` and the given variables.

    :param tmp_path: Directory the script writes into.
    :param variables: Environment variables to set, on top of an otherwise empty one.
    :return: The finished process and the path the script was told to write.
    """
    out = tmp_path / "00-origin-lock.conf"
    env = {"PATH": os.environ["PATH"], "ORIGIN_LOCK_CONF": str(out), **variables}
    result = subprocess.run(  # noqa: S603
        ["/bin/sh", str(_SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, out


def _map_lines(conf: str, variable: str) -> list[str]:
    """Return the stripped lines inside the map that sets ``variable``."""
    block = conf.split(f"{variable} {{", 1)[1].split("}", 1)[0]
    return [line.strip() for line in block.splitlines() if line.strip()]


def _secret_keys(conf: str) -> list[str]:
    """Return the values behind the ``$origin_secret_ok`` keys that map to 1."""
    return _SECRET_KEY.findall("\n".join(_map_lines(conf, "$origin_secret_ok")))


class TestOriginLockWiring:
    """nginx.conf refuses, and the image ships the script that feeds it."""

    def test_nginx_conf_answers_403_when_the_origin_is_not_allowed(self):
        """
        GIVEN the nginx config that serves the SPA
        WHEN its server block is read
        THEN it returns 403 when $origin_allowed is 0, and adds no header of its own for it

        An add_header in the server block is counted by test_frontend_csp.py, and one in
        a location would stop that location inheriting the security headers.
        """
        conf = _NGINX_CONF.read_text(encoding="utf-8")

        assert re.search(r"if \(\$origin_allowed = 0\) \{\s*return 403;\s*\}", conf)

    def test_dockerfile_ships_the_script_executable(self):
        """
        GIVEN frontend/Dockerfile
        WHEN its final stage is read
        THEN the script is copied into /docker-entrypoint.d/ with the executable bit

        The base image skips a script there that is not executable, with one log line,
        and the site then runs unlocked.
        """
        dockerfile = _DOCKERFILE.read_text(encoding="utf-8")

        assert (
            "COPY --chmod=0755 docker-entrypoint.d/40-origin-lock.sh "
            "/docker-entrypoint.d/40-origin-lock.sh"
        ) in dockerfile
        assert os.access(_SCRIPT, os.X_OK)

    def test_the_secret_is_not_baked_into_the_image(self):
        """
        GIVEN frontend/Dockerfile
        WHEN it is searched for the secret's variable names
        THEN neither is an ARG or an ENV

        Both come from the container's runtime environment.
        """
        dockerfile = _DOCKERFILE.read_text(encoding="utf-8")

        assert not re.search(r"^\s*(ARG|ENV)\s+CLOUDFLARE_", dockerfile, re.MULTILINE)


class TestOriginLockGenerator:
    """The script turns the environment into the nginx maps."""

    def test_unset_secret_switches_the_check_off(self, tmp_path):
        """
        GIVEN no CLOUDFLARE_ORIGIN_SECRET and no Railway environment
        WHEN the script runs
        THEN the secret map allows every request and the script succeeds
        """
        result, out = _run_script(tmp_path)

        conf = out.read_text(encoding="utf-8")
        assert result.returncode == 0
        assert _map_lines(conf, "$origin_secret_ok") == ["default 1;"]

    def test_secret_alone_is_the_only_key(self, tmp_path):
        """
        GIVEN a secret and an unset previous value
        WHEN the script runs
        THEN the secret is the one key mapped to 1, the default is 0, and no empty key exists

        An empty key would match a request that sends no header.
        """
        result, out = _run_script(tmp_path, CLOUDFLARE_ORIGIN_SECRET=_SECRET)

        conf = out.read_text(encoding="utf-8")
        assert result.returncode == 0
        assert _secret_keys(conf) == [_SECRET]
        assert _map_lines(conf, "$origin_secret_ok")[0] == "default 0;"
        assert '""' not in conf

    def test_keys_are_anchored_and_case_sensitive(self, tmp_path):
        """
        GIVEN a secret with upper and lower case letters
        WHEN the script runs
        THEN its key is the regex ~^value$, never the case-insensitive ~*

        nginx matches a plain map key without regard to case, which would accept the
        secret with its case changed.
        """
        _, out = _run_script(tmp_path, CLOUDFLARE_ORIGIN_SECRET=_SECRET)

        conf = out.read_text(encoding="utf-8")
        assert f'"~^{_SECRET}$" 1;' in conf
        assert "~*" not in conf

    def test_empty_previous_adds_no_key(self, tmp_path):
        """
        GIVEN a secret and a previous value set to an empty string
        WHEN the script runs
        THEN no second key is written
        """
        result, out = _run_script(
            tmp_path, CLOUDFLARE_ORIGIN_SECRET=_SECRET, CLOUDFLARE_ORIGIN_SECRET_PREVIOUS=""
        )

        assert result.returncode == 0
        assert _secret_keys(out.read_text(encoding="utf-8")) == [_SECRET]

    def test_both_values_are_keys(self, tmp_path):
        """
        GIVEN a secret and a previous value
        WHEN the script runs
        THEN both are keys mapped to 1
        """
        result, out = _run_script(
            tmp_path,
            CLOUDFLARE_ORIGIN_SECRET=_SECRET,
            CLOUDFLARE_ORIGIN_SECRET_PREVIOUS=_PREVIOUS,
        )

        assert result.returncode == 0
        assert _secret_keys(out.read_text(encoding="utf-8")) == [_SECRET, _PREVIOUS]

    def test_equal_values_make_one_key(self, tmp_path):
        """
        GIVEN a previous value equal to the secret
        WHEN the script runs
        THEN the key is written once, because nginx refuses a repeated map key
        """
        result, out = _run_script(
            tmp_path,
            CLOUDFLARE_ORIGIN_SECRET=_SECRET,
            CLOUDFLARE_ORIGIN_SECRET_PREVIOUS=_SECRET,
        )

        assert result.returncode == 0
        assert _secret_keys(out.read_text(encoding="utf-8")) == [_SECRET]

    def test_the_deciding_maps_allow_by_default_and_refuse_both_failures(self, tmp_path):
        """
        GIVEN a secret
        WHEN the probe map and the $origin_allowed map are read
        THEN a request is refused only when it fails the secret and is not the probe,
            and the probe is GET on healthcheck.railway.app at /healthz and nothing else

        The two maps are what the 403 in nginx.conf reads, so a flipped default or key
        would open or close the whole site.
        """
        _, out = _run_script(tmp_path, CLOUDFLARE_ORIGIN_SECRET=_SECRET)

        conf = out.read_text(encoding="utf-8")
        assert _map_lines(conf, "$origin_probe") == [
            "default 0;",
            '"~^GET healthcheck\\.railway\\.app/healthz$" 1;',
        ]
        assert _map_lines(conf, "$origin_allowed") == ["default 1;", '"00" 0;']

    def test_the_maps_are_declared_over_the_right_inputs(self, tmp_path):
        """
        GIVEN a secret
        WHEN the generated file is read
        THEN the three maps are keyed on the header, the request line and the two results

        The map bodies are checked above, but a body is only as good as the variable its map
        reads, so a swapped input would pass them and open or close the whole site.
        """
        _, out = _run_script(tmp_path, CLOUDFLARE_ORIGIN_SECRET=_SECRET)

        lines = out.read_text(encoding="utf-8").splitlines()
        assert "map $http_x_origin_verify $origin_secret_ok {" in lines
        assert 'map "$request_method $host$request_uri" $origin_probe {' in lines
        assert 'map "$origin_secret_ok$origin_probe" $origin_allowed {' in lines

    @pytest.mark.parametrize("value", [_DASH_SECRET, _UNDERSCORE_SECRET])
    def test_a_value_may_start_with_a_dash_or_an_underscore(self, tmp_path, value):
        """
        GIVEN a secret that starts with "-" or "_", in either variable
        WHEN the script runs
        THEN it succeeds and both values are keys
        """
        other = _UNDERSCORE_SECRET if value == _DASH_SECRET else _DASH_SECRET

        result, out = _run_script(
            tmp_path,
            CLOUDFLARE_ORIGIN_SECRET=value,
            CLOUDFLARE_ORIGIN_SECRET_PREVIOUS=other,
        )

        assert result.returncode == 0
        assert _secret_keys(out.read_text(encoding="utf-8")) == [value, other]

    @pytest.mark.parametrize("length", [32, 128])
    def test_the_length_limits_are_inclusive(self, tmp_path, length):
        """
        GIVEN a secret of exactly the shortest or the longest accepted length
        WHEN the script runs
        THEN it succeeds and the value is a key
        """
        value = "a" * length

        result, out = _run_script(tmp_path, CLOUDFLARE_ORIGIN_SECRET=value)

        assert result.returncode == 0
        assert _secret_keys(out.read_text(encoding="utf-8")) == [value]

    @pytest.mark.parametrize(
        "name", ["CLOUDFLARE_ORIGIN_SECRET", "CLOUDFLARE_ORIGIN_SECRET_PREVIOUS"]
    )
    @pytest.mark.parametrize(
        "bad",
        [
            "~" + "a" * 40,
            "~*" + "a" * 40,
            "a" * 31,
            "a" * 129,
            "default",
            "include",
            "a" * 40 + '"',
            "a" * 40 + "\\",
            "a" * 40 + "$",
            "a" * 40 + ";",
            "a" * 40 + " b",
            "a" * 40 + "\nb",
            "a" * 40 + "\tb",
            "a" * 40 + "\u00e9",
            "a" * 40 + ".",
        ],
    )
    def test_unsafe_value_stops_the_script_and_writes_nothing(self, tmp_path, name, bad):
        """
        GIVEN a value outside A-Z, a-z, 0-9, _ and -, or shorter than 32 or longer than
            128 characters, in either variable
        WHEN the script runs
        THEN it exits 1, names the variable, writes no file and does not print the value
        """
        variables = {"CLOUDFLARE_ORIGIN_SECRET": _SECRET, name: bad}

        result, out = _run_script(tmp_path, **variables)

        assert result.returncode == 1
        assert name in result.stderr
        assert not out.exists()
        assert bad not in result.stdout + result.stderr

    def test_a_missing_secret_stops_the_script_on_railway(self, tmp_path):
        """
        GIVEN RAILWAY_ENVIRONMENT_NAME, which Railway sets on every deployment, and no secret
        WHEN the script runs
        THEN it exits 1 and writes no file, so the site never runs unlocked there
        """
        result, out = _run_script(tmp_path, RAILWAY_ENVIRONMENT_NAME="dev")

        assert result.returncode == 1
        assert "required on Railway" in result.stderr
        assert not out.exists()

    def test_a_secret_on_railway_is_accepted(self, tmp_path):
        """
        GIVEN RAILWAY_ENVIRONMENT_NAME and a valid secret
        WHEN the script runs
        THEN the lock is on
        """
        result, out = _run_script(
            tmp_path, RAILWAY_ENVIRONMENT_NAME="dev", CLOUDFLARE_ORIGIN_SECRET=_SECRET
        )

        assert result.returncode == 0
        assert _secret_keys(out.read_text(encoding="utf-8")) == [_SECRET]

    def test_a_previous_value_without_a_secret_stops_the_script(self, tmp_path):
        """
        GIVEN a previous value and no current secret
        WHEN the script runs
        THEN it exits 1 and writes no file, because a half-configured rotation must not
            open the site
        """
        result, out = _run_script(tmp_path, CLOUDFLARE_ORIGIN_SECRET_PREVIOUS=_PREVIOUS)

        assert result.returncode == 1
        assert not out.exists()

    def test_the_secret_is_never_printed(self, tmp_path):
        """
        GIVEN a secret and a previous value
        WHEN the script runs
        THEN neither appears in its output, and the file is readable by its owner alone
        """
        result, out = _run_script(
            tmp_path,
            CLOUDFLARE_ORIGIN_SECRET=_SECRET,
            CLOUDFLARE_ORIGIN_SECRET_PREVIOUS=_PREVIOUS,
        )

        output = result.stdout + result.stderr
        assert _SECRET not in output
        assert _PREVIOUS not in output
        assert out.stat().st_mode & 0o777 == 0o600


@pytest.fixture
def docker() -> str:
    """Return the docker executable, or skip the test when no Docker daemon answers."""
    path = shutil.which("docker")
    if path is None:
        pytest.skip("docker is not installed")
    info = subprocess.run([path, "info"], capture_output=True, check=False)  # noqa: S603
    if info.returncode != 0:
        pytest.skip("no Docker daemon is running")
    return path


class TestOriginLockInNginx:
    """nginx itself accepts the generated file next to the repository's config."""

    @pytest.mark.parametrize(
        "variables",
        [
            {},
            {"CLOUDFLARE_ORIGIN_SECRET": _SECRET},
            {"CLOUDFLARE_ORIGIN_SECRET": _SECRET, "CLOUDFLARE_ORIGIN_SECRET_PREVIOUS": _PREVIOUS},
        ],
    )
    def test_nginx_accepts_the_generated_maps(self, tmp_path, docker, variables):
        """
        GIVEN the file the script writes for no secret, a secret, and a secret with a previous one
        WHEN nginx -t reads it together with frontend/nginx.conf
        THEN the configuration test passes
        """
        _, out = _run_script(tmp_path, **variables)
        out.chmod(0o644)  # the nginx user in the container is not the file's owner

        result = _docker_call(
            docker,
            "run",
            "--rm",
            "-v",
            f"{out}:/etc/nginx/conf.d/00-origin-lock.conf:ro",
            "-v",
            f"{_NGINX_CONF}:/etc/nginx/conf.d/default.conf:ro",
            _NGINX_IMAGE,
            "nginx",
            "-t",
        )

        assert result.returncode == 0, result.stderr

    @pytest.mark.parametrize(
        ("secret", "previous"),
        [(_SECRET, _PREVIOUS), (_DASH_SECRET, _UNDERSCORE_SECRET)],
        ids=["plain", "dash-and-underscore"],
    )
    def test_nginx_answers_by_the_secret_and_the_probe(self, tmp_path, docker, secret, previous):
        """
        GIVEN nginx running with the generated maps and the repository's nginx.conf
        WHEN requests carry the current secret, the previous one, none, a wrong-case, longer or
            shorter secret, and when the probe host asks for /, for another path, for / with a
            query string, and for / by POST
        THEN the two secrets get 200, and everything else gets 403, the probe host's / included

        The second pair starts with "-" and "_", which nginx must read as part of a key.
        """
        _, conf = _run_script(
            tmp_path, CLOUDFLARE_ORIGIN_SECRET=secret, CLOUDFLARE_ORIGIN_SECRET_PREVIOUS=previous
        )
        probe = {"Host": "healthcheck.railway.app"}
        with _serving_nginx(docker, tmp_path, conf) as port:
            assert _status(port, "/", {"X-Origin-Verify": secret}) == 200
            assert _status(port, "/", {"X-Origin-Verify": previous}) == 200
            assert _status(port, "/") == 403
            assert _status(port, "/", {"X-Origin-Verify": secret.swapcase()}) == 403
            assert _status(port, "/", {"X-Origin-Verify": secret + "x"}) == 403
            assert _status(port, "/", {"X-Origin-Verify": secret[:-1]}) == 403
            assert _status(port, "/", probe) == 403
            assert _status(port, "/login", probe) == 403
            assert _status(port, "/?x=1", probe) == 403
            assert _status(port, "/", probe, method="POST") == 403

    def test_nginx_serves_the_health_path_to_the_probe_and_the_secret(self, tmp_path, docker):
        """
        GIVEN nginx running with the lock on and the repository's nginx.conf
        WHEN /healthz is requested by the probe host, with the secret, and by another host
            or with a wrong secret, and when the probe host asks for / and for another path
        THEN the probe host and the secret get 200 with an empty body, the others get 403,
            / is refused for the probe host like any other path, and the answer
            carries the server-level security headers once
        """
        _, conf = _run_script(tmp_path, CLOUDFLARE_ORIGIN_SECRET=_SECRET)
        probe = {"Host": "healthcheck.railway.app"}
        with _serving_nginx(docker, tmp_path, conf) as port:
            assert _response(port, "/healthz", probe)[:2] == (200, b"")
            assert _response(port, "/healthz", {"X-Origin-Verify": _SECRET})[:2] == (200, b"")
            assert _status(port, "/healthz") == 403
            assert _status(port, "/healthz", {"Host": "example.com"}) == 403
            assert _status(port, "/healthz", {"X-Origin-Verify": _SECRET.swapcase()}) == 403
            assert _status(port, "/healthz", probe, method="POST") == 403
            assert _status(port, "/", probe) == 403
            assert _status(port, "/healthz/", probe) == 403
            assert _status(port, "/healthz?x=1", probe) == 403
            assert _status(port, "/HEALTHZ", probe) == 403
            assert _status(port, "/Healthz", probe) == 403
            headers = _response(port, "/healthz", probe)[2]
            assert len(headers.get_all("Content-Security-Policy")) == 1
            assert len(headers.get_all("X-Frame-Options")) == 1

    def test_nginx_without_a_secret_serves_every_request(self, tmp_path, docker):
        """
        GIVEN nginx running with the maps generated for an unset secret
        WHEN a request carries no X-Origin-Verify header
        THEN it gets 200, which is the unlocked mode of local development and CI
        """
        _, conf = _run_script(tmp_path)
        with _serving_nginx(docker, tmp_path, conf) as port:
            assert _status(port, "/") == 200


class TestServingNginxHelper:
    """_serving_nginx lets docker pick the port and removes its container on every path.

    These tests run against a stub docker executable and a loopback HTTP server, so they need
    no Docker daemon.
    """

    @pytest.fixture
    def conf(self, tmp_path: Path) -> Path:
        """Return an empty stand-in for the generated maps file."""
        path = tmp_path / "00-origin-lock.conf"
        path.write_text("", encoding="utf-8")
        return path

    def test_docker_picks_the_port_and_the_container_is_removed(self, tmp_path, conf):
        """
        GIVEN a stub docker that refuses any explicit host port and reports a published one
        WHEN _serving_nginx starts a container and the with block ends
        THEN the port is the one docker reported, the run asked docker to choose it and kept
            the container after it exits, the port was looked up by name, and the container was
            removed by the name it was started under

        Choosing a free port first and binding it later lets another process take it in
        between, and docker then exits 125.
        """
        with _loopback_server() as served:
            stub, calls = _write_docker_stub(tmp_path, published_port=served)

            with _serving_nginx(str(stub), tmp_path, conf) as port:
                assert port == served

        recorded = _recorded_calls(calls)
        run = _the_run(recorded)
        name = _container_name(recorded)
        assert run[run.index("-p") + 1] == "127.0.0.1::8080"
        assert "--rm" not in run
        assert ["port", name, "8080/tcp"] in recorded
        assert ["rm", "-f", name] in recorded

    def test_a_refused_run_fails_with_docker_stderr_and_removes_the_container(self, tmp_path, conf):
        """
        GIVEN a stub docker whose run always exits 125 with a message on stderr
        WHEN _serving_nginx is entered
        THEN the test fails with that message, and the container name that was passed to run
            is removed anyway

        Docker prints a container id on stdout even when it refuses, so the id is no proof
        that nothing was created.
        """
        stub, calls = _write_docker_stub(tmp_path, refuse_run=_REFUSAL)

        with (
            pytest.raises(pytest.fail.Exception, match=re.escape(_REFUSAL)),
            _serving_nginx(str(stub), tmp_path, conf),
        ):
            pytest.fail("the with block must not run")

        recorded = _recorded_calls(calls)
        assert ["rm", "-f", _container_name(recorded)] in recorded

    def test_a_failed_port_lookup_fails_with_the_logs_and_removes_the_container(
        self, tmp_path, conf
    ):
        """
        GIVEN a stub docker whose port lookup exits 1 because nginx died, and whose logs
            carry nginx's last words
        WHEN _serving_nginx is entered
        THEN the test fails with both the port error and the logs, and the container is
            removed

        When nginx dies at start the port is never published, so the lookup is the first thing
        to fail and the reason is only in the logs.
        """
        stub, calls = _write_docker_stub(
            tmp_path, port_error=_PORT_ERROR, logs_text=_NGINX_LAST_WORDS
        )

        with (
            pytest.raises(pytest.fail.Exception) as failure,
            _serving_nginx(str(stub), tmp_path, conf),
        ):
            pytest.fail("the with block must not run")

        assert _PORT_ERROR in str(failure.value)
        assert _NGINX_LAST_WORDS in str(failure.value)
        recorded = _recorded_calls(calls)
        assert ["rm", "-f", _container_name(recorded)] in recorded

    @pytest.mark.parametrize(
        "port_output", ["", "\n", "garbage\n", "127.0.0.1:abc\n", "127.0.0.1:\u00b2\n"]
    )
    def test_an_unusable_port_output_fails_with_the_logs(self, tmp_path, conf, port_output):
        """
        GIVEN a stub docker whose port lookup succeeds but prints no port number
        WHEN _serving_nginx is entered
        THEN the test fails with nginx's logs, not with an IndexError or a ValueError, and the
            container is removed
        """
        stub, calls = _write_docker_stub(
            tmp_path, port_stdout=port_output, logs_text=_NGINX_LAST_WORDS
        )

        with (
            pytest.raises(pytest.fail.Exception, match=re.escape(_NGINX_LAST_WORDS)),
            _serving_nginx(str(stub), tmp_path, conf),
        ):
            pytest.fail("the with block must not run")

        recorded = _recorded_calls(calls)
        assert ["rm", "-f", _container_name(recorded)] in recorded

    def test_nginx_that_does_not_answer_fails_with_the_logs(self, tmp_path, conf, monkeypatch):
        """
        GIVEN a stub docker that reports a port, nothing answering there, and logs from nginx
        WHEN _serving_nginx waits for nginx and gives up
        THEN the test fails with the logs, and the container is removed
        """
        monkeypatch.setattr(sys.modules[__name__], "_is_serving", lambda *_args: False)
        stub, calls = _write_docker_stub(tmp_path, published_port=1, logs_text=_NGINX_LAST_WORDS)

        with (
            pytest.raises(pytest.fail.Exception, match=re.escape(_NGINX_LAST_WORDS)),
            _serving_nginx(str(stub), tmp_path, conf),
        ):
            pytest.fail("the with block must not run")

        recorded = _recorded_calls(calls)
        assert ["rm", "-f", _container_name(recorded)] in recorded

    def test_hung_logs_do_not_hide_the_failure(self, tmp_path, conf, monkeypatch):
        """
        GIVEN a stub docker whose port lookup fails and whose logs take longer than the timeout
        WHEN _serving_nginx is entered
        THEN the test fails with the port error and says the logs timed out, and the container
            is removed

        The port error is the only clue left when the logs cannot be read.
        """
        monkeypatch.setattr(sys.modules[__name__], "_DOCKER_TIMEOUT", 2)
        stub, calls = _write_docker_stub(tmp_path, port_error=_PORT_ERROR, logs_sleep=5)

        with (
            pytest.raises(pytest.fail.Exception) as failure,
            _serving_nginx(str(stub), tmp_path, conf),
        ):
            pytest.fail("the with block must not run")

        assert _PORT_ERROR in str(failure.value)
        assert "docker logs timed out" in str(failure.value)
        recorded = _recorded_calls(calls)
        assert ["rm", "-f", _container_name(recorded)] in recorded

    def test_undecodable_logs_do_not_hide_the_failure(self, tmp_path, conf):
        """
        GIVEN a stub docker whose port lookup fails and whose logs are not valid UTF-8
        WHEN _serving_nginx is entered
        THEN the test fails with the port error and the readable part of the logs, and the
            container is removed

        Decoding the logs strictly would raise UnicodeDecodeError and lose the port error.
        """
        stub, calls = _write_docker_stub(
            tmp_path, port_error=_PORT_ERROR, logs_bytes=b"bad \xff\xfe"
        )

        with (
            pytest.raises(pytest.fail.Exception) as failure,
            _serving_nginx(str(stub), tmp_path, conf),
        ):
            pytest.fail("the with block must not run")

        assert _PORT_ERROR in str(failure.value)
        assert "bad " in str(failure.value)
        recorded = _recorded_calls(calls)
        assert ["rm", "-f", _container_name(recorded)] in recorded

    def test_an_undecodable_refusal_keeps_its_readable_part(self, tmp_path, conf):
        """
        GIVEN a stub docker whose run is refused with a message that is not valid UTF-8
        WHEN _serving_nginx is entered
        THEN the test fails with the readable part of the message, and the container is removed

        Decoding strictly would raise UnicodeDecodeError and lose the refusal.
        """
        stub, calls = _write_docker_stub(
            tmp_path, refuse_run="refused marker 5d2e", run_stderr_bytes=b"\xff\xfe "
        )

        with (
            pytest.raises(pytest.fail.Exception, match="refused marker 5d2e"),
            _serving_nginx(str(stub), tmp_path, conf),
        ):
            pytest.fail("the with block must not run")

        recorded = _recorded_calls(calls)
        assert ["rm", "-f", _container_name(recorded)] in recorded

    def test_an_undecodable_timeout_keeps_its_readable_part(self, tmp_path, conf, monkeypatch):
        """
        GIVEN a stub docker whose run writes bytes that are not valid UTF-8 to stderr and then
            takes longer than the timeout
        WHEN _serving_nginx is entered
        THEN the test fails saying the call timed out, with the readable part of what the run
            wrote, and the container is removed
        """
        monkeypatch.setattr(sys.modules[__name__], "_DOCKER_TIMEOUT", 2)
        stub, calls = _write_docker_stub(
            tmp_path, run_stderr_bytes=b"readable marker 8c1d \xff\xfe", run_sleep=5
        )

        with (
            pytest.raises(pytest.fail.Exception, match="timed out") as failure,
            _serving_nginx(str(stub), tmp_path, conf),
        ):
            pytest.fail("the with block must not run")

        assert "readable marker 8c1d" in str(failure.value)
        recorded = _recorded_calls(calls)
        assert ["rm", "-f", _container_name(recorded)] in recorded

    def test_docker_output_is_decoded_as_utf8_in_any_locale(self, tmp_path):
        """
        GIVEN a stub docker whose run is refused with a UTF-8 message, and an interpreter that
            runs in the C locale with its UTF-8 mode off
        WHEN _docker_call runs the stub in that interpreter
        THEN the message comes back decoded as UTF-8, not as the locale's ASCII

        The test process itself runs in a UTF-8 locale, where dropping the explicit encoding
        would go unnoticed.
        """
        stub, _ = _write_docker_stub(
            tmp_path, refuse_run="refused", run_stderr_bytes="caf\u00e9 ".encode()
        )
        env = {
            "PATH": os.environ["PATH"],
            "PYTHONPATH": str(_PROJECT_ROOT),
            "LC_ALL": "C",
            "LANG": "C",
            "PYTHONCOERCECLOCALE": "0",
        }
        code = (
            "import sys\n"
            "from tests.integration import test_frontend_origin_lock as module\n"
            "print(ascii(module._docker_call(sys.argv[1], 'run').stderr))\n"
        )

        child = subprocess.run(  # noqa: S603
            [sys.executable, "-X", "utf8=0", "-c", code, str(stub)],
            env=env,
            cwd=_PROJECT_ROOT,
            capture_output=True,
            encoding="ascii",
            check=False,
            timeout=60,
        )

        assert child.returncode == 0, child.stderr
        assert "caf\\xe9 refused" in child.stdout

    def test_a_hung_run_fails_as_a_timeout_and_removes_the_container(
        self, tmp_path, conf, monkeypatch
    ):
        """
        GIVEN a docker whose run takes longer than the timeout
        WHEN _serving_nginx is entered
        THEN the test fails saying the call timed out, and the container is removed anyway

        A run that times out may still have created the container, so it is removed by name.
        """
        monkeypatch.setattr(sys.modules[__name__], "_DOCKER_TIMEOUT", 2)
        stub, calls = _write_docker_stub(tmp_path, run_sleep=5)

        with (
            pytest.raises(pytest.fail.Exception, match="timed out"),
            _serving_nginx(str(stub), tmp_path, conf),
        ):
            pytest.fail("the with block must not run")

        recorded = _recorded_calls(calls)
        assert ["rm", "-f", _container_name(recorded)] in recorded

    def test_a_hung_cleanup_does_not_hide_the_failure(self, tmp_path, conf, monkeypatch):
        """
        GIVEN a docker whose run is refused and whose rm takes longer than the timeout
        WHEN _serving_nginx is entered
        THEN the test still fails with the refusal, not with the timeout of the cleanup
        """
        monkeypatch.setattr(sys.modules[__name__], "_DOCKER_TIMEOUT", 2)
        stub, _ = _write_docker_stub(tmp_path, refuse_run=_REFUSAL, rm_sleep=5)

        with (
            pytest.raises(pytest.fail.Exception, match=re.escape(_REFUSAL)),
            _serving_nginx(str(stub), tmp_path, conf),
        ):
            pytest.fail("the with block must not run")


@contextlib.contextmanager
def _serving_nginx(docker: str, tmp_path: Path, conf: Path) -> Iterator[int]:
    """Run nginx with the generated maps and the repository's config, yield its port.

    Docker chooses the host port, so no other process can take it between the choice and the
    bind. The container is removed by name however the run ends, and a failure after the run
    carries the container's logs.
    """
    html = tmp_path / "html"
    html.mkdir()
    (html / "index.html").write_text("<!doctype html><title>ok</title>", encoding="utf-8")
    site = tmp_path / "default.conf"
    # The Dockerfile's sed fills this placeholder at build time. It only affects headers.
    site.write_text(
        _NGINX_CONF.read_text(encoding="utf-8").replace("__API_ORIGIN__", ""), encoding="utf-8"
    )
    for path in (conf, site):
        path.chmod(0o644)  # the nginx user in the container is not the file's owner
    html.chmod(0o755)
    (html / "index.html").chmod(0o644)
    name = f"origin-lock-{uuid.uuid4().hex}"
    try:
        # No --rm: a container removed on exit loses its logs. The finally removes it by name.
        started = _docker_call(
            docker,
            "run",
            "-d",
            "--name",
            name,
            "-p",
            "127.0.0.1::8080",
            "-v",
            f"{conf}:/etc/nginx/conf.d/00-origin-lock.conf:ro",
            "-v",
            f"{site}:/etc/nginx/conf.d/default.conf:ro",
            "-v",
            f"{html}:/usr/share/nginx/html:ro",
            _NGINX_IMAGE,
        )
        if started.returncode != 0:
            pytest.fail(f"docker run exited {started.returncode}:\n{started.stderr}")
        published = _docker_call(docker, "port", name, "8080/tcp")
        if published.returncode != 0:
            _fail_with_logs(
                docker, name, f"docker port exited {published.returncode}:\n{published.stderr}"
            )
        # Lines look like "127.0.0.1:55001", "0.0.0.0:55001" or "[::]:55001".
        fields = published.stdout.split()
        port_text = fields[0].rpartition(":")[2] if fields else ""
        if not (port_text.isascii() and port_text.isdigit()):
            _fail_with_logs(docker, name, f"docker port printed no port:\n{published.stdout!r}")
        port = int(port_text)
        if not _is_serving(port, {"Host": "healthcheck.railway.app"}):
            _fail_with_logs(docker, name, f"nginx did not answer on port {port}")
        yield port
    finally:
        # A timeout here must not hide the failure that is already on its way out.
        with contextlib.suppress(subprocess.TimeoutExpired):
            subprocess.run(  # noqa: S603
                [docker, "rm", "-f", name],
                capture_output=True,
                check=False,
                timeout=_DOCKER_TIMEOUT,
            )


def _fail_with_logs(docker: str, name: str, message: str) -> NoReturn:
    """Fail the test with ``message`` followed by the logs of container ``name``.

    A timeout or undecodable bytes in the logs never replace ``message``: the first leaves a
    line saying the logs timed out, the second is shown with replacement characters. The
    output is decoded as UTF-8 whatever the locale.
    """
    try:
        logs = subprocess.run(  # noqa: S603
            [docker, "logs", name],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=_DOCKER_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        pytest.fail(f"{message}\n--- docker logs timed out after {_DOCKER_TIMEOUT} s ---")
    pytest.fail(f"{message}\n--- docker logs ---\n{logs.stdout}{logs.stderr}")


def _docker_call(docker: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run ``docker`` with ``args`` and return the result, failing the test on a timeout."""
    try:
        return subprocess.run(  # noqa: S603
            [docker, *args],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=_DOCKER_TIMEOUT,
        )
    except subprocess.TimeoutExpired as error:
        stderr = (
            error.stderr.decode("utf-8", errors="replace")
            if isinstance(error.stderr, bytes)
            else error.stderr or ""
        )
        pytest.fail(f"docker {args[0]} timed out after {_DOCKER_TIMEOUT} s:\n{stderr}")


_REFUSAL = "stub docker refuses every run (marker 7f3a)"
_PORT_ERROR = "no public port '8080/tcp' published for the container"
_NGINX_LAST_WORDS = "[emerg] stub marker 4b1c"

# The stub's source, a str.format template: {python}, {log}, {refusal}, {run_sleep},
# {run_stderr_bytes}, {rm_sleep}, {port_error}, {port_stdout}, {logs_sleep}, {logs_text} and
# {logs_bytes} are filled in when it is written. The stub logs its argv as one JSON line and
# answers like the docker commands _serving_nginx uses.
_DOCKER_STUB = """#!{python}
import json
import re
import sys
import time

with open({log!r}, "a", encoding="utf-8") as log:
    print(json.dumps(sys.argv[1:]), file=log)
command, args = sys.argv[1], sys.argv[2:]
if command == "run":
    sys.stderr.buffer.write({run_stderr_bytes!r})
    sys.stderr.flush()
    time.sleep({run_sleep!r})
    if {refusal!r}:
        print("0123456789abcdef" * 4)  # docker prints an id even when it refuses
        print({refusal!r}, file=sys.stderr)
        sys.exit(125)
    explicit = re.fullmatch(r"127\\.0\\.0\\.1:(\\d+):8080", args[args.index("-p") + 1])
    if explicit:
        print(
            "docker: Error response from daemon: Bind for 127.0.0.1:%s failed: "
            "port is already allocated" % explicit.group(1),
            file=sys.stderr,
        )
        sys.exit(125)
    print("0123456789abcdef" * 4)
elif command == "port":
    if {port_error!r}:
        print({port_error!r}, file=sys.stderr)
        sys.exit(1)
    sys.stdout.write({port_stdout!r})
elif command == "logs":
    time.sleep({logs_sleep!r})
    sys.stdout.write({logs_text!r})
    sys.stdout.flush()
    sys.stdout.buffer.write({logs_bytes!r})
elif command == "rm":
    time.sleep({rm_sleep!r})
"""


def _write_docker_stub(
    tmp_path: Path,
    *,
    published_port: int = 1,
    refuse_run: str = "",
    run_sleep: float = 0,
    run_stderr_bytes: bytes = b"",
    rm_sleep: float = 0,
    port_error: str = "",
    port_stdout: str | None = None,
    logs_sleep: float = 0,
    logs_text: str = "",
    logs_bytes: bytes = b"",
) -> tuple[Path, Path]:
    """Write a stub ``docker`` executable and return it with the log of its calls.

    :param tmp_path: Directory the stub and its log are written into.
    :param published_port: Port on each of the three lines ``docker port`` prints, unless
        ``port_stdout`` replaces them.
    :param refuse_run: When set, every ``run`` prints this on stderr and exits 125.
    :param run_sleep: Seconds every ``run`` sleeps before it answers.
    :param run_stderr_bytes: Raw bytes ``run`` writes to stderr first, before it sleeps.
    :param rm_sleep: Seconds every ``rm`` sleeps before it answers.
    :param port_error: When set, ``port`` prints this on stderr and exits 1.
    :param port_stdout: Exact text ``port`` prints on stdout, in place of the three lines.
    :param logs_sleep: Seconds every ``logs`` sleeps before it answers.
    :param logs_text: What ``logs`` prints on stdout.
    :param logs_bytes: Raw bytes ``logs`` prints on stdout after ``logs_text``.
    :return: The path of the executable and the path of the log, one JSON argv per line.
    """
    calls = tmp_path / "docker-calls.log"
    stub = tmp_path / "docker"
    if port_stdout is None:
        port_stdout = "".join(
            f"{host}:{published_port}\n"
            for host in ("127.0.0.1", "0.0.0.0", "[::]")  # noqa: S104
        )
    stub.write_text(
        _DOCKER_STUB.format(
            python=sys.executable,
            log=str(calls),
            refusal=refuse_run,
            run_sleep=run_sleep,
            run_stderr_bytes=run_stderr_bytes,
            rm_sleep=rm_sleep,
            port_error=port_error,
            port_stdout=port_stdout,
            logs_sleep=logs_sleep,
            logs_text=logs_text,
            logs_bytes=logs_bytes,
        ),
        encoding="utf-8",
    )
    stub.chmod(0o755)
    return stub, calls


def _container_name(recorded: list[list[str]]) -> str:
    """Return the name the one ``run`` call in the stub's log gave its container."""
    run = _the_run(recorded)
    return run[run.index("--name") + 1]


def _the_run(recorded: list[list[str]]) -> list[str]:
    """Return the arguments of the one ``run`` call in the stub's log."""
    runs = [call for call in recorded if call[0] == "run"]
    assert len(runs) == 1
    return runs[0]


def _recorded_calls(calls: Path) -> list[list[str]]:
    """Return the arguments of every call the stub docker logged, oldest first."""
    return [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]


@contextlib.contextmanager
def _loopback_server() -> Iterator[int]:
    """Serve an empty 200 to every GET on a free loopback port and yield that port."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            """Keep the test output quiet."""

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def _response(
    port: int, path: str, headers: dict[str, str] | None = None, method: str = "GET"
) -> tuple[int, bytes, Message]:
    """Return the status, body and headers of a request to the local nginx, errors included."""
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        headers={"User-Agent": "origin-lock-test", **(headers or {})},
        data=b"" if method == "POST" else None,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
            return response.status, response.read(), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers


def _status(
    port: int, path: str, headers: dict[str, str] | None = None, method: str = "GET"
) -> int:
    """Return the HTTP status of a request to the local nginx, error statuses included."""
    return _response(port, path, headers, method)[0]


def _is_serving(port: int, headers: dict[str, str], timeout: float = 30.0) -> bool:
    """Return True once nginx answers a request, False after ``timeout`` seconds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            _status(port, "/", headers)
        except (OSError, http.client.HTTPException):
            time.sleep(0.2)
        else:
            return True
    return False

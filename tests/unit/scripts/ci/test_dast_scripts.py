"""Unit tests for the DAST helpers: the database check, the ZAP spec and the control app."""

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, NoReturn

import pytest
from fastapi import FastAPI

from api import main as api_main

ROOT = Path(__file__).resolve().parents[4]
FAULT_PATH = "/api/v1/dast-control/fault"
PROJECT_ID = "PID"
USER_ID = "UID"
PASSWORD = "do-not-print-this-password"  # pragma: allowlist secret
CREDENTIALS = f"dastuser:{PASSWORD}"
SERVER = f"postgresql://{CREDENTIALS}@localhost/become"
CONFIG = """
[[operations]]
include-name = "DELETE /disabled"
enabled = false

[[operations]]
include-name = "GET /enabled"
enabled = true

[[operations]]
include-name = "PUT /unstated"

[[operations]]
include-name = "POST /kept"
enabled = false
"""


def _load(name: str) -> ModuleType:
    """Import a script of `.github/dast/` by path, since the directory is not a package."""
    spec = importlib.util.spec_from_file_location(
        f"dast_{name}", ROOT / ".github" / "dast" / f"{name}.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dast_fixtures = _load("fixtures")
zap_spec = _load("make_zap_spec")


def _operations(document: dict[str, Any]) -> set[tuple[str, str]]:
    """List the method and path pairs of an OpenAPI document."""
    return {(method, path) for path, item in document["paths"].items() for method in item}


def _route_paths(app: FastAPI) -> set[str]:
    """List the paths registered on an application, past any cached OpenAPI document."""
    return {getattr(route, "path", "") for route in app.routes}


def _parameters(operation: dict[str, Any]) -> set[str]:
    """List the names of an operation's parameters."""
    return {parameter["name"] for parameter in operation.get("parameters", [])}


def _assert_pruned_and_bound(
    document: dict[str, Any], excluded: frozenset[tuple[str, str]]
) -> None:
    """Check that no excluded operation is left and that the fixture ids are in place."""
    operations = _operations(document)
    bound = {
        (method, path.replace("{project_id}", PROJECT_ID).replace("{user_id}", USER_ID))
        for method, path in excluded
    }

    assert bound
    assert bound & operations == set()
    assert ("post", "/api/v1/auth/login") in operations
    assert ("get", f"/api/v1/projects/{PROJECT_ID}") in operations
    assert ("get", f"/api/v1/users/{USER_ID}/photo") in operations
    for item in document["paths"].values():
        for operation in item.values():
            assert not {"project_id", "user_id"} & _parameters(operation)
    members = document["paths"][f"/api/v1/projects/{PROJECT_ID}/members"]["get"]
    assert {"limit", "offset"} <= _parameters(members)


def _must_not_run(*args: object, **kwargs: object) -> NoReturn:
    """Stand in for a call the script may not reach."""
    raise AssertionError("reached past the database check")


def _configure_database(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    """Make the fixtures script see the given database URL, and no libpq redirect."""
    for name in dast_fixtures.LIBPQ_REDIRECT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(dast_fixtures, "get_settings", lambda: SimpleNamespace(database_url=url))


@pytest.mark.parametrize(
    "host",
    ["localhost", "localhost:5432", "127.0.0.1", "127.0.0.1:5432"],
    ids=["localhost", "localhost-port", "loopback", "loopback-port"],
)
def test_a_local_database_is_accepted(monkeypatch: pytest.MonkeyPatch, host: str) -> None:
    """A database on this machine lets the script go on."""
    _configure_database(monkeypatch, f"postgresql://{CREDENTIALS}@{host}/become")

    dast_fixtures.require_local_database()


@pytest.mark.parametrize(
    "url",
    [
        f"postgresql://{CREDENTIALS}@db.example.test/become",
        f"postgresql://{CREDENTIALS}@localhost.example.test/become",
        f"{SERVER}?host=db.example.test",
        f"{SERVER}?hostaddr=192.0.2.10",
        f"{SERVER}?service=elsewhere",
        f"{SERVER}?dsn=hostaddr%3D192.0.2.10",
        "postgresql:///become",
        "sqlite:///./become.db",
    ],
    ids=[
        "other-host",
        "localhost-prefix",
        "host-query",
        "hostaddr-query",
        "service-query",
        "dsn-query",
        "no-host",
        "sqlite",
    ],
)
def test_any_other_database_is_refused_without_printing_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], url: str
) -> None:
    """The script stops, and neither its message nor its output carries part of the URL."""
    _configure_database(monkeypatch, url)

    with pytest.raises(SystemExit) as stop:
        dast_fixtures.require_local_database()

    message = str(stop.value.code)
    printed = capsys.readouterr()
    assert "refusing to run" in message
    for part in (url, PASSWORD, "dastuser", "example.test", "192.0.2.10", "elsewhere", "become"):
        assert part not in message + printed.out + printed.err


def test_a_refused_database_stops_the_script_before_it_does_anything(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """No account is registered or verified and no file is written."""
    _configure_database(monkeypatch, f"postgresql://{CREDENTIALS}@db.example.test/become")
    monkeypatch.setattr(dast_fixtures, "httpx", SimpleNamespace(Client=_must_not_run))
    monkeypatch.setattr(dast_fixtures, "verify_email", _must_not_run)

    with pytest.raises(SystemExit):
        dast_fixtures.main(tmp_path)

    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("PGHOSTADDR", "192.0.2.10"),
        ("PGHOSTADDR", "127.0.0.1"),
        ("PGHOSTADDR", ""),
        ("PGPORT", "6543"),
        ("PGSERVICE", "elsewhere"),
        ("PGSERVICE", ""),
    ],
    ids=["hostaddr", "local-hostaddr", "empty-hostaddr", "port", "service", "empty-service"],
)
def test_a_libpq_redirect_in_the_environment_stops_the_script(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    name: str,
    value: str,
) -> None:
    """A local URL is not enough: nothing is done, and the value is not printed."""
    _configure_database(monkeypatch, SERVER)
    monkeypatch.setenv(name, value)
    monkeypatch.setattr(dast_fixtures, "httpx", SimpleNamespace(Client=_must_not_run))
    monkeypatch.setattr(dast_fixtures, "verify_email", _must_not_run)

    with pytest.raises(SystemExit) as stop:
        dast_fixtures.main(tmp_path)

    message = str(stop.value.code)
    printed = capsys.readouterr()
    assert name in message
    for part in filter(None, (value, SERVER, PASSWORD, "dastuser", "become")):
        assert part not in message + printed.out + printed.err
    assert list(tmp_path.iterdir()) == []


def test_pghost_beside_a_local_url_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    """The URL's host wins over PGHOST."""
    _configure_database(monkeypatch, SERVER)
    monkeypatch.setenv("PGHOST", "db.example.test")

    dast_fixtures.require_local_database()


def test_every_switched_off_operation_exists_in_the_api(monkeypatch: pytest.MonkeyPatch) -> None:
    """A renamed route cannot silently drop out of the exclusions."""
    monkeypatch.setattr(zap_spec, "KEPT_OPERATIONS", frozenset())

    switched_off = zap_spec.excluded_operations()

    assert switched_off
    assert switched_off - _operations(api_main.create_app().openapi()) == set()


def test_kept_operations_are_switched_off_in_the_config_yet_scanned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scan keeps only operations the configuration would otherwise drop."""
    kept = zap_spec.KEPT_OPERATIONS
    excluded = zap_spec.excluded_operations()
    monkeypatch.setattr(zap_spec, "KEPT_OPERATIONS", frozenset())
    switched_off = zap_spec.excluded_operations()

    assert kept
    assert kept <= switched_off
    assert kept & excluded == set()


def test_only_disabled_entries_that_are_not_kept_are_excluded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An enabled, unstated or kept entry stays in the scan."""
    config = tmp_path / "schemathesis.toml"
    config.write_text(CONFIG)
    monkeypatch.setattr(zap_spec, "KEPT_OPERATIONS", frozenset({("post", "/kept")}))

    assert zap_spec.excluded_operations(config) == {("delete", "/disabled")}


def test_the_zap_spec_drops_the_excluded_operations_and_binds_the_ids() -> None:
    """The pruned document of the real API reaches the fixture objects and nothing excluded."""
    excluded = zap_spec.excluded_operations()

    spec = zap_spec.prune_and_bind(api_main.create_app().openapi(), PROJECT_ID, USER_ID, excluded)

    _assert_pruned_and_bound(spec, excluded)


def test_the_zap_spec_script_writes_the_pruned_document_of_user_a(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The written file has the exclusions, the ids of user A and the default target."""
    document = api_main.create_app().openapi()
    response = SimpleNamespace(raise_for_status=lambda: None, json=lambda: document)
    fetched: list[str] = []

    def get(url: str, timeout: float) -> SimpleNamespace:
        fetched.append(url)
        return response

    monkeypatch.setattr(zap_spec, "httpx", SimpleNamespace(get=get))
    argv = ["make_zap_spec.py", str(tmp_path), "--api", "http://127.0.0.1:9"]
    monkeypatch.setattr(sys, "argv", argv)
    users = {"A": {"project_id": PROJECT_ID, "user_id": USER_ID}}
    (tmp_path / "fixtures.json").write_text(json.dumps({"users": users}))

    zap_spec.main()

    spec = json.loads((tmp_path / "zap" / "openapi.pruned.json").read_text())
    _assert_pruned_and_bound(spec, zap_spec.excluded_operations())
    assert fetched == ["http://127.0.0.1:9/openapi.json"]
    assert spec["servers"] == [{"url": "http://127.0.0.1:8000"}]


def test_the_control_app_alone_has_the_planted_route(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fault exists in the control app and in no application built the normal way."""
    shared = api_main.app
    # control_app.py adds its route to the app it imports from api.main, which is otherwise
    # the one object every test in this worker shares.
    monkeypatch.setattr(api_main, "app", api_main.create_app())

    control = _load("control_app")

    assert ("get", FAULT_PATH) in _operations(control.app.openapi())
    assert ("get", FAULT_PATH) not in _operations(api_main.create_app().openapi())
    assert FAULT_PATH in _route_paths(control.app)
    assert FAULT_PATH not in _route_paths(shared)

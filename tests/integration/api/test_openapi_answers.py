"""The observer of ``tests/guards/api_answer_guard.py`` sees what the document leaves out.

A test takes the violation it provokes, so the fixture that would fail it finds nothing.
"""

from uuid import uuid4

import pytest
from fastapi import APIRouter, FastAPI, HTTPException, Response
from fastapi.testclient import TestClient

from api.dependencies import require_project_member
from api.exceptions import InvitationNotFoundError
from api.openapi_responses import APP_RESPONSES
from api.routes import calculate, health
from tests.guards import api_answer_guard
from tests.integration.api.conftest import auth_header, register_and_login
from tests.unit.api.route_table import iter_api_routes

pytest_plugins = ["pytester"]
_PROJECT_PATH = "/api/v1/projects/{project_id}"


def _get_missing_project(client) -> int:
    token = register_and_login(client)
    path = _PROJECT_PATH.format(project_id=uuid4())
    return client.get(path, headers=auth_header(token)).status_code


def test_an_answer_of_a_removed_declaration_is_a_violation(client, monkeypatch):
    """
    GIVEN a route whose 404 declaration is taken away
    WHEN a request for a missing project is answered 404
    THEN the observer records the method, the path template and the status
    """
    # GIVEN
    route = next(
        r for r in iter_api_routes(client.app.routes)
        if r.path == _PROJECT_PATH and "GET" in r.methods
    )  # fmt: skip
    monkeypatch.delitem(route.responses, 404)
    monkeypatch.setattr(api_answer_guard, "_documents", {})

    # WHEN
    status = _get_missing_project(client)

    # THEN
    assert status == 404
    [violation] = api_answer_guard.take_violations()
    assert violation.startswith(f"GET {_PROJECT_PATH} -> 404: status not declared; body ")


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        (HTTPException(404, detail={"reason": "gone"}), "none of the declared shapes"),
        (HTTPException(404, detail="gone", headers={"content-type": "text/plain"}), "content type"),
        (HTTPException(418, detail="teapot"), "status not declared"),
        (InvitationNotFoundError(), "code 'invitation_not_found' not declared"),
    ],
    ids=["wrong-body", "wrong-content-type", "undeclared-status", "undeclared-code"],
)
def test_an_answer_the_document_does_not_describe_is_a_violation(client, answer, problem):
    """
    GIVEN a route dependency that refuses in a way the document does not describe
    WHEN the request is answered
    THEN the observer records what differs
    """

    # GIVEN
    def refuse() -> None:
        raise answer

    client.app.dependency_overrides[require_project_member] = refuse

    # WHEN
    _get_missing_project(client)

    # THEN
    [violation] = api_answer_guard.take_violations()
    assert problem in violation


def test_apps_of_the_same_routes_share_one_document():
    """
    GIVEN two apps with the same router and shared answers, one without those answers, and one
    with another router
    WHEN their documents are read
    THEN the first two share one document, and each of the others has its own
    """

    # GIVEN
    def build(responses: dict | None, router: APIRouter = health.router) -> FastAPI:
        app = FastAPI(responses=responses)
        app.include_router(router)
        return app

    # WHEN
    apps = (
        build(APP_RESPONSES),
        build(APP_RESPONSES),
        build(None),
        build(APP_RESPONSES, calculate.router),
    )
    first, second, bare, other = map(api_answer_guard.document_of, apps)

    # THEN
    assert second is first
    [declared, undeclared] = [
        document["paths"]["/api/v1/health"]["get"]["responses"] for document in (first, bare)
    ]
    assert "413" in declared
    assert "413" not in undeclared
    assert list(other["paths"]) == ["/api/v1/calculate"]


def test_a_route_of_a_test_is_not_checked():
    """
    GIVEN an app with a route a test built
    WHEN it answers a status nothing declares
    THEN the observer records nothing
    """
    # GIVEN
    app = FastAPI()

    @app.get("/own")
    def own() -> Response:
        return Response(status_code=418)

    # WHEN
    status = TestClient(app).get("/own").status_code

    # THEN
    assert status == 418
    assert api_answer_guard.take_violations() == []


_INNER_CONFTEST = "from tests.integration.api.conftest import _every_answer_is_declared  # noqa\n"
_INNER_TESTS = """
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api.current_user import get_current_user
from tests.integration.api.conftest import create_test_app

def teapot():
    raise HTTPException(418)

def test_bad():
    app = create_test_app()
    app.dependency_overrides[get_current_user] = teapot
    TestClient(app).get("/api/v1/users/me")

def test_clean():
    TestClient(create_test_app()).get("/api/v1/health")
"""


def test_a_test_that_got_an_undeclared_answer_fails(pytester):
    """GIVEN a bad and a clean test, WHEN they run with the fixture, THEN only the bad one fails."""
    pytester.makeconftest(_INNER_CONFTEST)
    pytester.makepyfile(_INNER_TESTS)

    result = pytester.runpytest_inprocess(
        "-p", "no:cacheprovider", "-o", "asyncio_default_fixture_loop_scope=function"
    )

    result.assert_outcomes(passed=2, errors=1)
    result.stdout.fnmatch_lines(["*undeclared answer(s):*", "GET /api/v1/users/me -> 418: *"])

"""The observer of ``tests/api_answer_guard.py`` sees what the document leaves out.

Each test makes the app answer something the document does not declare and reads the violation,
which it takes itself, so the fixture that would fail the test finds nothing.
"""

from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException, Response
from fastapi.testclient import TestClient

from api.dependencies import require_project_member
from tests import api_answer_guard
from tests.integration.api.conftest import auth_header, register_and_login
from tests.unit.api.route_table import iter_api_routes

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
    ],
    ids=["wrong-body", "wrong-content-type", "undeclared-status"],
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

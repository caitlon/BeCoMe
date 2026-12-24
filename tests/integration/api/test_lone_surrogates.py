"""A JSON body may hold a lone surrogate, half of a UTF-16 pair, which UTF-8 has no bytes for.

Such a body is refused with an ordinary 422 before it reaches the database, the password hash or
a log record. ``TestClient`` raises an exception that no handler answers, so a 500 fails here.
"""

import pytest

from tests.integration.api.conftest import (
    auth_header,
    create_project,
    register_and_login,
)
from tests.shared.helpers import DEFAULT_TEST_PASSWORD

# As a client writes it in JSON: the six characters of the escape.
LONE = r"\ud800"
JSON = {"Content-Type": "application/json"}
OPINION = '"lower_bound": 1, "peak": 2, "upper_bound": 3'

ANONYMOUS = [
    ("/auth/reset-password", f'{{"token": "t", "new_password": "{LONE}"}}'),
    ("/auth/reset-password", f'{{"token": "{LONE}", "new_password": "{DEFAULT_TEST_PASSWORD}"}}'),
    (
        "/auth/register",
        f'{{"email": "a@example.com", "password": "{DEFAULT_TEST_PASSWORD}",'
        f' "first_name": "{LONE}", "last_name": "B"}}',
    ),
    ("/auth/register", f'{{"{LONE}": 1}}'),
    ("/auth/forgot-password", f'{{"email": "{LONE}"}}'),
    ("/auth/refresh", f'"{LONE}"'),
    ("/auth/verify-email", f'{{"token": "t", "password": "{LONE}"}}'),
]

SIGNED_IN = [
    ("POST", "/projects", f'{{"name": "A{LONE}"}}'),
    ("POST", "/projects", f'{{"name": "A", "description": "{LONE}"}}'),
    ("POST", "/projects", f'{{"name": "A", "scale_unit": "{LONE}"}}'),
    ("PATCH", "/projects/{project}", f'{{"name": "A{LONE}"}}'),
    ("POST", "/projects/{project}/opinions", f'{{"position": "A{LONE}", {OPINION}}}'),
    ("POST", "/projects/{project}/invite", f'{{"email": "{LONE}@example.com"}}'),
    ("PUT", "/users/me", f'{{"first_name": "A{LONE}"}}'),
    (
        "PUT",
        "/users/me/password",
        f'{{"current_password": "{LONE}", "new_password": "{DEFAULT_TEST_PASSWORD}"}}',
    ),
    ("DELETE", "/users/me", f'{{"current_password": "{LONE}"}}'),
    ("POST", "/calculate", f'{{"experts": [{{"name": "{LONE}"}}]}}'),
]


def _assert_refused(response) -> None:
    """Check the usual 422 body, with the surrogate as readable text in it."""
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert isinstance(detail, list)
    assert {"type", "loc", "msg"} <= detail[0].keys()
    assert LONE in str(detail).replace("\\\\", "\\")


@pytest.mark.parametrize(("path", "body"), ANONYMOUS)
def test_a_body_without_sign_in_is_refused(client, path, body):
    """The routes open to anybody answer 422."""
    _assert_refused(client.post(f"/api/v1{path}", content=body, headers=JSON))


@pytest.mark.parametrize(("method", "path", "body"), SIGNED_IN)
def test_a_text_field_of_a_signed_in_route_is_refused(client, method, path, body):
    """A project, an opinion, a profile and a password answer 422 and store nothing."""
    # GIVEN
    token = register_and_login(client)
    project = create_project(client, token)

    # WHEN
    response = client.request(
        method,
        f"/api/v1{path.format(project=project['id'])}",
        content=body,
        headers={**JSON, **auth_header(token)},
    )

    # THEN
    _assert_refused(response)
    projects = client.get("/api/v1/projects", headers=auth_header(token)).json()
    assert [(row["name"], row["description"]) for row in projects] == [
        (project["name"], project["description"])
    ]


def test_a_refresh_token_is_answered_like_any_unknown_one(client):
    """The one text field without a length limit goes to the token reader, which refuses it."""
    response = client.post(
        "/api/v1/auth/refresh", content=f'{{"refresh_token": "{LONE}"}}', headers=JSON
    )

    assert response.status_code == 401


def test_a_whole_pair_and_every_script_stay_allowed(client):
    """An emoji written as its two escapes is ordinary text, as is any script."""
    # GIVEN
    token = register_and_login(client)
    name = "P\u0159\u00edklad \u4e2d\u6587 \U0001f600"

    # WHEN
    response = client.post(
        "/api/v1/projects",
        content='{"name": "P\\u0159\\u00edklad \\u4e2d\\u6587 \\ud83d\\ude00"}',
        headers={**JSON, **auth_header(token)},
    )

    # THEN
    assert response.status_code == 201
    assert response.json()["name"] == name

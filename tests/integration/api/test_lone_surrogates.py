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
    ("/auth/refresh", f'{{"refresh_token": "{LONE}"}}'),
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
    """A project, an opinion, a profile and a password answer 422, and the project stays."""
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


@pytest.mark.parametrize("raw", [b"\xed\xa0\x80", b"\xff"], ids=["surrogate", "no-utf-8"])
def test_bytes_that_are_no_text_are_refused(client, raw):
    """A body that is not sent as JSON is quoted in the answer as the bytes it holds."""
    response = client.post(
        "/api/v1/auth/forgot-password", content=raw, headers={"Content-Type": "text/plain"}
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["input"] == raw.decode("ascii", "backslashreplace")


@pytest.mark.parametrize("media_type", ["text/plain", "multipart/form-data; boundary=part"])
@pytest.mark.parametrize("byte", [b"\xff", b"a"], ids=["no-text", "text"])
def test_a_long_body_that_is_not_json_is_quoted_by_its_start(client, media_type, byte):
    """Up to 1024 bytes come back whole, a longer body by its first 1024 and its size."""
    # GIVEN
    whole, long = byte * 1024, byte * 1_000_000
    quoted = whole.decode("ascii", "backslashreplace")

    # WHEN
    answers = [
        client.post(
            "/api/v1/auth/forgot-password", content=body, headers={"Content-Type": media_type}
        )
        for body in (whole, long)
    ]

    # THEN
    assert [answer.status_code for answer in answers] == [422, 422]
    inputs = [answer.json()["detail"][0]["input"] for answer in answers]
    assert inputs == [quoted, f"{quoted}... (1000000 bytes)"]
    assert len(answers[1].content) < 6000


def test_a_long_body_is_quoted_up_to_a_whole_character(client):
    """A character on the border of the quoted part is left out, not written as an escape."""
    # GIVEN a two-byte letter on the last quoted byte and the one after it
    body = b"a" * 1023 + "\u010d".encode() + b"tail"

    # WHEN
    answer = client.post(
        "/api/v1/auth/forgot-password", content=body, headers={"Content-Type": "text/plain"}
    )

    # THEN
    assert answer.json()["detail"][0]["input"] == "a" * 1023 + "... (1029 bytes)"


def _multipart(values: dict[str, bytes], charset: str) -> dict:
    """Build a sign-in form whose content type names a charset."""
    parts = [
        f'--part\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode() + value
        for name, value in values.items()
    ]
    return {
        "content": b"\r\n".join([*parts, b"--part--\r\n"]),
        "headers": {"Content-Type": f"multipart/form-data; boundary=part; charset={charset}"},
    }


@pytest.mark.parametrize("charset", ["raw_unicode_escape", "unicode_escape", "utf-7"])
def test_a_login_form_is_read_as_utf_8_whatever_charset_it_names(client, charset):
    """An escape in the form stays the six typed characters, and the password is compared so."""
    # GIVEN an account whose password holds the characters of the escape
    password = f"{DEFAULT_TEST_PASSWORD}{LONE}"
    token = register_and_login(client)
    changed = client.put(
        "/api/v1/users/me/password",
        json={"current_password": DEFAULT_TEST_PASSWORD, "new_password": password},
        headers=auth_header(token),
    )
    assert changed.is_success, changed.text
    client.cookies.clear()
    form = {"username": b"test@example.com", "password": password.encode()}

    # WHEN
    response = client.post("/api/v1/auth/login", **_multipart(form, charset))

    # THEN
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("field", ["username", "password"])
@pytest.mark.parametrize("raw", [LONE.encode(), b"\xed\xa0\x80"], ids=["escape", "bytes"])
@pytest.mark.parametrize("charset", ["raw_unicode_escape", "utf-7", "utf-8"])
def test_no_multipart_login_form_yields_one(client, field, raw, charset):
    """The attempt is counted and compared as ordinary text: the answer to a wrong password."""
    form = {
        "username": b"a@example.com",
        "password": DEFAULT_TEST_PASSWORD.encode(),
        field: raw,
    }

    response = client.post("/api/v1/auth/login", **_multipart(form, charset))

    assert response.status_code == 401, response.text


@pytest.mark.parametrize("field", ["username", "password"])
@pytest.mark.parametrize("raw", ["%ED%A0%80", r"%5Cud800"], ids=["bytes", "escape"])
def test_no_urlencoded_login_form_yields_one(client, field, raw):
    """The ordinary form of the sign-in gives such text, too."""
    form = {"username": "a%40example.com", "password": "x", field: raw}

    response = client.post(
        "/api/v1/auth/login",
        content="&".join(f"{name}={value}" for name, value in form.items()),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )

    assert response.status_code == 401, response.text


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

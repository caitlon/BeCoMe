"""A 422 quotes the refused value, so its length has to stay apart from the length of the body."""

import json

import pytest

# What the longest answer may take: the list of errors, and the object around it.
ANSWER_LIMIT = 66_000
LONG = "a" * 1_000_000


class _Raw(str):
    """A part of a body that is JSON already."""


def _nested(levels: int) -> _Raw:
    """Return lists inside each other as JSON: the encoder of the test client ends sooner."""
    return _Raw("[" * levels + "]" * levels)


def _refused(client, path: str, body: object) -> list[dict]:
    """Send a JSON body that the schema refuses and return the errors of a short 422."""
    content = body if isinstance(body, _Raw) else json.dumps(body)
    response = client.post(
        f"/api/v1/auth/{path}", content=content, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422, response.text[:500]
    assert len(response.content) < ANSWER_LIMIT
    return response.json()["detail"]


@pytest.mark.parametrize(
    ("path", "missing"),
    [
        ("register", ["email", "password", "first_name", "last_name"]),
        ("forgot-password", ["email"]),
    ],
)
@pytest.mark.parametrize(
    "value",
    [LONG, [0] * 300_000, {"a": {"b": [LONG]}}, _nested(5000)],
    ids=["text", "list", "nested", "deeply-nested"],
)
def test_a_long_object_without_the_expected_fields(client, path, missing, value):
    """Each missing field is named, and the long object is in none of the errors."""
    # WHEN
    text = value if isinstance(value, _Raw) else json.dumps(value)
    detail = _refused(client, path, _Raw(f'{{"unexpected": {text}}}'))

    # THEN
    errors = [error for error in detail if error["type"] == "missing"]
    assert [error["loc"] for error in errors] == [["body", field] for field in missing]
    assert [error["msg"] for error in errors] == ["Field required"] * len(missing)
    assert not any("input" in error for error in errors)


@pytest.mark.parametrize(
    ("text", "start"),
    [(LONG, "a" * 1024), ("\ud800" + LONG[1:], r"\ud800" + "a" * 1023)],
    ids=["ordinary", "lone-surrogate"],
)
def test_a_long_text_is_quoted_by_its_start(client, text, start):
    """The start and the size of a long text come back, a lone surrogate as its escape."""
    # WHEN
    detail = _refused(client, "forgot-password", {"email": text})

    # THEN
    assert [error["loc"] for error in detail] == [["body", "email"]]
    assert detail[0]["input"] == f"{start}... (1000000 characters)"


def test_a_long_name_of_an_unexpected_field_is_quoted_by_its_start(client):
    """The name stands in the place of the error, which is shortened like a value."""
    # WHEN
    detail = _refused(client, "verify-email", {"token": "t", "password": "p", LONG: 1})

    # THEN
    assert [error["type"] for error in detail] == ["extra_forbidden"]
    assert detail[0]["loc"] == ["body", "a" * 1024 + "... (1000000 characters)"]


def test_many_unexpected_fields_are_named_up_to_the_limit(client):
    """The errors keep their order and end where the answer would grow too long."""
    # GIVEN
    names = [f"field{number}" for number in range(50_000)]

    # WHEN
    detail = _refused(
        client, "verify-email", {"token": "t", "password": "p", **dict.fromkeys(names, 0)}
    )

    # THEN
    assert len(json.dumps(detail)) > 60_000
    assert [error["loc"][1] for error in detail] == names[: len(detail)]


def test_characters_that_grow_as_escapes_keep_to_the_limit(client):
    """A control character takes six in JSON, and the limit counts all six."""
    # GIVEN
    body = {f"{number}\u0001" + "\u0001" * 1000: "\u0001" * 1000 for number in range(100)}

    # WHEN
    detail = _refused(client, "verify-email", {"token": "t", "password": "p", **body})

    # THEN
    assert 1 < len(detail) < 100
    assert len(json.dumps(detail)) < ANSWER_LIMIT

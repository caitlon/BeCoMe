"""Every ``date-time`` field of the API reaches the client in UTC, with the offset written as ``Z``.

The operations and fields to check are read from the OpenAPI document, so a new endpoint or
timestamp field fails here until the scenario calls it and sees a value.

The PostgreSQL run needs pg_ctl and is skipped without it.
"""

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from tests.integration.api.conftest import create_project
from tests.integration.api.tenant_helpers import Account, invite, register_account
from tests.shared.helpers import auth_header
from tests.shared.pgvector import PG_CTL

# Far below the smallest time zone offset, so a value shifted by one fails.
_MAX_AGE = timedelta(minutes=5)
_PROJECTS = "/api/v1/projects"
_PROJECT = "/api/v1/projects/{project_id}"


def _date_time_fields(
    schema: dict[str, Any], components: dict[str, Any], path: tuple[str, ...] = ()
) -> Iterator[tuple[str, ...]]:
    """Yield the path of every ``date-time`` value in the objects, arrays and unions of a schema.

    Maps with free keys and tuples are not followed, because none in a response holds a timestamp.

    :param schema: Schema node of the OpenAPI document
    :param components: Named schemas that ``$ref`` points into
    :param path: Keys leading to the node, with ``[]`` standing for each item of an array
    :return: One path per field
    """
    if "$ref" in schema:
        referred = components[schema["$ref"].rsplit("/", 1)[1]]
        yield from _date_time_fields(referred, components, path)
        return
    if schema.get("format") == "date-time":
        yield path
    for keyword in ("anyOf", "oneOf", "allOf"):
        for branch in schema.get(keyword, []):
            yield from _date_time_fields(branch, components, path)
    if "items" in schema:
        yield from _date_time_fields(schema["items"], components, (*path, "[]"))
    for name, child in schema.get("properties", {}).items():
        yield from _date_time_fields(child, components, (*path, name))


def _declared_fields(openapi: dict[str, Any]) -> set[tuple[str, str, int, tuple[str, ...]]]:
    """Collect the ``date-time`` fields of every successful JSON response.

    :param openapi: The application's OpenAPI document
    :return: One ``(method, path, status, field)`` entry per field
    """
    components = openapi["components"]["schemas"]
    return {
        (method.upper(), path, int(status), field)
        for path, operations in openapi["paths"].items()
        for method, operation in operations.items()
        for status, response in operation["responses"].items()
        if status.startswith("2")
        for field in _date_time_fields(
            response.get("content", {}).get("application/json", {}).get("schema", {}), components
        )
    }


def _values_at(body: Any, field: Sequence[str]) -> Iterator[Any]:
    """Yield the values a response body holds at a field path.

    :param body: Parsed JSON body, or a part of it
    :param field: Path as ``_date_time_fields`` yields it
    :return: Every value found; nothing below a null parent or an empty array
    """
    if not field:
        yield body
    elif body is not None:
        head, *rest = field
        for child in body if head == "[]" else [body[head]]:
            yield from _values_at(child, rest)


def _call_every_timestamped_operation(client: TestClient) -> list[tuple[str, str, int, Any]]:
    """Seed one account's data and call each operation that returns a timestamp.

    :param client: Test client instance
    :return: One ``(method, path, status, body)`` entry per call
    """
    owner = register_account(client, "stamps-owner@example.com")
    expert = register_account(client, "stamps-expert@example.com")
    host = register_account(client, "stamps-host@example.com")
    calls: list[tuple[str, str, int, Any]] = []

    def send(method: str, path: str, account: Account, json: dict | None = None, **ids: str) -> Any:
        response = client.request(
            method, path.format(**ids), json=json, headers=auth_header(account.token)
        )
        assert response.is_success, f"{method} {path}: {response.text}"
        calls.append((method, path, response.status_code, response.json()))
        return response.json()

    project_id = send("POST", _PROJECTS, owner, json={"name": "Timestamps"})["id"]
    invitation = send(
        "POST", _PROJECT + "/invite", owner, json={"email": expert.email}, project_id=project_id
    )
    send("GET", _PROJECT + "/invitations", owner, project_id=project_id)
    send("GET", "/api/v1/invitations", expert)
    send(
        "POST",
        "/api/v1/invitations/{invitation_id}/accept",
        expert,
        invitation_id=invitation["id"],
    )
    opinion = {"position": "Expert", "lower_bound": 40.0, "peak": 60.0, "upper_bound": 80.0}
    send("POST", _PROJECT + "/opinions", owner, json=opinion, project_id=project_id)
    send("GET", _PROJECT + "/opinions", owner, project_id=project_id)
    send("GET", _PROJECT + "/result", owner, project_id=project_id)
    send("GET", _PROJECTS, owner)
    send("GET", _PROJECT, owner, project_id=project_id)
    send("PATCH", _PROJECT, owner, json={"description": "Changed"}, project_id=project_id)
    send("GET", _PROJECT + "/members", owner, project_id=project_id)
    # An invitation the owner has not answered, so the export lists a received one.
    elsewhere = create_project(client, host.token, "Elsewhere")
    invite(client, host, elsewhere["id"], owner.email)
    send("GET", "/api/v1/users/me/export", owner)
    send(
        "POST",
        _PROJECT + "/transfer-ownership",
        owner,
        json={"new_admin_id": expert.user_id},
        project_id=project_id,
    )
    return calls


def _assert_every_timestamp_is_utc(client: TestClient) -> None:
    """Check each declared ``date-time`` field against the raw strings the API sends.

    :param client: Test client instance
    """
    declared = _declared_fields(client.app.openapi())
    assert declared, "the OpenAPI document declares no date-time response field"

    checked = set()
    for method, path, status, body in _call_every_timestamped_operation(client):
        for entry in declared:
            if entry[:3] != (method, path, status):
                continue
            for value in _values_at(body, entry[3]):
                if value is None:
                    continue
                assert value.endswith("Z"), f"{entry}: {value!r} is not written in UTC"
                age = datetime.now(UTC) - datetime.fromisoformat(value)
                assert abs(age) < _MAX_AGE, f"{entry}: {value!r} is not the current time"
                checked.add(entry)

    assert checked == declared, f"never seen with a value: {sorted(declared - checked)}"


class TestResponseTimestamps:
    """Timestamps on the SQLite database of the integration tests."""

    def test_every_date_time_field_is_sent_in_utc(self, client):
        """
        GIVEN accounts with projects, opinions, a result and invitations
        WHEN every operation that declares a date-time field is called
        THEN each such field is the current time in UTC, ending in Z
        """
        _assert_every_timestamp_is_utc(client)


@pytest.mark.skipif(PG_CTL is None, reason="PostgreSQL not installed (pg_ctl not found in PATH)")
class TestResponseTimestampsOnPostgreSQL:
    """Timestamps read from timestamptz columns by sessions far from UTC."""

    @pytest.fixture
    def test_engine(self, postgresql_with_schema):
        """Point the shared ``client`` fixture at PostgreSQL with its sessions in Tokyo."""
        info = postgresql_with_schema.info
        engine = create_engine(
            f"postgresql+psycopg2://{info.user}:@{info.host}:{info.port}/{info.dbname}",
            connect_args={"options": "-c timezone=Asia/Tokyo"},
        )
        yield engine
        engine.dispose()

    def test_every_date_time_field_is_sent_in_utc(self, client, test_engine):
        """
        GIVEN a PostgreSQL database whose sessions run in Asia/Tokyo
        WHEN every operation that declares a date-time field is called
        THEN each such field is the current time in UTC, ending in Z
        """
        with test_engine.connect() as connection:
            assert connection.execute(text("SHOW timezone")).scalar() == "Asia/Tokyo"

        _assert_every_timestamp_is_utc(client)

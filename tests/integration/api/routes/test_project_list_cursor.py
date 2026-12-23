"""The cursor of ``GET /api/v1/projects``.

A page after a cursor starts below the named row in ``created_at DESC, id DESC``, so a project
created or deleted between two pages moves no other row. The paging tests run on SQLite and on
PostgreSQL; the PostgreSQL run needs pg_ctl and is skipped without it.
"""

from base64 import urlsafe_b64encode
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import create_engine

from api.db.models import MemberRole, Project, ProjectMember
from tests.integration.api.conftest import (
    app_session,
    auth_header,
    register_and_login,
    stored_accounts,
)
from tests.shared.pgvector import PG_CTL

_PROJECTS = "/api/v1/projects"
_NOW = datetime(2026, 1, 1, 12, 0, 0, 500_000, tzinfo=UTC)
_MINUTE = timedelta(minutes=1)
_MICROSECOND = timedelta(microseconds=1)

_ROW = UUID("0f8fad5b-d9cb-469f-a165-70867728950e")
_TIME = "2026-01-02T03:04:05.000006+00:00"


def _value(text: str) -> str:
    """Write a text the way the API writes a cursor."""
    return urlsafe_b64encode(text.encode()).decode().rstrip("=")


_VALID = _value(f"{_TIME}|{_ROW}")


def _account(client, email: str = "owner@example.com") -> tuple[dict[str, str], UUID]:
    """Register an account and return its headers and user id."""
    token = register_and_login(client, email)
    return auth_header(token), stored_accounts(client, email)[0]["id"]


def _seed(client, owner_id: UUID, rows: dict[int, datetime]) -> None:
    """Insert one project of the owner per entry, with a chosen id and creation time.

    :param client: Test client with the integration app
    :param owner_id: Admin of the projects
    :param rows: Creation time by the integer value of the project id
    """
    with app_session(client) as session:
        for number, created_at in rows.items():
            project_id = UUID(int=number)
            session.add(
                Project(id=project_id, name=f"P{number}", admin_id=owner_id, created_at=created_at)
            )
            session.add(
                ProjectMember(project_id=project_id, user_id=owner_id, role=MemberRole.ADMIN)
            )
        session.commit()


def _page(client, headers: dict[str, str], **params: int | str) -> list[dict]:
    response = client.get(_PROJECTS, params=params, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _numbers(page: list[dict]) -> list[int]:
    return [UUID(row["id"]).int for row in page]


def _walk(client, headers: dict[str, str], limit: int, by: str = "cursor") -> list[int]:
    """Page to the end of the list, by cursor or by offset, and return the ids as received."""
    seen: list[int] = []
    params: dict[str, int | str] = {"limit": limit}
    for _ in range(20):
        page = _page(client, headers, **params)
        seen += _numbers(page)
        if len(page) < limit:
            return seen
        params[by] = page[-1]["cursor"] if by == "cursor" else len(seen)
    pytest.fail(f"paging did not end: {seen}")


class TestProjectCursorPaging:
    """Pages of the project list on the SQLite database of the integration tests."""

    def test_a_project_created_between_two_pages_moves_no_row(self, client):
        """
        GIVEN a first page of a list
        WHEN a newer project appears before the next page is asked for
        THEN the next page holds the rows that followed the first one
        """
        # GIVEN
        headers, owner_id = _account(client)
        _seed(client, owner_id, {n: _NOW + n * _MINUTE for n in range(1, 5)})
        first = _page(client, headers, limit=2)

        # WHEN
        _seed(client, owner_id, {5: _NOW + 5 * _MINUTE})
        second = _page(client, headers, limit=2, cursor=first[-1]["cursor"])

        # THEN
        assert _numbers(first) == [4, 3]
        assert _numbers(second) == [2, 1]

    @pytest.mark.parametrize(
        "deleted", [pytest.param(4, id="a-row-read"), pytest.param(3, id="the-cursor-row")]
    )
    def test_a_project_deleted_between_two_pages_skips_no_row(self, client, deleted):
        """
        GIVEN a first page of a list
        WHEN one of its projects, also the one the cursor names, is deleted
        THEN the next page holds the rows that followed the first one
        """
        # GIVEN
        headers, owner_id = _account(client)
        _seed(client, owner_id, {n: _NOW + n * _MINUTE for n in range(1, 5)})
        first = _page(client, headers, limit=2)

        # WHEN
        response = client.delete(f"{_PROJECTS}/{UUID(int=deleted)}", headers=headers)
        second = _page(client, headers, limit=2, cursor=first[-1]["cursor"])

        # THEN
        assert response.status_code == 204
        assert _numbers(second) == [2, 1]

    @pytest.mark.parametrize("by", ["cursor", "offset"])
    def test_projects_of_one_time_are_ordered_by_id_across_pages(self, client, by):
        """
        GIVEN three projects created at one instant, with page borders between them
        WHEN the list is paged by cursor or by offset
        THEN they come highest id first, each once
        """
        # GIVEN
        headers, owner_id = _account(client)
        tied = _NOW + _MINUTE
        _seed(client, owner_id, {1: _NOW, 2: tied, 3: tied, 4: tied, 5: _NOW + 2 * _MINUTE})

        # WHEN
        seen = _walk(client, headers, limit=2, by=by)

        # THEN
        assert seen == [5, 4, 3, 2, 1]

    def test_times_a_microsecond_apart_are_kept_apart(self, client):
        """
        GIVEN two projects created a microsecond apart, the newer one with the lower id
        WHEN the border between two pages falls between them
        THEN the older one opens the second page
        """
        # GIVEN
        headers, owner_id = _account(client)
        _seed(client, owner_id, {1: _NOW + _MICROSECOND, 2: _NOW})

        # WHEN
        seen = _walk(client, headers, limit=1)

        # THEN
        assert seen == [1, 2]

    def test_paging_to_the_end_yields_each_own_project_once(self, client):
        """
        GIVEN two accounts whose projects interleave in time, some at one instant
        WHEN one of them pages its list row by row to the end
        THEN it receives each of its own projects exactly once and none of the other's
        """
        # GIVEN
        headers, owner_id = _account(client)
        _, other_id = _account(client, "other@example.com")
        _seed(client, owner_id, {1: _NOW, 3: _NOW, 5: _NOW + _MINUTE, 7: _NOW + _MICROSECOND})
        _seed(client, other_id, {2: _NOW, 6: _NOW + _MINUTE, 8: _NOW + 2 * _MINUTE})

        # WHEN
        seen = _walk(client, headers, limit=1)

        # THEN
        assert seen == [5, 7, 3, 1]

    def test_a_cursor_of_a_foreign_project_gives_only_own_rows(self, client):
        """
        GIVEN another account's project created between two of the caller's
        WHEN the caller sends that project's cursor
        THEN the answer holds the caller's older project and nothing of the other account
        """
        # GIVEN
        headers, owner_id = _account(client)
        other_headers, other_id = _account(client, "other@example.com")
        _seed(client, owner_id, {1: _NOW, 3: _NOW + 2 * _MINUTE})
        _seed(client, other_id, {2: _NOW + _MINUTE})
        (foreign,) = _page(client, other_headers)

        # WHEN
        page = _page(client, headers, cursor=foreign["cursor"])

        # THEN
        assert _numbers(page) == [1]


@pytest.mark.skipif(PG_CTL is None, reason="PostgreSQL not installed (pg_ctl not found in PATH)")
class TestProjectCursorPagingOnPostgreSQL(TestProjectCursorPaging):
    """The same pages from timestamptz and uuid columns, in sessions far from UTC."""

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


class TestProjectCursorRequests:
    """Which requests the list accepts, and where a cursor appears."""

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param("", id="empty"),
            pytest.param("junk", id="junk"),
            pytest.param("zaz\u00f3", id="non-ascii"),
            pytest.param(_value(f"{_TIME}|not-a-uuid"), id="bad-uuid"),
            pytest.param(_value(f"2026-01-02T03:04:05.000006|{_ROW}"), id="naive-time"),
            pytest.param(_value(f"2026-01-02T08:04:05.000006+05:00|{_ROW}"), id="offset"),
            pytest.param(_value(f"0001-01-01T00:00:00.000000+14:00|{_ROW}"), id="before-min"),
            pytest.param(_value(f"9999-12-31T23:59:59.999999-14:00|{_ROW}"), id="after-max"),
            pytest.param(_value(f"2026-01-02T03:04:05+00:00|{_ROW}"), id="no-microseconds"),
            pytest.param(_value(f"{_TIME}|{str(_ROW).upper()}"), id="uuid-in-upper-case"),
            pytest.param(f"{_VALID}=", id="padded"),
            pytest.param(f"{_VALID}!", id="character-outside-the-alphabet"),
        ],
    )
    def test_an_unreadable_cursor_is_refused(self, client, value):
        """
        GIVEN a value that is not a cursor as the API writes one
        WHEN it is sent as a cursor
        THEN the answer is 422 with a fixed text
        """
        # GIVEN
        headers, _ = _account(client)

        # WHEN
        response = client.get(_PROJECTS, params={"cursor": value}, headers=headers)

        # THEN
        assert response.status_code == 422
        assert response.json() == {"detail": "The cursor cannot be read"}

    @pytest.mark.parametrize(
        ("offset", "status", "body"),
        [
            pytest.param(0, 200, [], id="zero"),
            pytest.param(
                1, 422, {"detail": "A cursor cannot be combined with an offset"}, id="one"
            ),
        ],
    )
    def test_a_cursor_goes_with_no_offset_but_zero(self, client, offset, status, body):
        """
        GIVEN a readable cursor
        WHEN it is sent beside an offset
        THEN offset zero is accepted and any other offset is refused with 422
        """
        # GIVEN
        headers, _ = _account(client)

        # WHEN
        response = client.get(
            _PROJECTS, params={"cursor": _VALID, "offset": offset}, headers=headers
        )

        # THEN
        assert response.status_code == status
        assert response.json() == body

    def test_a_cursor_over_the_length_cap_is_a_validation_error(self, client):
        """
        GIVEN a value longer than any cursor
        WHEN it is sent as a cursor
        THEN the answer is the validation list of a 422
        """
        # GIVEN
        headers, _ = _account(client)

        # WHEN
        response = client.get(_PROJECTS, params={"cursor": "a" * 129}, headers=headers)

        # THEN
        assert response.status_code == 422
        (error,) = response.json()["detail"]
        assert (error["type"], error["loc"]) == ("string_too_long", ["query", "cursor"])

    def test_only_the_list_carries_a_cursor(self, client):
        """
        GIVEN a project
        WHEN it is read in the list and on its own
        THEN the row of the list has a cursor and the single project has none
        """
        # GIVEN
        headers, owner_id = _account(client)
        _seed(client, owner_id, {1: _NOW})

        # WHEN
        (row,) = _page(client, headers)
        single = client.get(f"{_PROJECTS}/{UUID(int=1)}", headers=headers)

        # THEN
        assert row["cursor"]
        assert single.status_code == 200
        assert "cursor" not in single.json()

"""A write checks the caller and the project again, in the transaction that writes.

Another request can commit between the access check and the route's own work. Each test makes such
a change at exactly that moment and then lets the route go on.
"""

import inspect
from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlmodel import Session

from api.db.models import Project
from api.dependencies import (
    RequireProjectAccess,
    require_project_admin,
    require_project_member,
)
from api.schemas.project import ProjectUpdate
from api.services.calculation_service import CalculationService
from api.services.project_membership_service import ProjectMembershipService
from api.services.project_service import ProjectService
from tests.guards.api_answer_guard import document_of
from tests.integration.api.conftest import app_session, auth_header
from tests.integration.api.tenant_helpers import (
    ADMIN_ROUTES,
    Account,
    Team,
    capture_state,
    invite,
    make_team,
    register_account,
    send_route,
)
from tests.unit.api.route_table import iter_api_routes, project_access_levels

_ADMIN_WRITES = [name for name in ADMIN_ROUTES if name != "list_invitations"]
_OWNER_CHANGED = {
    "detail": "The project owner changed while this request was being processed. "
    "Reload the project and try again."
}
_NO_PROJECT = {"detail": "Project not found"}


def _change_after_access_check(
    client: TestClient, change: Callable[[Session], object]
) -> list[bool]:
    """Commit a change just after the next access check has let its request through.

    The change is made through a session of its own on the app's engine.

    :param client: Test client whose app has get_session overridden
    :param change: Makes the change of the other request and commits it
    :return: A list that holds one entry once the change has been made
    """
    made: list[bool] = []

    def changing_after(access: RequireProjectAccess) -> Callable[..., Project]:
        def check(**arguments: Any) -> Project:
            project = access(**arguments)
            if not made:
                made.append(True)
                with app_session(client) as session:
                    change(session)
            return project

        # FastAPI reads the parameters of a dependency from its signature.
        check.__signature__ = inspect.signature(access)
        return check

    for access in (require_project_admin, require_project_member):
        client.app.dependency_overrides[access] = changing_after(access)
    return made


def _transfer(client: TestClient, team: Team, old: Account, new: Account) -> None:
    """Move the team's project from one member to another."""
    with app_session(client) as session:
        ProjectService(session).transfer_ownership(
            UUID(team.project_id), UUID(new.user_id), admin_id=UUID(old.user_id)
        )


def _delete_project(team: Team) -> Callable[[Session], object]:
    """Delete the team's project, as its admin."""
    return lambda session: ProjectService(session).delete_project(
        UUID(team.project_id), admin_id=UUID(team.admin.user_id)
    )


def _request_context(client: TestClient, team: Team) -> dict[str, str]:
    """Make what the admin routes are aimed at: a member, a free address and an invitation."""
    invitee = register_account(client, f"{uuid4().hex}@example.com")
    pending = register_account(client, f"{uuid4().hex}@example.com")
    invitation = invite(client, team.admin, team.project_id, pending.email)
    return {
        "target_id": team.other_expert.user_id,
        "actor_id": team.other_expert.user_id,
        "invitee_email": invitee.email,
        "invitation_id": invitation["id"],
    }


def _submit(client: TestClient, account: Account, project_id: str, *values: float) -> Response:
    """Submit an opinion with the given lower bound, peak and upper bound."""
    lower_bound, peak, upper_bound = values
    return client.post(
        f"/api/v1/projects/{project_id}/opinions",
        json={
            "position": "Expert",
            "lower_bound": lower_bound,
            "peak": peak,
            "upper_bound": upper_bound,
        },
        headers=auth_header(account.token),
    )


@pytest.mark.parametrize("route", _ADMIN_WRITES)
def test_an_admin_who_lost_the_project_changes_nothing(client, route):
    """Another request made someone else the admin after the access check."""
    # GIVEN the state a transfer to the expert leaves, read and then undone
    team = make_team(client, "lost", "Lost")
    context = _request_context(client, team)
    _transfer(client, team, team.admin, team.expert)
    before = capture_state(client, team.expert, team.project_id)
    _transfer(client, team, team.expert, team.admin)
    made = _change_after_access_check(
        client,
        lambda session: ProjectService(session).transfer_ownership(
            UUID(team.project_id), UUID(team.expert.user_id), admin_id=UUID(team.admin.user_id)
        ),
    )

    # WHEN
    response = send_route(client, route, team.admin.token, team.project_id, **context)

    # THEN
    assert made
    assert (response.status_code, response.json()) == (409, _OWNER_CHANGED)
    assert capture_state(client, team.expert, team.project_id) == before


def test_every_admin_write_declares_the_refusal_of_a_lost_admin(client):
    """The document lists the answer also where another refusal already has its status."""
    # GIVEN
    paths = document_of(client.app)["paths"]

    # WHEN
    writes = [
        (route.path, method.lower())
        for route in iter_api_routes(client.app.routes)
        if "admin" in project_access_levels(route)
        for method in route.methods - {"GET"}
    ]

    # THEN
    assert len(writes) == len(_ADMIN_WRITES)
    for route_path, method in writes:
        description = paths[route_path][method]["responses"]["409"]["description"]
        assert _OWNER_CHANGED["detail"] in description, (method, route_path)


def test_a_removed_member_submits_no_opinion(client):
    """The admin removed the expert after the expert's access check."""
    # GIVEN
    team = make_team(client, "removed", "Removed")
    missing = send_route(client, "submit_opinion", team.expert.token, str(uuid4()))
    made = _change_after_access_check(
        client,
        lambda session: ProjectMembershipService(session).remove_member(
            UUID(team.project_id),
            UUID(team.expert.user_id),
            CalculationService(session),
            admin_id=UUID(team.admin.user_id),
        ),
    )

    # WHEN
    response = send_route(client, "submit_opinion", team.expert.token, team.project_id)

    # THEN the answer of a missing project, and no opinion of the removed expert
    assert made
    assert (response.status_code, response.json()) == (404, missing.json())
    opinions = capture_state(client, team.admin, team.project_id)["opinions"]
    assert [row[1] for row in opinions] == [team.other_expert.user_id]


def test_an_opinion_outside_a_narrowed_scale_is_refused(client):
    """The admin narrowed the scale after the expert's access check."""
    # GIVEN values that fit the scale the access check saw and not the narrowed one
    team = make_team(client, "narrow", "Narrow")
    opinions = capture_state(client, team.admin, team.project_id)["opinions"]
    made = _change_after_access_check(
        client,
        lambda session: ProjectService(session).update_project(
            UUID(team.project_id), ProjectUpdate(scale_max=90), admin_id=UUID(team.admin.user_id)
        ),
    )

    # WHEN
    response = _submit(client, team.expert, team.project_id, 85.0, 92.0, 95.0)

    # THEN the answer is the one the same request gets with no race
    assert made
    without_race = _submit(client, team.expert, team.project_id, 85.0, 92.0, 95.0)
    assert without_race.status_code == 422
    assert (response.status_code, response.json()) == (422, without_race.json())
    assert capture_state(client, team.admin, team.project_id)["opinions"] == opinions


@pytest.mark.parametrize("route", [*_ADMIN_WRITES, "submit_opinion"])
def test_a_write_to_a_deleted_project_is_not_found(client, route):
    """The project was deleted after the access check."""
    # GIVEN
    team = make_team(client, "gone", "Gone")
    context = _request_context(client, team)
    made = _change_after_access_check(client, _delete_project(team))

    # WHEN
    response = send_route(client, route, team.admin.token, team.project_id, **context)

    # THEN
    assert made
    assert (response.status_code, response.json()) == (404, _NO_PROJECT)

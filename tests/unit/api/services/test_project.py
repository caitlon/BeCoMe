"""Unit tests for ProjectService."""

from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from api.db.models import MemberRole, Project, ProjectMember, User
from api.exceptions import (
    MemberNotFoundError,
    ProjectNotFoundError,
    ProjectOwnershipChangedError,
    ScaleExcludesOpinionsError,
    ScaleRangeError,
)
from api.schemas.project import ProjectCreate, ProjectUpdate
from api.services.base import BaseService
from api.services.project_service import ProjectService


def _lock_rows(project: Project) -> list[object]:
    """What the lock reads for the admin: the project, then the admin's membership."""
    return [
        project,
        ProjectMember(project_id=project.id, user_id=project.admin_id, role=MemberRole.ADMIN),
    ]


class TestBaseService:
    """Tests for BaseService base class."""

    def test_session_property_returns_session(self):
        """Session property returns the injected session."""
        # GIVEN
        mock_session = MagicMock()
        service = BaseService(mock_session)

        # WHEN
        result = service.session

        # THEN
        assert result is mock_session


class TestProjectServiceCreateProject:
    """Tests for ProjectService.create_project method."""

    def test_creates_project_with_admin_membership(self):
        """Project is created and user becomes admin."""
        # GIVEN
        mock_session = MagicMock()
        service = ProjectService(mock_session)
        user_id = uuid4()
        data = ProjectCreate(name="Test Project", scale_min=0, scale_max=100)

        # WHEN
        project = service.create_project(user_id, data)

        # THEN
        assert project.name == "Test Project"
        assert project.admin_id == user_id
        assert mock_session.add.call_count == 2  # project + membership
        mock_session.flush.assert_called_once()
        mock_session.commit.assert_called_once()
        mock_session.refresh.assert_called_once()

    def test_creates_project_with_description(self):
        """Project is created with optional description."""
        # GIVEN
        mock_session = MagicMock()
        service = ProjectService(mock_session)
        user_id = uuid4()
        data = ProjectCreate(
            name="Described Project",
            description="A test description",
            scale_min=1,
            scale_max=10,
            scale_unit="points",
        )

        # WHEN
        project = service.create_project(user_id, data)

        # THEN
        assert project.name == "Described Project"
        assert project.description == "A test description"
        assert project.scale_min == 1
        assert project.scale_max == 10
        assert project.scale_unit == "points"


class TestProjectServiceGetProject:
    """Tests for ProjectService.get_project method."""

    def test_returns_project_when_found(self):
        """Returns project when ID exists."""
        # GIVEN
        project_id = uuid4()
        expected_project = Project(
            id=project_id,
            name="Found Project",
            admin_id=uuid4(),
            scale_min=0,
            scale_max=100,
        )
        mock_session = MagicMock()
        mock_session.get.return_value = expected_project
        service = ProjectService(mock_session)

        # WHEN
        result = service.get_project(project_id)

        # THEN
        assert result == expected_project
        mock_session.get.assert_called_once_with(Project, project_id)

    def test_returns_none_when_not_found(self):
        """Returns None when project doesn't exist."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.get.return_value = None
        service = ProjectService(mock_session)

        # WHEN
        result = service.get_project(uuid4())

        # THEN
        assert result is None


class TestProjectServiceUpdateProject:
    """Tests for ProjectService.update_project method."""

    def test_updates_project_fields(self):
        """Project fields are updated."""
        # GIVEN
        project_id = uuid4()
        project = Project(
            id=project_id,
            name="Original",
            description=None,
            admin_id=uuid4(),
            scale_min=0,
            scale_max=100,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = _lock_rows(project)
        service = ProjectService(mock_session)
        data = ProjectUpdate(name="Updated", description="New description")

        # WHEN
        result = service.update_project(project_id, data, admin_id=project.admin_id)

        # THEN
        assert result.name == "Updated"
        assert result.description == "New description"
        mock_session.commit.assert_called_once()

    def test_raises_error_when_project_not_found(self):
        """ProjectNotFoundError is raised when project doesn't exist."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        service = ProjectService(mock_session)
        data = ProjectUpdate(name="Updated")

        # WHEN/THEN
        with pytest.raises(ProjectNotFoundError, match="not found"):
            service.update_project(uuid4(), data, admin_id=uuid4())

    def test_validates_scale_range_on_update(self):
        """ScaleRangeError is raised when scale range becomes invalid."""
        # GIVEN
        project_id = uuid4()
        project = Project(
            id=project_id,
            name="Test",
            admin_id=uuid4(),
            scale_min=0,
            scale_max=100,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = _lock_rows(project)
        service = ProjectService(mock_session)
        data = ProjectUpdate(scale_min=150)  # Greater than scale_max

        # WHEN/THEN
        with pytest.raises(ScaleRangeError, match="scale_min"):
            service.update_project(project_id, data, admin_id=project.admin_id)

    def test_validates_equal_scale_values(self):
        """ScaleRangeError is raised when scale_min equals scale_max."""
        # GIVEN
        project_id = uuid4()
        project = Project(
            id=project_id,
            name="Test",
            admin_id=uuid4(),
            scale_min=0,
            scale_max=100,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = _lock_rows(project)
        service = ProjectService(mock_session)
        data = ProjectUpdate(scale_max=0)  # Equal to scale_min

        # WHEN/THEN
        with pytest.raises(ScaleRangeError, match="scale_min"):
            service.update_project(project_id, data, admin_id=project.admin_id)

    def test_updates_scale_min_only(self):
        """Only scale_min is updated when provided."""
        # GIVEN
        project_id = uuid4()
        project = Project(
            id=project_id,
            name="Test",
            admin_id=uuid4(),
            scale_min=0,
            scale_max=100,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [*_lock_rows(project), None]
        service = ProjectService(mock_session)
        data = ProjectUpdate(scale_min=10)  # Valid: 10 < 100

        # WHEN
        result = service.update_project(project_id, data, admin_id=project.admin_id)

        # THEN
        assert result.scale_min == 10
        assert result.scale_max == 100  # Unchanged

    def test_updates_scale_max_only(self):
        """Only scale_max is updated when provided."""
        # GIVEN
        project_id = uuid4()
        project = Project(
            id=project_id,
            name="Test",
            admin_id=uuid4(),
            scale_min=0,
            scale_max=100,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [*_lock_rows(project), None]
        service = ProjectService(mock_session)
        data = ProjectUpdate(scale_max=200)  # Valid: 0 < 200

        # WHEN
        result = service.update_project(project_id, data, admin_id=project.admin_id)

        # THEN
        assert result.scale_min == 0  # Unchanged
        assert result.scale_max == 200

    def test_refuses_scale_that_excludes_opinions_and_applies_nothing(self):
        """ScaleExcludesOpinionsError is raised before any field of the request is applied."""
        # GIVEN a project with one opinion outside the requested scale
        project_id = uuid4()
        project = Project(
            id=project_id,
            name="Original",
            admin_id=uuid4(),
            scale_min=0,
            scale_max=100,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [*_lock_rows(project), uuid4()]
        service = ProjectService(mock_session)
        data = ProjectUpdate(name="Renamed", scale_max=50)

        # WHEN/THEN
        with pytest.raises(ScaleExcludesOpinionsError, match=r"outside the scale 0\.\.50\.0"):
            service.update_project(project_id, data, admin_id=project.admin_id)
        assert project.name == "Original"
        assert project.scale_max == 100
        mock_session.commit.assert_not_called()

    def test_does_not_count_opinions_when_the_scale_is_untouched(self):
        """A request without scale fields never queries the opinions."""
        # GIVEN
        project_id = uuid4()
        project = Project(id=project_id, name="Test", admin_id=uuid4(), scale_min=0, scale_max=100)
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = _lock_rows(project)
        service = ProjectService(mock_session)

        # WHEN
        service.update_project(project_id, ProjectUpdate(name="Renamed"), admin_id=project.admin_id)

        # THEN
        assert mock_session.exec.call_count == 2, "only the lock reads the database"

    def test_updates_scale_unit_only(self):
        """Only scale_unit is updated when provided."""
        # GIVEN
        project_id = uuid4()
        project = Project(
            id=project_id,
            name="Test",
            admin_id=uuid4(),
            scale_min=0,
            scale_max=100,
            scale_unit="",
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = _lock_rows(project)
        service = ProjectService(mock_session)
        data = ProjectUpdate(scale_unit="points")

        # WHEN
        result = service.update_project(project_id, data, admin_id=project.admin_id)

        # THEN
        assert result.scale_unit == "points"


class TestProjectServiceDeleteProject:
    """Tests for ProjectService.delete_project method."""

    def test_deletes_project(self):
        """Project is deleted."""
        # GIVEN
        project_id = uuid4()
        project = Project(
            id=project_id,
            name="To Delete",
            admin_id=uuid4(),
            scale_min=0,
            scale_max=100,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = _lock_rows(project)
        service = ProjectService(mock_session)

        # WHEN
        service.delete_project(project_id, admin_id=project.admin_id)

        # THEN
        mock_session.delete.assert_called_once_with(project)
        mock_session.commit.assert_called_once()

    def test_locks_the_project_row_before_deleting(self):
        """The project row is locked with FOR UPDATE before the delete is issued."""
        # GIVEN
        project_id = uuid4()
        project = Project(id=project_id, name="To Delete", admin_id=uuid4())
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = _lock_rows(project)
        calls = MagicMock()
        calls.attach_mock(mock_session.exec, "exec")
        calls.attach_mock(mock_session.delete, "delete")
        service = ProjectService(mock_session)

        # WHEN
        service.delete_project(project_id, admin_id=project.admin_id)

        # THEN the lock statement comes before the delete
        names = [c[0] for c in calls.mock_calls if c[0] in ("exec", "delete")]
        assert names == ["exec", "exec", "delete"]
        lock_sql = str(calls.mock_calls[0].args[0].compile(dialect=postgresql.dialect()))
        assert "FROM projects" in lock_sql
        assert lock_sql.endswith("FOR UPDATE")

    def test_raises_error_when_not_found(self):
        """ProjectNotFoundError is raised when project doesn't exist."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        service = ProjectService(mock_session)

        # WHEN/THEN
        with pytest.raises(ProjectNotFoundError, match="not found"):
            service.delete_project(uuid4(), admin_id=uuid4())


class TestProjectServiceGetMemberCount:
    """Tests for ProjectService.get_member_count method."""

    def test_returns_count(self):
        """Returns number of members."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.one.return_value = 7
        service = ProjectService(mock_session)

        # WHEN
        result = service.get_member_count(uuid4())

        # THEN
        assert result == 7

    def test_returns_zero_for_empty_project(self):
        """Returns zero when project has no members."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.one.return_value = 0
        service = ProjectService(mock_session)

        # WHEN
        result = service.get_member_count(uuid4())

        # THEN
        assert result == 0


class TestProjectServiceGetOwnedProjects:
    """Tests for ProjectService.get_owned_projects method."""

    def test_returns_projects_where_user_is_admin(self):
        """Returns projects the user owns (is admin of)."""
        # GIVEN
        user_id = uuid4()
        owned = [
            Project(id=uuid4(), name="A", admin_id=user_id, scale_min=0, scale_max=100),
            Project(id=uuid4(), name="B", admin_id=user_id, scale_min=0, scale_max=100),
        ]
        mock_session = MagicMock()
        mock_session.exec.return_value.all.return_value = owned
        service = ProjectService(mock_session)

        # WHEN
        result = service.get_owned_projects(user_id)

        # THEN
        assert result == owned

    def test_returns_empty_list_when_no_owned_projects(self):
        """Returns empty list when the user owns no projects."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.all.return_value = []
        service = ProjectService(mock_session)

        # WHEN
        result = service.get_owned_projects(uuid4())

        # THEN
        assert result == []


class TestProjectServiceTransferOwnership:
    """Tests for ProjectService.transfer_ownership method."""

    def test_transfers_ownership_and_swaps_roles(self):
        """admin_id moves to the new owner and the two roles are swapped."""
        # GIVEN
        admin_id = uuid4()
        new_admin_id = uuid4()
        project_id = uuid4()
        project = Project(id=project_id, name="P", admin_id=admin_id, scale_min=0, scale_max=100)
        new_membership = ProjectMember(
            project_id=project_id, user_id=new_admin_id, role=MemberRole.EXPERT
        )
        old_membership = ProjectMember(
            project_id=project_id, user_id=admin_id, role=MemberRole.ADMIN
        )
        mock_session = MagicMock()
        # the lock reads the project and the caller's membership, then the two memberships
        mock_session.exec.return_value.first.side_effect = [
            project,
            old_membership,
            new_membership,
            old_membership,
        ]
        mock_session.get.return_value = User(
            id=new_admin_id,
            email="new-admin@example.com",
            hashed_password="x",
            first_name="New",
            last_name="Admin",
            is_demo=False,
        )
        service = ProjectService(mock_session)

        # WHEN
        result = service.transfer_ownership(project_id, new_admin_id, admin_id=admin_id)

        # THEN
        assert result.admin_id == new_admin_id
        assert new_membership.role == MemberRole.ADMIN
        assert old_membership.role == MemberRole.EXPERT
        mock_session.commit.assert_called_once()

    def test_raises_when_project_was_deleted_before_the_lock(self):
        """A project that is gone when it is locked is reported as not found, with no write."""
        # GIVEN the lock finds no project row
        project = Project(id=uuid4(), name="P", admin_id=uuid4(), scale_min=0, scale_max=100)
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        service = ProjectService(mock_session)

        # WHEN/THEN
        with pytest.raises(ProjectNotFoundError, match="Project not found"):
            service.transfer_ownership(project.id, uuid4(), admin_id=project.admin_id)
        mock_session.commit.assert_not_called()
        mock_session.add.assert_not_called()

    def test_a_former_admin_who_left_gets_the_answer_of_a_missing_project(self):
        """The membership is judged before the role, so nothing tells a stranger of the project."""
        # GIVEN a project that has another owner, and no membership of the caller
        project = Project(id=uuid4(), name="P", admin_id=uuid4(), scale_min=0, scale_max=100)
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [project, None]
        service = ProjectService(mock_session)

        # WHEN/THEN
        with pytest.raises(ProjectNotFoundError):
            service.transfer_ownership(project.id, uuid4(), admin_id=uuid4())
        mock_session.add.assert_not_called()

    @pytest.mark.parametrize(
        ("still_owner", "role"),
        [(False, MemberRole.ADMIN), (True, MemberRole.EXPERT)],
        ids=["another-owner", "no-admin-role"],
    )
    def test_raises_when_admin_changed_under_the_lock(self, still_owner, role):
        """A transfer that lost the race to another one is refused before any write."""
        # GIVEN a caller who, under the lock, is no longer the project's admin
        admin_id = uuid4()
        owner_id = admin_id if still_owner else uuid4()
        project = Project(id=uuid4(), name="P", admin_id=owner_id, scale_min=0, scale_max=100)
        membership = ProjectMember(project_id=project.id, user_id=admin_id, role=role)
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [project, membership]
        service = ProjectService(mock_session)

        # WHEN/THEN
        with pytest.raises(ProjectOwnershipChangedError):
            service.transfer_ownership(project.id, uuid4(), admin_id=admin_id)
        # both rows are read past what the session already holds
        statements = [c.args[0] for c in mock_session.exec.call_args_list]
        assert [s.get_execution_options()["populate_existing"] for s in statements] == [True, True]
        mock_session.commit.assert_not_called()
        mock_session.add.assert_not_called()

    def test_raises_when_new_admin_not_member(self):
        """MemberNotFoundError is raised when the target user is not a member."""
        # GIVEN
        project = Project(id=uuid4(), name="P", admin_id=uuid4(), scale_min=0, scale_max=100)
        mock_session = MagicMock()
        # the lock passes, the new admin's membership lookup finds nothing
        mock_session.exec.return_value.first.side_effect = [*_lock_rows(project), None]
        service = ProjectService(mock_session)

        # WHEN/THEN
        with pytest.raises(MemberNotFoundError):
            service.transfer_ownership(project.id, uuid4(), admin_id=project.admin_id)

    def test_raises_when_new_admin_is_demo_account(self):
        """MemberNotFoundError is raised for a demo account, same as a non-member.

        A demo account seeded into an example project is an ordinary ProjectMember
        row, so the membership lookup alone would accept it. It must be refused
        even though it passes that check.
        """
        # GIVEN a demo account that is, in fact, a project member
        new_admin_id = uuid4()
        project = Project(id=uuid4(), name="P", admin_id=uuid4(), scale_min=0, scale_max=100)
        membership = ProjectMember(
            project_id=project.id, user_id=new_admin_id, role=MemberRole.EXPERT
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [*_lock_rows(project), membership]
        mock_session.get.return_value = User(
            id=new_admin_id,
            email="demo@example.invalid",
            hashed_password="x",
            first_name="Demo",
            last_name="Expert",
            is_demo=True,
        )
        service = ProjectService(mock_session)

        # WHEN/THEN
        with pytest.raises(MemberNotFoundError):
            service.transfer_ownership(project.id, new_admin_id, admin_id=project.admin_id)

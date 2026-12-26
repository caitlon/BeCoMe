"""Unit tests for ProjectMembershipService."""

from unittest.mock import MagicMock, call, patch
from uuid import uuid4

import pytest

from api.db.models import ExpertOpinion, MemberRole, Project, ProjectMember, User
from api.exceptions import (
    AdminCannotLeaveProjectError,
    MemberNotFoundError,
    ProjectNotFoundError,
)
from api.services.calculation_service import CalculationService
from api.services.project_membership_service import ProjectMembershipService


def _lock_rows(project_id, admin_id) -> list[object]:
    """What the lock reads for the admin: the project, then the admin's membership."""
    return [
        Project(id=project_id, name="Project", admin_id=admin_id),
        ProjectMember(project_id=project_id, user_id=admin_id, role=MemberRole.ADMIN),
    ]


class TestProjectMembershipServiceGetMembers:
    """Tests for ProjectMembershipService.get_members method."""

    def test_returns_members_with_user_details(self):
        """Returns list of MemberWithUser instances."""
        # GIVEN
        user = User(
            id=uuid4(),
            email="member@example.com",
            first_name="Test",
            hashed_password="hash",
        )
        membership = ProjectMember(
            project_id=uuid4(),
            user_id=user.id,
            role=MemberRole.EXPERT,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.all.return_value = [(membership, user)]
        service = ProjectMembershipService(mock_session)

        # WHEN
        result = service.get_members(uuid4())

        # THEN
        assert len(result) == 1
        assert result[0].membership == membership
        assert result[0].user == user

    def test_returns_empty_list_when_no_members(self):
        """Returns empty list when project has no members."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.all.return_value = []
        service = ProjectMembershipService(mock_session)

        # WHEN
        result = service.get_members(uuid4())

        # THEN
        assert result == []


class TestProjectMembershipServiceRemoveMember:
    """Tests for ProjectMembershipService.remove_member method."""

    def test_removes_member(self):
        """Member is removed from project."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        admin_id = uuid4()
        membership = ProjectMember(
            project_id=project_id,
            user_id=user_id,
            role=MemberRole.EXPERT,
        )
        mock_session = MagicMock()
        # Second lookup is the member's opinion; this member submitted none.
        mock_session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, admin_id),
            membership,
            None,
        ]
        service = ProjectMembershipService(mock_session)

        # WHEN
        discarded = service.remove_member(project_id, user_id, admin_id=admin_id)

        # THEN
        mock_session.delete.assert_called_once_with(membership)
        mock_session.commit.assert_called_once()
        assert discarded is False

    def test_discards_opinion_with_the_membership(self):
        """The removed member's opinion is deleted in the same transaction."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        admin_id = uuid4()
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=MemberRole.EXPERT)
        opinion = ExpertOpinion(
            project_id=project_id,
            user_id=user_id,
            lower_bound=1.0,
            peak=2.0,
            upper_bound=3.0,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, admin_id),
            membership,
            opinion,
        ]
        service = ProjectMembershipService(mock_session)

        # WHEN
        discarded = service.remove_member(project_id, user_id, admin_id=admin_id)

        # THEN
        assert mock_session.delete.call_args_list == [call(membership), call(opinion)]
        mock_session.commit.assert_called_once()
        assert discarded is True

    def test_stages_recalculation_when_an_opinion_is_discarded(self):
        """The result is staged after the deletes are flushed, in the one commit."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        admin_id = uuid4()
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=MemberRole.EXPERT)
        opinion = ExpertOpinion(
            project_id=project_id,
            user_id=user_id,
            lower_bound=1.0,
            peak=2.0,
            upper_bound=3.0,
        )
        calls = MagicMock()
        calls.session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, admin_id),
            membership,
            opinion,
        ]
        service = ProjectMembershipService(calls.session)

        # WHEN
        discarded = service.remove_member(
            project_id, user_id, calls.calculation_service, admin_id=admin_id
        )

        # THEN
        expected = [
            "session.delete",
            "session.delete",
            "session.flush",
            "calculation_service.stage_recalculation",
            "session.commit",
        ]
        assert [c[0] for c in calls.mock_calls if c[0] in set(expected)] == expected
        calls.calculation_service.stage_recalculation.assert_called_once_with(project_id)
        calls.session.commit.assert_called_once()
        assert discarded is True

    def test_stages_no_recalculation_when_no_opinion_was_discarded(self):
        """A member without an opinion changes no result, so nothing is recalculated."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        admin_id = uuid4()
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=MemberRole.EXPERT)
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, admin_id),
            membership,
            None,
        ]
        calculation_service = MagicMock(spec=CalculationService)
        service = ProjectMembershipService(mock_session)

        # WHEN
        discarded = service.remove_member(
            project_id, user_id, calculation_service, admin_id=admin_id
        )

        # THEN
        calculation_service.stage_recalculation.assert_not_called()
        mock_session.commit.assert_called_once()
        assert discarded is False

    def test_failed_recalculation_commits_nothing(self):
        """An error while staging the result propagates before the commit."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        admin_id = uuid4()
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=MemberRole.EXPERT)
        opinion = ExpertOpinion(
            project_id=project_id,
            user_id=user_id,
            lower_bound=1.0,
            peak=2.0,
            upper_bound=3.0,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, admin_id),
            membership,
            opinion,
        ]
        calculation_service = MagicMock(spec=CalculationService)
        calculation_service.stage_recalculation.side_effect = RuntimeError("boom")
        service = ProjectMembershipService(mock_session)

        # WHEN / THEN
        with pytest.raises(RuntimeError, match="boom"):
            service.remove_member(project_id, user_id, calculation_service, admin_id=admin_id)
        mock_session.commit.assert_not_called()

    def test_raises_when_the_project_is_gone_at_lock_time(self):
        """A project deleted before the lock is refused, and nothing is removed."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        calculation_service = MagicMock(spec=CalculationService)
        service = ProjectMembershipService(mock_session)

        # WHEN / THEN
        with pytest.raises(ProjectNotFoundError):
            service.remove_member(uuid4(), uuid4(), calculation_service, admin_id=uuid4())
        mock_session.delete.assert_not_called()
        mock_session.commit.assert_not_called()
        calculation_service.stage_recalculation.assert_not_called()

    def test_without_a_calculation_service_commits_once_and_stages_nothing(self):
        """Without a calculation service the removal is one commit, nothing recalculated."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        admin_id = uuid4()
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=MemberRole.EXPERT)
        opinion = ExpertOpinion(
            project_id=project_id,
            user_id=user_id,
            lower_bound=1.0,
            peak=2.0,
            upper_bound=3.0,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, admin_id),
            membership,
            opinion,
        ]
        service = ProjectMembershipService(mock_session)

        # WHEN
        discarded = service.remove_member(project_id, user_id, admin_id=admin_id)

        # THEN
        mock_session.commit.assert_called_once()
        assert discarded is True

    def test_raises_error_when_not_member(self):
        """MemberNotFoundError is raised when user is not a member."""
        # GIVEN
        project_id = uuid4()
        admin_id = uuid4()
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, admin_id),
            None,
        ]
        service = ProjectMembershipService(mock_session)

        # WHEN/THEN
        with pytest.raises(MemberNotFoundError, match="not a member"):
            service.remove_member(project_id, uuid4(), admin_id=admin_id)

    def test_logs_member_removed_event(self):
        """A successful removal logs a member_removed event with both IDs."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        admin_id = uuid4()
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=MemberRole.EXPERT)
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, admin_id),
            membership,
            None,
        ]
        service = ProjectMembershipService(mock_session)

        # WHEN
        with patch("api.services.project_membership_service.logger") as mock_logger:
            service.remove_member(project_id, user_id, admin_id=admin_id)

        # THEN
        extra = mock_logger.info.call_args[1]["extra"]
        assert extra["event"] == "member_removed"
        assert extra["project_id"] == str(project_id)
        assert extra["user_id"] == str(user_id)
        assert extra["opinion_discarded"] is False


class TestProjectMembershipServiceLeaveProject:
    """Tests for ProjectMembershipService.leave_project method."""

    @staticmethod
    def _opinion(project_id, user_id) -> ExpertOpinion:
        return ExpertOpinion(
            project_id=project_id,
            user_id=user_id,
            lower_bound=1.0,
            peak=2.0,
            upper_bound=3.0,
        )

    @staticmethod
    def _project(project_id) -> Project:
        return Project(id=project_id, name="Project", admin_id=uuid4())

    def test_expert_leaves_and_the_opinion_goes_with_the_membership(self):
        """The expert's membership and opinion are deleted and the result is recalculated."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=MemberRole.EXPERT)
        opinion = self._opinion(project_id, user_id)
        calls = MagicMock()
        calls.calculation_service.lock_project.return_value = True
        calls.session.get.return_value = self._project(project_id)
        calls.session.exec.return_value.first.side_effect = [membership, opinion]
        service = ProjectMembershipService(calls.session)

        # WHEN
        discarded = service.leave_project(project_id, user_id, calls.calculation_service)

        # THEN
        assert calls.session.delete.call_args_list == [call(membership), call(opinion)]
        calls.calculation_service.stage_recalculation.assert_called_once_with(project_id)
        calls.session.commit.assert_called_once()
        assert discarded is True

    def test_locks_the_project_before_reading_it_again(self):
        """The project is locked first, then reloaded from the database, not the identity map."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=MemberRole.EXPERT)
        calls = MagicMock()
        calls.calculation_service.lock_project.return_value = True
        calls.session.get.return_value = self._project(project_id)
        calls.session.exec.return_value.first.side_effect = [membership, None]
        service = ProjectMembershipService(calls.session)

        # WHEN
        service.leave_project(project_id, user_id, calls.calculation_service)

        # THEN
        names = [
            c[0]
            for c in calls.mock_calls
            if c[0] in {"calculation_service.lock_project", "session.get"}
        ]
        assert names == ["calculation_service.lock_project", "session.get"]
        assert calls.session.get.call_args == call(Project, project_id, populate_existing=True)

    def test_expert_without_an_opinion_stages_no_recalculation(self):
        """A member without an opinion changes no result, so nothing is recalculated."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=MemberRole.EXPERT)
        mock_session = MagicMock()
        mock_session.get.return_value = self._project(project_id)
        mock_session.exec.return_value.first.side_effect = [membership, None]
        calculation_service = MagicMock(spec=CalculationService)
        service = ProjectMembershipService(mock_session)

        # WHEN
        discarded = service.leave_project(project_id, user_id, calculation_service)

        # THEN
        mock_session.delete.assert_called_once_with(membership)
        calculation_service.stage_recalculation.assert_not_called()
        mock_session.commit.assert_called_once()
        assert discarded is False

    def test_admin_cannot_leave(self):
        """The project admin is refused, and nothing is deleted or committed."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        project = Project(id=project_id, name="Project", admin_id=user_id)
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=MemberRole.ADMIN)
        mock_session = MagicMock()
        mock_session.get.return_value = project
        mock_session.exec.return_value.first.return_value = membership
        calculation_service = MagicMock(spec=CalculationService)
        service = ProjectMembershipService(mock_session)

        # WHEN / THEN
        with pytest.raises(AdminCannotLeaveProjectError):
            service.leave_project(project_id, user_id, calculation_service)
        mock_session.delete.assert_not_called()
        mock_session.commit.assert_not_called()
        calculation_service.stage_recalculation.assert_not_called()

    def test_an_admin_role_row_is_refused_even_when_the_project_names_another_owner(self):
        """The refreshed membership role alone is enough to refuse the leave."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=MemberRole.ADMIN)
        mock_session = MagicMock()
        mock_session.get.return_value = self._project(project_id)
        mock_session.exec.return_value.first.return_value = membership
        service = ProjectMembershipService(mock_session)

        # WHEN / THEN
        with pytest.raises(AdminCannotLeaveProjectError):
            service.leave_project(project_id, user_id, MagicMock(spec=CalculationService))
        mock_session.delete.assert_not_called()

    def test_raises_when_the_project_is_gone_at_lock_time(self):
        """A project deleted before the lock is refused, and nothing is removed."""
        # GIVEN
        mock_session = MagicMock()
        calculation_service = MagicMock(spec=CalculationService)
        calculation_service.lock_project.return_value = False
        service = ProjectMembershipService(mock_session)

        # WHEN / THEN
        with pytest.raises(ProjectNotFoundError):
            service.leave_project(uuid4(), uuid4(), calculation_service)
        mock_session.delete.assert_not_called()
        mock_session.commit.assert_not_called()

    def test_raises_when_the_user_is_not_a_member(self):
        """MemberNotFoundError is raised and nothing is committed."""
        # GIVEN
        project_id = uuid4()
        mock_session = MagicMock()
        mock_session.get.return_value = self._project(project_id)
        mock_session.exec.return_value.first.return_value = None
        service = ProjectMembershipService(mock_session)

        # WHEN / THEN
        with pytest.raises(MemberNotFoundError, match="not a member"):
            service.leave_project(project_id, uuid4(), MagicMock(spec=CalculationService))
        mock_session.delete.assert_not_called()
        mock_session.commit.assert_not_called()

    def test_failed_recalculation_commits_nothing(self):
        """An error while staging the result propagates before the commit."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=MemberRole.EXPERT)
        mock_session = MagicMock()
        mock_session.get.return_value = self._project(project_id)
        mock_session.exec.return_value.first.side_effect = [
            membership,
            self._opinion(project_id, user_id),
        ]
        calculation_service = MagicMock(spec=CalculationService)
        calculation_service.stage_recalculation.side_effect = RuntimeError("boom")
        service = ProjectMembershipService(mock_session)

        # WHEN / THEN
        with pytest.raises(RuntimeError, match="boom"):
            service.leave_project(project_id, user_id, calculation_service)
        mock_session.commit.assert_not_called()

    def test_logs_member_left_event(self):
        """A successful leave logs a member_left event with ids and the discard flag only."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=MemberRole.EXPERT)
        mock_session = MagicMock()
        mock_session.get.return_value = self._project(project_id)
        mock_session.exec.return_value.first.side_effect = [membership, None]
        service = ProjectMembershipService(mock_session)

        # WHEN
        with patch("api.services.project_membership_service.logger") as mock_logger:
            service.leave_project(project_id, user_id, MagicMock(spec=CalculationService))

        # THEN
        extra = mock_logger.info.call_args[1]["extra"]
        assert mock_logger.info.call_args[0][0] == "Member left"
        assert extra == {
            "event": "member_left",
            "project_id": str(project_id),
            "user_id": str(user_id),
            "opinion_discarded": False,
        }


class TestProjectMembershipServiceIsMember:
    """Tests for ProjectMembershipService.is_member method."""

    def test_returns_true_when_member(self):
        """Returns True when user is a member."""
        # GIVEN
        membership = ProjectMember(
            project_id=uuid4(),
            user_id=uuid4(),
            role=MemberRole.EXPERT,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = membership
        service = ProjectMembershipService(mock_session)

        # WHEN
        result = service.is_member(uuid4(), uuid4())

        # THEN
        assert result is True

    def test_returns_false_when_not_member(self):
        """Returns False when user is not a member."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        service = ProjectMembershipService(mock_session)

        # WHEN
        result = service.is_member(uuid4(), uuid4())

        # THEN
        assert result is False


class TestProjectMembershipServiceIsDemoAccount:
    """Tests for ProjectMembershipService.is_demo_account method."""

    def test_returns_true_for_demo_account(self):
        """Returns True when the account is flagged is_demo."""
        # GIVEN
        user_id = uuid4()
        mock_session = MagicMock()
        mock_session.get.return_value = User(
            id=user_id,
            email="demo@example.invalid",
            hashed_password="x",
            first_name="Demo",
            last_name="Expert",
            is_demo=True,
        )
        service = ProjectMembershipService(mock_session)

        # WHEN
        result = service.is_demo_account(user_id)

        # THEN
        assert result is True

    def test_returns_false_for_a_real_account(self):
        """Returns False for an ordinary, non-demo account."""
        # GIVEN
        user_id = uuid4()
        mock_session = MagicMock()
        mock_session.get.return_value = User(
            id=user_id,
            email="real@example.com",
            hashed_password="x",
            first_name="Real",
            last_name="User",
            is_demo=False,
        )
        service = ProjectMembershipService(mock_session)

        # WHEN
        result = service.is_demo_account(user_id)

        # THEN
        assert result is False

    def test_returns_false_when_user_does_not_exist(self):
        """Returns False rather than raising when the id matches no account."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.get.return_value = None
        service = ProjectMembershipService(mock_session)

        # WHEN
        result = service.is_demo_account(uuid4())

        # THEN
        assert result is False


class TestProjectMembershipServiceIsAdmin:
    """Tests for ProjectMembershipService.is_admin method."""

    def test_returns_true_when_admin(self):
        """Returns True when user is an admin."""
        # GIVEN
        membership = ProjectMember(
            project_id=uuid4(),
            user_id=uuid4(),
            role=MemberRole.ADMIN,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = membership
        service = ProjectMembershipService(mock_session)

        # WHEN
        result = service.is_admin(uuid4(), uuid4())

        # THEN
        assert result is True

    def test_returns_false_when_not_admin(self):
        """Returns False when user is not an admin."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        service = ProjectMembershipService(mock_session)

        # WHEN
        result = service.is_admin(uuid4(), uuid4())

        # THEN
        assert result is False

    def test_returns_false_when_expert(self):
        """Returns False when user is expert (not admin)."""
        # GIVEN: is_admin query filters by role=ADMIN, so expert won't match
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        service = ProjectMembershipService(mock_session)

        # WHEN
        result = service.is_admin(uuid4(), uuid4())

        # THEN
        assert result is False


class TestProjectMembershipServiceGetUserRoleInProject:
    """Tests for ProjectMembershipService.get_user_role_in_project method."""

    def test_returns_role_when_member(self):
        """Returns member's role when user is a member."""
        # GIVEN
        membership = ProjectMember(
            project_id=uuid4(),
            user_id=uuid4(),
            role=MemberRole.EXPERT,
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = membership
        service = ProjectMembershipService(mock_session)

        # WHEN
        result = service.get_user_role_in_project(uuid4(), uuid4())

        # THEN
        assert result == MemberRole.EXPERT

    def test_returns_none_when_not_member(self):
        """Returns None when user is not a member."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.first.return_value = None
        service = ProjectMembershipService(mock_session)

        # WHEN
        result = service.get_user_role_in_project(uuid4(), uuid4())

        # THEN
        assert result is None

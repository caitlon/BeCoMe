"""Tests that service-layer business operations emit logs."""

from unittest.mock import MagicMock, patch
from uuid import uuid4

from api.db.models import MemberRole, Project, ProjectMember, User
from api.schemas.project import ProjectCreate, ProjectUpdate
from api.services.calculation_service import CalculationService
from api.services.invitation_service import InvitationService
from api.services.opinion_service import OpinionService
from api.services.project_service import ProjectService
from api.services.user_service import UserService


def _lock_rows(project_id, admin_id) -> list[object]:
    """What the lock reads for the admin: the project, then the admin's membership."""
    return [
        Project(id=project_id, name="P", admin_id=admin_id, scale_min=0, scale_max=10),
        ProjectMember(project_id=project_id, user_id=admin_id, role=MemberRole.ADMIN),
    ]


class TestProjectServiceLogging:
    """Project mutations are logged at INFO."""

    def test_create_project_logs_event(self):
        """create_project logs a project_created event."""
        # GIVEN
        service = ProjectService(MagicMock())

        # WHEN
        with patch("api.services.project_service.logger") as mock_logger:
            service.create_project(uuid4(), ProjectCreate(name="P", scale_min=0, scale_max=10))

        # THEN
        assert mock_logger.info.call_args[1]["extra"]["event"] == "project_created"

    def test_update_project_logs_event(self):
        """update_project logs a project_updated event."""
        # GIVEN
        project_id, admin_id = uuid4(), uuid4()
        session = MagicMock()
        session.exec.return_value.first.side_effect = _lock_rows(project_id, admin_id)
        service = ProjectService(session)

        # WHEN
        with patch("api.services.project_service.logger") as mock_logger:
            service.update_project(project_id, ProjectUpdate(name="New"), admin_id=admin_id)

        # THEN
        assert mock_logger.info.call_args[1]["extra"]["event"] == "project_updated"

    def test_delete_project_logs_event(self):
        """delete_project logs a project_deleted event."""
        # GIVEN
        project_id, admin_id = uuid4(), uuid4()
        session = MagicMock()
        session.exec.return_value.first.side_effect = _lock_rows(project_id, admin_id)
        service = ProjectService(session)

        # WHEN
        with patch("api.services.project_service.logger") as mock_logger:
            service.delete_project(project_id, admin_id=admin_id)

        # THEN
        assert mock_logger.info.call_args[1]["extra"]["event"] == "project_deleted"

    def test_transfer_ownership_logs_event(self):
        """transfer_ownership logs the event with both the old and new admin IDs."""
        # GIVEN
        old_admin_id = uuid4()
        new_admin_id = uuid4()
        project = Project(id=uuid4(), name="P", admin_id=old_admin_id, scale_min=0, scale_max=10)
        mock_session = MagicMock()
        old_membership = ProjectMember(
            project_id=project.id, user_id=old_admin_id, role=MemberRole.ADMIN
        )
        mock_session.exec.return_value.first.side_effect = [
            project,
            old_membership,
            ProjectMember(project_id=project.id, user_id=new_admin_id, role=MemberRole.EXPERT),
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
        with patch("api.services.project_service.logger") as mock_logger:
            service.transfer_ownership(project.id, new_admin_id, admin_id=old_admin_id)

        # THEN
        extra = mock_logger.info.call_args[1]["extra"]
        assert extra["event"] == "ownership_transferred"
        assert extra["old_admin_id"] == str(old_admin_id)
        assert extra["new_admin_id"] == str(new_admin_id)


class TestUserServiceLogging:
    """User mutations are logged at INFO without secrets."""

    def test_create_user_logs_event_without_pii(self):
        """create_user logs a user_created event without the password or email."""
        # GIVEN
        session = MagicMock()
        session.exec.return_value.first.return_value = None
        service = UserService(session)

        # WHEN
        with patch("api.services.user_service.logger") as mock_logger:
            service.create_user("user@example.com", "super-secret-pw", "First", "Last")

        # THEN
        extra = mock_logger.info.call_args[1]["extra"]
        assert extra["event"] == "user_created"
        assert "email" not in extra
        logged = str(mock_logger.info.call_args)
        assert "super-secret-pw" not in logged
        assert "user@example.com" not in logged

    def test_delete_user_logs_event(self):
        """delete_user logs a user_deleted event."""
        # GIVEN
        service = UserService(MagicMock())

        # WHEN
        with patch("api.services.user_service.logger") as mock_logger:
            service.delete_user(MagicMock())

        # THEN
        assert mock_logger.info.call_args[1]["extra"]["event"] == "user_deleted"


class TestOpinionServiceLogging:
    """Opinion mutations are logged at INFO."""

    def test_upsert_new_opinion_logs_event(self):
        """upsert_opinion logs an opinion_upserted event for a new opinion."""
        # GIVEN
        project_id = uuid4()
        user_id = uuid4()
        session = MagicMock()
        session.exec.return_value.first.side_effect = [*_lock_rows(project_id, user_id), None]
        service = OpinionService(session)

        # WHEN
        with patch("api.services.opinion_service.logger") as mock_logger:
            service.upsert_opinion(project_id, user_id, "role", 1.0, 2.0, 3.0)

        # THEN
        assert mock_logger.info.call_args[1]["extra"]["event"] == "opinion_upserted"

    def test_delete_opinion_logs_event(self):
        """delete_opinion logs an opinion_deleted event."""
        # GIVEN
        session = MagicMock()
        session.exec.return_value.first.return_value = MagicMock()
        service = OpinionService(session)

        # WHEN
        with patch("api.services.opinion_service.logger") as mock_logger:
            service.delete_opinion(uuid4(), uuid4())

        # THEN
        assert mock_logger.info.call_args[1]["extra"]["event"] == "opinion_deleted"


class TestInvitationServiceLogging:
    """Invitation lifecycle events are logged at INFO with actor context."""

    def test_invite_logs_event_with_actor_context(self):
        """invite_by_email logs invitation_created with inviter, invitee, and project."""
        # GIVEN
        project_id, inviter_id, invitee_id = uuid4(), uuid4(), uuid4()
        invitee = MagicMock()
        invitee.id = invitee_id
        session = MagicMock()
        session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, inviter_id),
            invitee,
            None,
            None,
        ]
        service = InvitationService(session)

        # WHEN
        with patch("api.services.invitation_service.logger") as mock_logger:
            service.invite_by_email(project_id, inviter_id, "user@example.com")

        # THEN
        extra = mock_logger.info.call_args[1]["extra"]
        assert extra["event"] == "invitation_created"
        assert extra["inviter_id"] == str(inviter_id)
        assert extra["invitee_id"] == str(invitee_id)
        assert extra["project_id"] == str(project_id)

    def test_accept_logs_event_with_actor_context(self):
        """accept_invitation logs invitation_accepted with the acceptor and inviter."""
        # GIVEN
        invitation_id, user_id, inviter_id, project_id = uuid4(), uuid4(), uuid4(), uuid4()
        invitation = MagicMock()
        invitation.invitee_id = user_id
        invitation.inviter_id = inviter_id
        invitation.project_id = project_id
        session = MagicMock()
        # The project comes back from the second get, and must be a real one: a MagicMock
        # reads as an example project and the acceptance is refused before it logs.
        session.get.side_effect = [
            invitation,
            Project(id=project_id, name="Project", admin_id=inviter_id),
        ]
        # The project lock finds the project, the DELETE removes one row, no membership yet.
        session.exec.return_value.first.side_effect = [MagicMock(), None]
        session.exec.return_value.rowcount = 1
        service = InvitationService(session)

        # WHEN
        with patch("api.services.invitation_service.logger") as mock_logger:
            service.accept_invitation(invitation_id, user_id)

        # THEN
        extra = mock_logger.info.call_args[1]["extra"]
        assert extra["event"] == "invitation_accepted"
        assert extra["user_id"] == str(user_id)
        assert extra["inviter_id"] == str(inviter_id)
        assert extra["project_id"] == str(project_id)

    def test_decline_logs_event_with_actor_context(self):
        """decline_invitation logs invitation_declined with the decliner and inviter."""
        # GIVEN
        invitation_id, user_id, inviter_id, project_id = uuid4(), uuid4(), uuid4(), uuid4()
        invitation = MagicMock()
        invitation.invitee_id = user_id
        invitation.inviter_id = inviter_id
        invitation.project_id = project_id
        session = MagicMock()
        session.get.return_value = invitation
        session.exec.return_value.rowcount = 1
        service = InvitationService(session)

        # WHEN
        with patch("api.services.invitation_service.logger") as mock_logger:
            service.decline_invitation(invitation_id, user_id)

        # THEN
        extra = mock_logger.info.call_args[1]["extra"]
        assert extra["event"] == "invitation_declined"
        assert extra["user_id"] == str(user_id)
        assert extra["inviter_id"] == str(inviter_id)
        assert extra["project_id"] == str(project_id)

    def test_revoke_logs_event_with_actor_context(self):
        """revoke_invitation logs invitation_revoked with the admin, invitee and project."""
        # GIVEN
        invitation_id, admin_id, invitee_id, project_id = uuid4(), uuid4(), uuid4(), uuid4()
        invitation = MagicMock()
        invitation.invitee_id = invitee_id
        invitation.project_id = project_id
        session = MagicMock()
        session.get.return_value = invitation
        session.exec.return_value.first.side_effect = _lock_rows(project_id, admin_id)
        session.exec.return_value.rowcount = 1
        service = InvitationService(session)

        # WHEN
        with patch("api.services.invitation_service.logger") as mock_logger:
            service.revoke_invitation(project_id, invitation_id, admin_id)

        # THEN
        extra = mock_logger.info.call_args[1]["extra"]
        assert extra["event"] == "invitation_revoked"
        assert extra["invitation_id"] == str(invitation_id)
        assert extra["admin_id"] == str(admin_id)
        assert extra["invitee_id"] == str(invitee_id)
        assert extra["project_id"] == str(project_id)


class TestCalculationServiceLogging:
    """Recalculation outcomes are logged at INFO."""

    def test_recalculate_cleared_logs_event(self):
        """recalculate logs a recalculation_cleared event when no opinions exist."""
        # GIVEN
        session = MagicMock()
        session.exec.return_value.all.return_value = []
        session.exec.return_value.first.return_value = None
        service = CalculationService(session)

        # WHEN
        with patch("api.services.calculation_service.logger") as mock_logger:
            service.recalculate(uuid4())

        # THEN
        assert mock_logger.info.call_args[1]["extra"]["event"] == "recalculation_cleared"

    def test_recalculate_completed_logs_event_with_expert_count(self):
        """recalculate logs a recalculation_completed event with the expert count."""
        # GIVEN
        session = MagicMock()
        opinion = MagicMock()
        opinion.user_id = uuid4()
        opinion.lower_bound = 1.0
        opinion.peak = 2.0
        opinion.upper_bound = 3.0
        session.exec.return_value.all.return_value = [opinion]
        session.exec.return_value.first.return_value = None
        project = MagicMock()
        project.scale_min = 1.0
        project.scale_max = 10.0
        session.get.return_value = project
        service = CalculationService(session)

        # WHEN
        with patch("api.services.calculation_service.logger") as mock_logger:
            service.recalculate(uuid4())

        # THEN
        extra = mock_logger.info.call_args[1]["extra"]
        assert extra["event"] == "recalculation_completed"
        assert extra["num_experts"] == 1
        assert isinstance(extra["duration_ms"], float)
        assert extra["duration_ms"] >= 0

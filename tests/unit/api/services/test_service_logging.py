"""Tests that service-layer business operations emit logs."""

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from api.db.models import MemberRole, Project, ProjectMember, User
from api.schemas.auth import ProjectDisposition
from api.schemas.project import ProjectCreate, ProjectUpdate
from api.services.account_deletion_service import AccountDeletionService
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


def _deletion_session(*, commit_error: Exception | None = None) -> MagicMock:
    """A session for the deletion of an account that hands over one project, removes another."""
    user_id, heir_id = uuid4(), uuid4()
    handed, removed = sorted([uuid4(), uuid4()])
    session = MagicMock()
    session.scalars.return_value.all.side_effect = [{handed, removed}, {handed, removed}, []]
    session.exec.return_value.first.side_effect = [
        Project(id=handed, name="P", admin_id=user_id, scale_min=0, scale_max=10),
        Project(id=removed, name="Q", admin_id=user_id, scale_min=0, scale_max=10),
        User(id=user_id, email="u@x.io", hashed_password="x", first_name="U"),
        ProjectMember(project_id=handed, user_id=heir_id, role=MemberRole.EXPERT),
        ProjectMember(project_id=handed, user_id=user_id, role=MemberRole.ADMIN),
    ]
    session.get.return_value = User(
        id=heir_id, email="h@x.io", hashed_password="x", first_name="H", is_demo=False
    )
    session.commit.side_effect = commit_error
    session.user_id, session.heir_id = user_id, heir_id
    session.handed, session.removed = handed, removed
    return session


def _delete_account(session: MagicMock, cache: MagicMock | None = None) -> None:
    AccountDeletionService(session, cache).delete(
        session.user_id,
        [
            ProjectDisposition(
                project_id=session.handed, action="transfer", new_admin_id=session.heir_id
            ),
            ProjectDisposition(project_id=session.removed, action="delete"),
        ],
    )


class TestAccountDeletionLogging:
    """A deletion logs what it did, and only once that is committed."""

    def test_logs_the_transfer_the_removal_and_the_account_after_the_commit(self):
        """The events and their fields are those of the single actions."""
        # GIVEN
        session = _deletion_session()
        calls = MagicMock()
        calls.attach_mock(session, "session")

        # WHEN
        with (
            patch("api.services.project_service.logger", calls.projects),
            patch("api.services.account_deletion_service.logger", calls.accounts),
        ):
            _delete_account(session)

        # THEN
        order = ["session.commit", "projects.info", "accounts.info"]
        assert [c[0] for c in calls.mock_calls if c[0] in order] == [
            "session.commit",
            "projects.info",
            "projects.info",
            "accounts.info",
        ]
        records = [
            c[2]["extra"] for c in calls.mock_calls if c[0] in ("projects.info", "accounts.info")
        ]
        assert records == [
            {
                "event": "ownership_transferred",
                "project_id": str(session.handed),
                "old_admin_id": str(session.user_id),
                "new_admin_id": str(session.heir_id),
            },
            {"event": "project_deleted", "project_id": str(session.removed)},
            {"event": "user_deleted", "user_id": str(session.user_id)},
        ]

    def test_logs_nothing_and_drops_no_cache_when_the_commit_fails(self):
        """It rolls back, and neither the transfer, the removal nor the deletion is on record."""
        # GIVEN
        session = _deletion_session(commit_error=RuntimeError("lost"))
        cache = MagicMock()

        # WHEN
        with (
            patch("api.services.project_service.logger") as project_logger,
            patch("api.services.account_deletion_service.logger") as account_logger,
            pytest.raises(RuntimeError, match="lost"),
        ):
            _delete_account(session, cache)

        # THEN
        session.rollback.assert_called_once()
        project_logger.info.assert_not_called()
        account_logger.info.assert_not_called()
        cache.invalidate.assert_not_called()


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

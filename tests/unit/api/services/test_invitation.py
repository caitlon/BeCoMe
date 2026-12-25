"""Unit tests for InvitationService (email-based)."""

from datetime import UTC, datetime
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from api.db.models import Invitation, MemberRole, Project, ProjectMember, User
from api.exceptions import (
    AlreadyInvitedError,
    ExampleProjectInvitationError,
    InvitationNotFoundError,
    UserAlreadyMemberError,
    UserNotFoundForInvitationError,
)
from api.services.invitation_service import InvitationService


def _result(*, first=None, rowcount=1) -> MagicMock:
    """Build one ``session.exec`` result: a row for ``first()``, a count for a DELETE."""
    result = MagicMock()
    result.first.return_value = first
    result.rowcount = rowcount
    return result


def _lock_rows(project_id, admin_id) -> list[object]:
    """What the lock reads for the admin: the project, then the admin's membership."""
    return [
        Project(id=project_id, name="Project", admin_id=admin_id),
        ProjectMember(project_id=project_id, user_id=admin_id, role=MemberRole.ADMIN),
    ]


class TestInvitationServiceInviteByEmail:
    """Tests for InvitationService.invite_by_email method."""

    def test_creates_invitation_for_existing_user(self):
        """Invitation is created when user with email exists."""
        # GIVEN
        project_id = uuid4()
        inviter_id = uuid4()
        invitee = User(
            id=uuid4(),
            email="invitee@example.com",
            hashed_password="hash",
            first_name="Invitee",
        )
        mock_session = MagicMock()
        # After the two reads of the lock: find the user by email, then check the existing
        # membership and invitation
        mock_session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, inviter_id),
            invitee,
            None,
            None,
        ]
        service = InvitationService(mock_session)

        # WHEN
        invitation, returned_user = service.invite_by_email(
            project_id,
            inviter_id,
            "invitee@example.com",
        )

        # THEN
        assert invitation.project_id == project_id
        assert invitation.invitee_id == invitee.id
        assert invitation.inviter_id == inviter_id
        assert returned_user == invitee
        mock_session.add.assert_called_once()
        mock_session.commit.assert_called_once()

    def test_email_lookup_is_case_insensitive(self):
        """Invitation finds user when email has different case."""
        # GIVEN
        project_id = uuid4()
        inviter_id = uuid4()
        invitee = User(
            id=uuid4(),
            email="invitee@example.com",  # lowercase in DB
            hashed_password="hash",
            first_name="Invitee",
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, inviter_id),
            invitee,
            None,
            None,
        ]
        service = InvitationService(mock_session)

        # WHEN: invite with mixed case email
        invitation, returned_user = service.invite_by_email(
            project_id,
            inviter_id,
            "Invitee@Example.COM",
        )

        # THEN: user is found despite different case
        assert returned_user == invitee
        assert invitation.invitee_id == invitee.id
        mock_session.add.assert_called_once()

    def test_raises_error_when_user_not_found(self):
        """UserNotFoundForInvitationError is raised when email doesn't exist."""
        # GIVEN
        project_id = uuid4()
        admin_id = uuid4()
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, admin_id),
            None,
        ]
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(UserNotFoundForInvitationError, match="No user found"):
            service.invite_by_email(project_id, admin_id, "nonexistent@example.com")

    def test_raises_error_when_user_already_member(self):
        """UserAlreadyMemberError is raised when user is already a member."""
        # GIVEN
        invitee = User(
            id=uuid4(),
            email="invitee@example.com",
            hashed_password="hash",
            first_name="Invitee",
        )
        existing_membership = ProjectMember(
            id=uuid4(),
            project_id=uuid4(),
            user_id=invitee.id,
            role=MemberRole.EXPERT,
        )
        project_id = uuid4()
        admin_id = uuid4()
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, admin_id),
            invitee,
            existing_membership,
        ]
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(UserAlreadyMemberError, match="already a member"):
            service.invite_by_email(project_id, admin_id, "invitee@example.com")

    def test_raises_error_when_already_invited(self):
        """AlreadyInvitedError is raised when user has pending invitation."""
        # GIVEN
        invitee = User(
            id=uuid4(),
            email="invitee@example.com",
            hashed_password="hash",
            first_name="Invitee",
        )
        existing_invitation = Invitation(
            id=uuid4(),
            project_id=uuid4(),
            invitee_id=invitee.id,
            inviter_id=uuid4(),
        )
        project_id = uuid4()
        admin_id = uuid4()
        mock_session = MagicMock()
        # User found, no membership, but existing invitation
        mock_session.exec.return_value.first.side_effect = [
            *_lock_rows(project_id, admin_id),
            invitee,
            None,
            existing_invitation,
        ]
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(AlreadyInvitedError, match="pending invitation"):
            service.invite_by_email(project_id, admin_id, "invitee@example.com")


class TestInvitationServiceGetInvitationById:
    """Tests for InvitationService.get_invitation_by_id method."""

    def test_returns_invitation_when_found(self):
        """Returns invitation when ID exists."""
        # GIVEN
        invitation_id = uuid4()
        expected_invitation = Invitation(
            id=invitation_id,
            project_id=uuid4(),
            invitee_id=uuid4(),
            inviter_id=uuid4(),
        )
        mock_session = MagicMock()
        mock_session.get.return_value = expected_invitation
        service = InvitationService(mock_session)

        # WHEN
        result = service.get_invitation_by_id(invitation_id)

        # THEN
        assert result == expected_invitation
        mock_session.get.assert_called_once_with(Invitation, invitation_id)

    def test_returns_none_when_not_found(self):
        """Returns None when ID doesn't exist."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.get.return_value = None
        service = InvitationService(mock_session)

        # WHEN
        result = service.get_invitation_by_id(uuid4())

        # THEN
        assert result is None


class TestInvitationServiceAcceptInvitation:
    """Tests for InvitationService.accept_invitation method."""

    def test_accepts_invitation_and_adds_membership(self):
        """User is added to project when accepting invitation."""
        # GIVEN
        invitation_id = uuid4()
        user_id = uuid4()
        project_id = uuid4()
        invitation = Invitation(
            id=invitation_id,
            project_id=project_id,
            invitee_id=user_id,
            inviter_id=uuid4(),
        )
        project = Project(id=project_id, name="Project", admin_id=uuid4())
        mock_session = MagicMock()
        # Two gets: the invitation, then the project the example-project rule reads.
        mock_session.get.side_effect = [invitation, project]
        # Three statements: lock the project, delete the invitation, look for a membership.
        mock_session.exec.side_effect = [
            _result(first=project),
            _result(rowcount=1),
            _result(first=None),
        ]
        service = InvitationService(mock_session)

        # WHEN
        membership = service.accept_invitation(invitation_id, user_id)

        # THEN
        assert membership.project_id == project_id
        assert membership.user_id == user_id
        assert membership.role == MemberRole.EXPERT
        mock_session.add.assert_called_once_with(membership)
        mock_session.delete.assert_not_called()
        mock_session.commit.assert_called_once()
        mock_session.rollback.assert_not_called()

    def test_refuses_and_adds_no_member_when_the_invitation_was_removed_meanwhile(self):
        """A DELETE that matched no row means a revoke or a decline won; no member is added."""
        # GIVEN
        user_id = uuid4()
        project_id = uuid4()
        invitation = Invitation(
            id=uuid4(),
            project_id=project_id,
            invitee_id=user_id,
            inviter_id=uuid4(),
        )
        project = Project(id=project_id, name="Project", admin_id=uuid4())
        mock_session = MagicMock()
        mock_session.get.side_effect = [invitation, project]
        mock_session.exec.side_effect = [_result(first=project), _result(rowcount=0)]
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(InvitationNotFoundError, match="not found"):
            service.accept_invitation(invitation.id, user_id)
        mock_session.add.assert_not_called()
        mock_session.commit.assert_not_called()
        mock_session.rollback.assert_called_once()

    def test_refuses_when_the_project_no_longer_exists(self):
        """A project deleted meanwhile took its invitations with it."""
        # GIVEN
        user_id = uuid4()
        invitation = Invitation(
            id=uuid4(),
            project_id=uuid4(),
            invitee_id=user_id,
            inviter_id=uuid4(),
        )
        mock_session = MagicMock()
        mock_session.get.return_value = invitation
        mock_session.exec.side_effect = [_result(first=None)]
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(InvitationNotFoundError, match="not found"):
            service.accept_invitation(invitation.id, user_id)
        mock_session.add.assert_not_called()
        mock_session.commit.assert_not_called()

    def test_raises_error_when_invitation_not_found(self):
        """InvitationNotFoundError is raised when invitation doesn't exist."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.get.return_value = None
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(InvitationNotFoundError, match="not found"):
            service.accept_invitation(uuid4(), uuid4())

    def test_raises_error_when_invitation_not_for_user(self):
        """InvitationNotFoundError is raised when invitation is for different user."""
        # GIVEN
        invitation = Invitation(
            id=uuid4(),
            project_id=uuid4(),
            invitee_id=uuid4(),  # Different user
            inviter_id=uuid4(),
        )
        mock_session = MagicMock()
        mock_session.get.return_value = invitation
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(InvitationNotFoundError, match="not found"):
            service.accept_invitation(invitation.id, uuid4())  # Different user_id

    def test_raises_error_when_user_already_member(self):
        """UserAlreadyMemberError is raised when user is already a member."""
        # GIVEN
        user_id = uuid4()
        project_id = uuid4()
        invitation = Invitation(
            id=uuid4(),
            project_id=project_id,
            invitee_id=user_id,
            inviter_id=uuid4(),
        )
        existing_membership = ProjectMember(
            id=uuid4(),
            project_id=project_id,
            user_id=user_id,
            role=MemberRole.EXPERT,
        )
        project = Project(id=project_id, name="Project", admin_id=uuid4())
        mock_session = MagicMock()
        mock_session.get.side_effect = [invitation, project]
        mock_session.exec.side_effect = [
            _result(first=project),
            _result(rowcount=1),
            _result(first=existing_membership),
        ]
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(UserAlreadyMemberError, match="already a member"):
            service.accept_invitation(invitation.id, user_id)
        # The invitation is still consumed, and nothing is added
        mock_session.commit.assert_called_once()
        mock_session.add.assert_not_called()

    def test_refuses_an_invitation_into_the_example_project(self):
        """An invitation that predates the creation rule still cannot be accepted.

        Accepting is the step that writes the membership, so a guard on creation alone
        leaves every already-pending invitation able to add a fourteenth expert.
        """
        # GIVEN
        user_id = uuid4()
        project_id = uuid4()
        invitation = Invitation(
            id=uuid4(),
            project_id=project_id,
            invitee_id=user_id,
            inviter_id=uuid4(),
        )
        example = Project(id=project_id, name="Example", admin_id=uuid4(), is_example=True)
        mock_session = MagicMock()
        mock_session.get.side_effect = [invitation, example]
        mock_session.exec.side_effect = [_result(first=example)]
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(ExampleProjectInvitationError, match="example project"):
            service.accept_invitation(invitation.id, user_id)
        mock_session.add.assert_not_called()
        mock_session.commit.assert_not_called()
        mock_session.delete.assert_not_called()


class TestInvitationServiceDeclineInvitation:
    """Tests for InvitationService.decline_invitation method."""

    def test_deletes_invitation(self):
        """Invitation is deleted when declined."""
        # GIVEN
        invitation_id = uuid4()
        user_id = uuid4()
        invitation = Invitation(
            id=invitation_id,
            project_id=uuid4(),
            invitee_id=user_id,
            inviter_id=uuid4(),
        )
        mock_session = MagicMock()
        mock_session.get.return_value = invitation
        mock_session.exec.return_value = _result(rowcount=1)
        service = InvitationService(mock_session)

        # WHEN
        service.decline_invitation(invitation_id, user_id)

        # THEN
        mock_session.exec.assert_called_once()
        mock_session.commit.assert_called_once()
        mock_session.rollback.assert_not_called()

    def test_refuses_when_the_invitation_was_removed_meanwhile(self):
        """A DELETE that matched no row means an accept or a revoke won."""
        # GIVEN
        user_id = uuid4()
        invitation = Invitation(
            id=uuid4(),
            project_id=uuid4(),
            invitee_id=user_id,
            inviter_id=uuid4(),
        )
        mock_session = MagicMock()
        mock_session.get.return_value = invitation
        mock_session.exec.return_value = _result(rowcount=0)
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(InvitationNotFoundError, match="not found"):
            service.decline_invitation(invitation.id, user_id)
        mock_session.commit.assert_not_called()
        mock_session.rollback.assert_called_once()

    def test_raises_error_when_invitation_not_found(self):
        """InvitationNotFoundError is raised when invitation doesn't exist."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.get.return_value = None
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(InvitationNotFoundError, match="not found"):
            service.decline_invitation(uuid4(), uuid4())

    def test_raises_error_when_invitation_not_for_user(self):
        """InvitationNotFoundError is raised when invitation is for different user."""
        # GIVEN
        invitation = Invitation(
            id=uuid4(),
            project_id=uuid4(),
            invitee_id=uuid4(),  # Different user
            inviter_id=uuid4(),
        )
        mock_session = MagicMock()
        mock_session.get.return_value = invitation
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(InvitationNotFoundError, match="not found"):
            service.decline_invitation(invitation.id, uuid4())


class TestInvitationServiceRevokeInvitation:
    """Tests for InvitationService.revoke_invitation method."""

    def test_deletes_invitation(self):
        """Invitation is deleted when its project's admin revokes it."""
        # GIVEN
        project_id = uuid4()
        admin_id = uuid4()
        invitation = Invitation(
            id=uuid4(),
            project_id=project_id,
            invitee_id=uuid4(),
            inviter_id=uuid4(),
        )
        mock_session = MagicMock()
        mock_session.get.return_value = invitation
        mock_session.exec.side_effect = [
            *(_result(first=row) for row in _lock_rows(project_id, admin_id)),
            _result(rowcount=1),
        ]
        service = InvitationService(mock_session)

        # WHEN
        service.revoke_invitation(project_id, invitation.id, admin_id)

        # THEN
        assert mock_session.exec.call_count == 3, "the two reads of the lock and the DELETE"
        mock_session.commit.assert_called_once()
        mock_session.rollback.assert_not_called()

    def test_refuses_when_the_invitation_was_removed_meanwhile(self):
        """A DELETE that matched no row means an accept or a decline won."""
        # GIVEN
        project_id = uuid4()
        admin_id = uuid4()
        invitation = Invitation(
            id=uuid4(),
            project_id=project_id,
            invitee_id=uuid4(),
            inviter_id=uuid4(),
        )
        mock_session = MagicMock()
        mock_session.get.return_value = invitation
        mock_session.exec.side_effect = [
            *(_result(first=row) for row in _lock_rows(project_id, admin_id)),
            _result(rowcount=0),
        ]
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(InvitationNotFoundError, match="not found"):
            service.revoke_invitation(project_id, invitation.id, admin_id)
        mock_session.commit.assert_not_called()
        mock_session.rollback.assert_called_once()

    def test_raises_error_when_invitation_not_found(self):
        """InvitationNotFoundError is raised when invitation doesn't exist."""
        # GIVEN
        project_id = uuid4()
        admin_id = uuid4()
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = _lock_rows(project_id, admin_id)
        mock_session.get.return_value = None
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(InvitationNotFoundError, match="not found"):
            service.revoke_invitation(project_id, uuid4(), admin_id)
        assert mock_session.exec.call_count == 2, "only the lock reads the database"

    def test_raises_error_when_invitation_belongs_to_another_project(self):
        """InvitationNotFoundError is raised for an invitation of a different project."""
        # GIVEN
        invitation = Invitation(
            id=uuid4(),
            project_id=uuid4(),
            invitee_id=uuid4(),
            inviter_id=uuid4(),
        )
        project_id = uuid4()
        admin_id = uuid4()
        mock_session = MagicMock()
        mock_session.exec.return_value.first.side_effect = _lock_rows(project_id, admin_id)
        mock_session.get.return_value = invitation
        service = InvitationService(mock_session)

        # WHEN/THEN
        with pytest.raises(InvitationNotFoundError, match="not found"):
            service.revoke_invitation(project_id, invitation.id, admin_id)
        assert mock_session.exec.call_count == 2, "only the lock reads the database"
        mock_session.commit.assert_not_called()


class TestInvitationServiceGetUserInvitations:
    """Tests for InvitationService.get_user_invitations method."""

    def test_returns_empty_list_when_no_invitations(self):
        """Returns empty list when user has no invitations."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.all.return_value = []
        service = InvitationService(mock_session)

        # WHEN
        result = service.get_user_invitations(uuid4())

        # THEN
        assert result == []

    def test_returns_invitations_with_details(self):
        """Returns list of InvitationWithDetails when invitations exist."""
        # GIVEN
        user_id = uuid4()
        project_id = uuid4()
        inviter_id = uuid4()
        invitation = Invitation(
            id=uuid4(),
            project_id=project_id,
            invitee_id=user_id,
            inviter_id=inviter_id,
            created_at=datetime.now(UTC),
        )
        project = Project(
            id=project_id,
            name="Test Project",
            admin_id=inviter_id,
        )
        inviter = User(
            id=inviter_id,
            email="inviter@example.com",
            hashed_password="hash",
            first_name="Inviter",
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.all.return_value = [
            (invitation, project, inviter, 5)  # 5 members
        ]
        service = InvitationService(mock_session)

        # WHEN
        result = service.get_user_invitations(user_id)

        # THEN
        assert len(result) == 1
        assert result[0].invitation == invitation
        assert result[0].project == project
        assert result[0].inviter == inviter
        assert result[0].member_count == 5


class TestInvitationServiceGetProjectInvitations:
    """Tests for InvitationService.get_project_invitations method."""

    def test_returns_empty_list_when_no_invitations(self):
        """Returns empty list when project has no pending invitations."""
        # GIVEN
        mock_session = MagicMock()
        mock_session.exec.return_value.all.return_value = []
        service = InvitationService(mock_session)

        # WHEN
        result = service.get_project_invitations(uuid4())

        # THEN
        assert result == []

    def test_returns_invitation_user_tuples(self):
        """Returns list of (Invitation, User) tuples for pending invitations."""
        # GIVEN
        project_id = uuid4()
        invitee_id = uuid4()
        invitation = Invitation(
            id=uuid4(),
            project_id=project_id,
            invitee_id=invitee_id,
            inviter_id=uuid4(),
            created_at=datetime.now(UTC),
        )
        invitee = User(
            id=invitee_id,
            email="invitee@example.com",
            hashed_password="hash",
            first_name="Invitee",
            last_name="User",
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.all.return_value = [(invitation, invitee)]
        service = InvitationService(mock_session)

        # WHEN
        result = service.get_project_invitations(project_id)

        # THEN
        assert len(result) == 1
        returned_invitation, returned_user = result[0]
        assert returned_invitation == invitation
        assert returned_user == invitee
        assert returned_user.email == "invitee@example.com"

    def test_returns_multiple_invitations(self):
        """Returns all pending invitations for the project."""
        # GIVEN
        project_id = uuid4()
        inv1 = Invitation(
            id=uuid4(),
            project_id=project_id,
            invitee_id=uuid4(),
            inviter_id=uuid4(),
            created_at=datetime.now(UTC),
        )
        user1 = User(
            id=inv1.invitee_id,
            email="a@example.com",
            hashed_password="hash",
            first_name="Alice",
        )
        inv2 = Invitation(
            id=uuid4(),
            project_id=project_id,
            invitee_id=uuid4(),
            inviter_id=uuid4(),
            created_at=datetime.now(UTC),
        )
        user2 = User(
            id=inv2.invitee_id,
            email="b@example.com",
            hashed_password="hash",
            first_name="Bob",
        )
        mock_session = MagicMock()
        mock_session.exec.return_value.all.return_value = [(inv1, user1), (inv2, user2)]
        service = InvitationService(mock_session)

        # WHEN
        result = service.get_project_invitations(project_id)

        # THEN
        assert len(result) == 2

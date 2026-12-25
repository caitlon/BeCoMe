"""API exception hierarchy.

All custom exceptions for the API layer are defined here.
"""


class BeCoMeAPIError(Exception):
    """Base exception for all API errors."""


class NotFoundError(BeCoMeAPIError):
    """Base exception for resource not found errors."""


class ValidationError(BeCoMeAPIError):
    """Base exception for validation errors."""


# User-related exceptions
class UserExistsError(ValidationError):
    """Raised when trying to create a user with existing email."""


class InvalidCredentialsError(BeCoMeAPIError):
    """Raised when authentication fails.

    :param message: Error message
    :param email: Email address that was attempted (for logging)
    :param reason: Failure reason for logging (user_not_found, invalid_password)
    """

    def __init__(
        self,
        message: str = "Invalid credentials",
        email: str | None = None,
        reason: str = "unknown",
    ) -> None:
        super().__init__(message)
        self.email = email
        self.reason = reason


class CurrentPasswordIncorrectError(BeCoMeAPIError):
    """Raised when a password change is given a wrong current password.

    Separate from :class:`InvalidCredentialsError` because the caller is signed in: the
    answer must not be a 401, which the SPA reads as a lost session.
    """


class LoginThrottledError(BeCoMeAPIError):
    """Raised when an account is temporarily locked after too many failed logins."""


class CurrentPasswordThrottledError(BeCoMeAPIError):
    """Raised when an account is locked out of current-password checks after repeated misses.

    Separate from :class:`LoginThrottledError`, whose wording is about signing in: the
    caller here is signed in already, and the lock does not touch their ability to log in.
    """


class AccountHasOwnedProjectsError(BeCoMeAPIError):
    """Raised when account deletion is blocked because the user still owns projects."""


class InvalidProjectDispositionError(ValidationError):
    """Raised when an account-deletion project disposition is invalid (bad transfer target)."""


# Project-related exceptions
class ProjectNotFoundError(NotFoundError):
    """Raised when project is not found."""


class MemberNotFoundError(NotFoundError):
    """Raised when member is not found in project."""


class ProjectOwnershipChangedError(BeCoMeAPIError):
    """Raised when an admin's write finds that the caller is no longer the project's admin."""


class AdminCannotLeaveProjectError(BeCoMeAPIError):
    """Raised when the project admin tries to leave; ownership must be transferred first."""


# Invitation-related exceptions
class InvitationNotFoundError(NotFoundError):
    """Raised when invitation is not found."""


class UserAlreadyMemberError(ValidationError):
    """Raised when user is already a member of the project."""


class UserNotFoundForInvitationError(NotFoundError):
    """Raised when user with specified email is not found for invitation."""


class AlreadyInvitedError(ValidationError):
    """Raised when user already has a pending invitation to the project."""


class ExampleProjectInvitationError(ValidationError):
    """Raised when someone tries to invite an expert into the example project."""


# Opinion-related exceptions
class OpinionNotFoundError(NotFoundError):
    """Raised when opinion is not found."""


class ValuesOutOfRangeError(ValidationError):
    """Raised when opinion values are outside project scale."""


class ScaleRangeError(ValidationError):
    """Raised when scale_min >= scale_max."""


class ScaleExcludesOpinionsError(BeCoMeAPIError):
    """Raised when a scale change would leave existing opinions outside the new range."""


# Paging exceptions (api/pagination.py)
class InvalidCursorError(ValidationError):
    """Raised when a list cursor cannot be read."""


class CursorWithOffsetError(ValidationError):
    """Raised when a list request carries both a cursor and an offset."""


# Password-reset exceptions
class InvalidResetTokenError(ValidationError):
    """Raised when a password reset token is unknown or already used."""


class ResetTokenExpiredError(ValidationError):
    """Raised when a password reset token has expired."""


# Email-verification exceptions. Both map to the same opaque 400, so a caller
# cannot use the response to tell an unknown link from a spent or expired one.
class InvalidVerificationTokenError(ValidationError):
    """Raised when an email verification token is unknown or already used."""


class VerificationTokenExpiredError(ValidationError):
    """Raised when an email verification token has expired."""


class VerificationPasswordMismatchError(BeCoMeAPIError):
    """Raised when the password posted with an activation link is not the one it carries.

    Answered distinguishably rather than folded into the opaque 400 above. Whoever
    reaches this point already holds a live link, so admitting that the link itself is
    fine tells them nothing new. Telling a user who simply mistyped that their link is
    broken would send them round the loop asking for another one.
    """


class EmailNotVerifiedError(BeCoMeAPIError):
    """Raised when a correct password is presented for an account still unverified."""


# Email-policy exceptions (api/services/email_policy.py). Both depend solely on
# the domain string, never on database state, so neither can leak whether an
# account already exists for the address.
class DisposableEmailDomainError(ValidationError):
    """Raised when a registration address uses a known disposable-mail domain."""


class UnresolvableEmailDomainError(ValidationError):
    """Raised when a registration address's domain has no mail-capable DNS records."""


# Bot-check exception (api/services/turnstile_service.py). One type for every way the
# check can refuse, so the answer is the same whether the request carried no token at
# all, one Cloudflare rejected, or one minted for another form or another site.
class TurnstileVerificationError(BeCoMeAPIError):
    """Raised when a request carries no Turnstile token, or none Cloudflare vouches for."""


# Profile-photo upload refusals (api/routes/users.py). Each one is a distinct 400 with
# its own code, so the SPA can say which check refused the file.
class PhotoTypeNotAllowedError(BeCoMeAPIError):
    """Raised when an uploaded photo's declared content type is not an allowed image type."""


class PhotoTooLargeError(BeCoMeAPIError):
    """Raised when an uploaded photo is larger than the byte limit."""


class PhotoContentMismatchError(BeCoMeAPIError):
    """Raised when an uploaded photo's bytes are not the image type it declared."""


class PhotoUnreadableError(BeCoMeAPIError):
    """Raised when an uploaded photo has the right signature but its header does not parse."""


class PhotoDimensionsTooLargeError(BeCoMeAPIError):
    """Raised when an uploaded photo's header parses and declares a canvas over the limit."""

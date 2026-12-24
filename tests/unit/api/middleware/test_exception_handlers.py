"""Tests for exception handlers."""

import asyncio
import io
import json
import logging
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI, UploadFile, status
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from starlette.datastructures import UploadFile as StarletteUploadFile

from api.exceptions import (
    AccountHasOwnedProjectsError,
    AdminCannotLeaveProjectError,
    AlreadyInvitedError,
    BeCoMeAPIError,
    CurrentPasswordIncorrectError,
    CurrentPasswordThrottledError,
    DisposableEmailDomainError,
    EmailNotVerifiedError,
    ExampleProjectInvitationError,
    InvalidCredentialsError,
    InvalidProjectDispositionError,
    InvitationNotFoundError,
    NotFoundError,
    PhotoContentMismatchError,
    PhotoDimensionsTooLargeError,
    PhotoTooLargeError,
    PhotoTypeNotAllowedError,
    PhotoUnreadableError,
    ProjectNotFoundError,
    ProjectOwnershipChangedError,
    ScaleExcludesOpinionsError,
    ScaleRangeError,
    TurnstileVerificationError,
    UnresolvableEmailDomainError,
    UserAlreadyMemberError,
    UserNotFoundForInvitationError,
    ValidationError,
    ValuesOutOfRangeError,
)
from api.middleware.exception_handlers import (
    CURRENT_PASSWORD_INCORRECT_CODE,
    EXCEPTION_MAP,
    SCALE_EXCLUDES_OPINIONS_CODE,
    TURNSTILE_REFUSED_CODE,
    _get_status_and_detail,
    become_api_error_handler,
    register_exception_handlers,
    request_validation_error_handler,
    unhandled_exception_handler,
)
from api.services.email.exceptions import EmailError, EmailSendError
from api.services.storage.exceptions import StorageUploadError


class TestGetStatusAndDetail:
    """Tests for _get_status_and_detail function."""

    def test_unknown_not_found_error_uses_base_class_mapping(self):
        """
        GIVEN a NotFoundError subclass not in EXCEPTION_MAP
        WHEN _get_status_and_detail is called
        THEN it falls back to NotFoundError base class mapping
        """

        # GIVEN: custom NotFoundError not in EXCEPTION_MAP
        class CustomNotFoundError(NotFoundError):
            pass

        exc = CustomNotFoundError("Resource not found")

        # WHEN
        status_code, detail = _get_status_and_detail(exc)

        # THEN
        assert status_code == status.HTTP_404_NOT_FOUND
        assert detail == "Resource not found"

    def test_unknown_validation_error_uses_base_class_mapping(self):
        """
        GIVEN a ValidationError subclass not in EXCEPTION_MAP
        WHEN _get_status_and_detail is called
        THEN it falls back to ValidationError base class mapping
        """

        # GIVEN: custom ValidationError not in EXCEPTION_MAP
        class CustomValidationError(ValidationError):
            pass

        exc = CustomValidationError("Validation failed")

        # WHEN
        status_code, detail = _get_status_and_detail(exc)

        # THEN
        assert status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert detail == "Validation failed"

    def test_unknown_become_api_error_uses_base_class_mapping(self):
        """
        GIVEN a BeCoMeAPIError subclass not in EXCEPTION_MAP
        WHEN _get_status_and_detail is called
        THEN it falls back to BeCoMeAPIError base class mapping (400)
        """

        # GIVEN: custom BeCoMeAPIError not in EXCEPTION_MAP
        class CustomAPIError(BeCoMeAPIError):
            pass

        exc = CustomAPIError("Something went wrong")

        # WHEN
        status_code, detail = _get_status_and_detail(exc)

        # THEN
        assert status_code == status.HTTP_400_BAD_REQUEST
        assert detail == "Something went wrong"

    def test_base_become_api_error_uses_default(self):
        """
        GIVEN a plain BeCoMeAPIError instance
        WHEN _get_status_and_detail is called
        THEN it uses base class mapping (400)
        """
        # GIVEN
        exc = BeCoMeAPIError("Base error")

        # WHEN
        status_code, detail = _get_status_and_detail(exc)

        # THEN
        assert status_code == status.HTTP_400_BAD_REQUEST
        assert detail == "Base error"

    def test_known_exception_uses_exact_mapping(self):
        """
        GIVEN an exception type that exists in EXCEPTION_MAP
        WHEN _get_status_and_detail is called
        THEN it returns the mapped status code and message
        """
        # GIVEN
        exc = ProjectNotFoundError("Project 123 not found")

        # WHEN
        status_code, detail = _get_status_and_detail(exc)

        # THEN
        assert status_code == status.HTTP_404_NOT_FOUND
        assert detail == "Project not found"  # From MAP, not exception message

    def test_exception_with_none_detail_uses_message(self):
        """
        GIVEN an exception with None detail in EXCEPTION_MAP
        WHEN _get_status_and_detail is called
        THEN it uses the exception message as detail
        """
        # GIVEN
        exc = ValuesOutOfRangeError("Values 1, 5, 10 are outside range [0, 7]")

        # WHEN
        status_code, detail = _get_status_and_detail(exc)

        # THEN
        assert status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert detail == "Values 1, 5, 10 are outside range [0, 7]"


class TestEmailFailureMapping:
    """A failed send that no route catches answers with a fixed text."""

    def test_an_uncaught_send_error_answers_503_without_its_text(self):
        """
        GIVEN an app whose route lets an EmailSendError through
        WHEN the route is called
        THEN the answer is a 503 with a fixed detail and nothing of the error's text
        """
        # GIVEN
        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/send")
        def send() -> None:
            raise EmailSendError("marker: https://mail.example")

        # WHEN
        response = TestClient(app).get("/send")

        # THEN
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert response.json() == {"detail": "Email temporarily unavailable"}

    def test_every_email_error_has_an_entry_of_its_own(self):
        """
        GIVEN the email exceptions
        WHEN the map is searched by exact type, as the handler does
        THEN each is there with a fixed detail, so none falls back to its own text
        """
        # GIVEN
        errors = [EmailError]
        for error in errors:
            errors.extend(error.__subclasses__())

        # WHEN/THEN
        assert EmailSendError in errors
        assert [error for error in errors if not EXCEPTION_MAP.get(error, (0, None))[1]] == []


class TestEmailPolicyExceptionMapping:
    """Tests for the disposable/MX email-policy exception mappings.

    Both map to 400 with their own distinguishable copy, and neither reveals
    the underlying exception message (which carries the raw domain).
    """

    def test_disposable_email_domain_error_maps_to_400_with_its_own_copy(self):
        """
        GIVEN a DisposableEmailDomainError
        WHEN _get_status_and_detail is called
        THEN it maps to 400 with the disposable-address copy, not the raw message
        """
        # GIVEN
        exc = DisposableEmailDomainError("disposable email domain: mailinator.com")

        # WHEN
        status_code, detail = _get_status_and_detail(exc)

        # THEN
        assert status_code == status.HTTP_400_BAD_REQUEST
        assert detail == "That looks like a temporary address"
        assert "mailinator.com" not in detail

    def test_unresolvable_email_domain_error_maps_to_400_with_its_own_copy(self):
        """
        GIVEN an UnresolvableEmailDomainError
        WHEN _get_status_and_detail is called
        THEN it maps to 400 with the unresolvable-domain copy, not the raw message
        """
        # GIVEN
        exc = UnresolvableEmailDomainError(
            "domain has no mail-capable DNS records: doesnotexist.invalid"
        )

        # WHEN
        status_code, detail = _get_status_and_detail(exc)

        # THEN
        assert status_code == status.HTTP_400_BAD_REQUEST
        assert detail == "We could not find that domain. Check for a typo."
        assert "doesnotexist.invalid" not in detail

    def test_the_two_email_policy_messages_are_distinguishable(self):
        """
        GIVEN both email-policy exceptions
        WHEN mapped to a detail message
        THEN the two messages differ, so the caller can tell the reasons apart
        """
        # GIVEN
        disposable = DisposableEmailDomainError("disposable email domain: mailinator.com")
        unresolvable = UnresolvableEmailDomainError("domain has no mail-capable DNS records: x")

        # WHEN
        _, disposable_detail = _get_status_and_detail(disposable)
        _, unresolvable_detail = _get_status_and_detail(unresolvable)

        # THEN
        assert disposable_detail != unresolvable_detail


class TestBecomeApiErrorHandler:
    """Tests for become_api_error_handler function."""

    def test_returns_json_response_with_correct_status(self):
        """
        GIVEN a BeCoMeAPIError
        WHEN become_api_error_handler is called
        THEN it returns JSONResponse with correct status and detail
        """
        # GIVEN
        request = MagicMock()
        exc = ProjectNotFoundError("Project 123 not found")

        # WHEN
        response = become_api_error_handler(request, exc)

        # THEN
        assert response.status_code == status.HTTP_404_NOT_FOUND
        assert response.body == b'{"detail":"Project not found"}'

    def test_invalid_credentials_adds_www_authenticate_header(self):
        """
        GIVEN an InvalidCredentialsError
        WHEN become_api_error_handler is called
        THEN it adds WWW-Authenticate header to response
        """
        # GIVEN
        request = MagicMock()
        exc = InvalidCredentialsError()

        # WHEN
        response = become_api_error_handler(request, exc)

        # THEN
        assert response.status_code == status.HTTP_401_UNAUTHORIZED
        assert response.headers.get("WWW-Authenticate") == "Bearer"

    def test_invalid_credentials_with_email_logs_failure(self):
        """
        GIVEN an InvalidCredentialsError with email
        WHEN become_api_error_handler is called
        THEN it logs the failed login attempt
        """
        # GIVEN
        request = MagicMock()
        exc = InvalidCredentialsError(
            email="test@example.com",
            reason="invalid_password",
        )

        with patch("api.middleware.exception_handlers.log_login_failure") as mock_log:
            # WHEN
            become_api_error_handler(request, exc)

            # THEN
            mock_log.assert_called_once_with(
                "test@example.com",
                "invalid_password",
                request,
            )

    def test_invalid_credentials_without_email_skips_logging(self):
        """
        GIVEN an InvalidCredentialsError without email
        WHEN become_api_error_handler is called
        THEN it does not log the attempt
        """
        # GIVEN
        request = MagicMock()
        exc = InvalidCredentialsError()  # No email

        with patch("api.middleware.exception_handlers.log_login_failure") as mock_log:
            # WHEN
            become_api_error_handler(request, exc)

            # THEN
            mock_log.assert_not_called()

    def test_wrong_current_password_logs_password_change_failure(self):
        """
        GIVEN a wrong current password on a password change
        WHEN become_api_error_handler is called
        THEN it logs a password-change failure, not a login failure
        """
        # GIVEN
        request = MagicMock()
        exc = CurrentPasswordIncorrectError("Current password is incorrect")

        with (
            patch("api.middleware.exception_handlers.log_password_change_failure") as mock_pcf,
            patch("api.middleware.exception_handlers.log_login_failure") as mock_lf,
        ):
            # WHEN
            become_api_error_handler(request, exc)

            # THEN
            mock_pcf.assert_called_once_with(request)
            mock_lf.assert_not_called()

    def test_throttled_current_password_logs_the_lock_only(self):
        """
        GIVEN a current-password check refused by the per-account lock
        WHEN become_api_error_handler is called
        THEN it answers 429 and logs the lock, not a password-change or login failure
        """
        request = MagicMock()

        with (
            patch("api.middleware.exception_handlers.log_current_password_locked") as mock_lock,
            patch("api.middleware.exception_handlers.log_password_change_failure") as mock_pcf,
            patch("api.middleware.exception_handlers.log_login_failure") as mock_lf,
        ):
            response = become_api_error_handler(request, CurrentPasswordThrottledError())

        assert response.status_code == 429
        assert json.loads(response.body) == {
            "detail": "Too many failed password attempts. Please try again later."
        }
        mock_lock.assert_called_once_with(request)
        mock_pcf.assert_not_called()
        mock_lf.assert_not_called()

    def test_invalid_credentials_does_not_log_password_change_failure(self):
        """
        GIVEN a failed login
        WHEN become_api_error_handler is called
        THEN no password-change failure is logged
        """
        # GIVEN
        request = MagicMock()
        exc = InvalidCredentialsError(email="test@example.com", reason="invalid_password")

        with (
            patch("api.middleware.exception_handlers.log_password_change_failure") as mock_pcf,
            patch("api.middleware.exception_handlers.log_login_failure"),
        ):
            # WHEN
            become_api_error_handler(request, exc)

            # THEN
            mock_pcf.assert_not_called()


class TestMachineReadableErrorCodes:
    """A 403 the SPA has to act on differently carries a code, not just a status.

    ``POST /auth/login`` can answer 403 for two unrelated reasons: the account is
    unverified, and the bot check refused the request. They need different screens, and
    the only thing separating them in the body used to be an English sentence. Matching
    that sentence in the SPA would break on any rewording, so the discriminator is a
    stable code the client can compare.
    """

    def test_a_turnstile_refusal_carries_a_code(self):
        """
        GIVEN the bot check refused a request
        WHEN the handler builds the response
        THEN the body carries the machine-readable turnstile code beside the detail
        """
        # GIVEN
        request = MagicMock()
        exc = TurnstileVerificationError("turnstile check refused the request: rejected")

        # WHEN
        response = become_api_error_handler(request, exc)

        # THEN
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert json.loads(response.body)["code"] == TURNSTILE_REFUSED_CODE

    def test_a_scale_change_that_excludes_opinions_is_a_409_with_a_code(self):
        """
        GIVEN a scale change that would leave an opinion outside the new range
        WHEN the handler builds the response
        THEN it answers 409 with the fixed detail and the scale code, never the message
        """
        # GIVEN
        request = MagicMock()
        exc = ScaleExcludesOpinionsError("2 opinion(s) fall outside the scale 40.0..80.0")

        # WHEN
        response = become_api_error_handler(request, exc)

        # THEN
        assert response.status_code == status.HTTP_409_CONFLICT
        assert json.loads(response.body) == {
            "detail": (
                "Existing opinions fall outside the new scale. "
                "Widen the range, or ask the experts to change their opinions first."
            ),
            "code": SCALE_EXCLUDES_OPINIONS_CODE,
        }

    def test_a_wrong_current_password_is_a_400_with_a_code_and_no_challenge(self):
        """
        GIVEN a password change with a wrong current password
        WHEN the handler builds the response
        THEN it answers 400 with the code and no WWW-Authenticate header

        A 401 on an authenticated request reads as "no session" to the SPA, which would
        refresh, retry and sign the user out over a typo.
        """
        # GIVEN
        request = MagicMock()
        exc = CurrentPasswordIncorrectError("Current password is incorrect")

        # WHEN
        response = become_api_error_handler(request, exc)

        # THEN
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert json.loads(response.body) == {
            "detail": "Current password is incorrect",
            "code": CURRENT_PASSWORD_INCORRECT_CODE,
        }
        assert "www-authenticate" not in response.headers

    def test_an_unverified_account_carries_no_code(self):
        """
        GIVEN a login blocked because the account is not verified
        WHEN the handler builds the response
        THEN the body carries no code, which is what the SPA reads as this case

        A 403 with no code is also what an older API answers, so the SPA treating it as
        the unverified case keeps working while the two services deploy separately.
        """
        # GIVEN
        request = MagicMock()
        exc = EmailNotVerifiedError("unverified")

        # WHEN
        response = become_api_error_handler(request, exc)

        # THEN
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert "code" not in json.loads(response.body)

    def test_no_token_and_a_rejected_token_carry_the_same_code(self):
        """
        GIVEN one refusal for a missing header and one for a token that failed
        WHEN the handler builds both responses
        THEN the two bodies are identical, code included

        The code tells the SPA which screen to draw. It must not also tell a caller
        which half of the check they failed, or whether it is switched on.
        """
        # GIVEN
        request = MagicMock()

        # WHEN
        absent = become_api_error_handler(
            request,
            TurnstileVerificationError("turnstile check refused the request: missing_token"),
        )
        rejected = become_api_error_handler(
            request, TurnstileVerificationError("turnstile check refused the request: rejected")
        )

        # THEN
        assert json.loads(absent.body) == json.loads(rejected.body)


class TestInvitationAndPhotoErrorCodes:
    """Each invitation and photo-upload refusal answers with its own stable code.

    So the SPA can translate these by code, a code names exactly one (status, detail) pair
    and the sentence stays as it was for any client still matching on it.
    """

    @pytest.mark.parametrize(
        ("exc", "expected_status", "detail", "code"),
        [
            (
                UserNotFoundForInvitationError("No user found with email x@example.com"),
                status.HTTP_404_NOT_FOUND,
                "No user found with this email",
                "invitee_not_found",
            ),
            (
                AlreadyInvitedError("User already has a pending invitation"),
                status.HTTP_409_CONFLICT,
                "User already has a pending invitation",
                "already_invited",
            ),
            (
                UserAlreadyMemberError("User is already a member of this project"),
                status.HTTP_409_CONFLICT,
                "You are already a member of this project",
                "already_member",
            ),
            (
                ExampleProjectInvitationError("The example project cannot take invitations"),
                status.HTTP_409_CONFLICT,
                "The example project cannot take invitations",
                "example_project_not_invitable",
            ),
            (
                InvitationNotFoundError("Invitation not found"),
                status.HTTP_404_NOT_FOUND,
                "Invitation not found",
                "invitation_not_found",
            ),
            (
                PhotoTypeNotAllowedError("content type refused"),
                status.HTTP_400_BAD_REQUEST,
                "Invalid file type. Allowed: JPEG, PNG, GIF, WebP",
                "photo_type_not_allowed",
            ),
            (
                PhotoTooLargeError("file over the limit"),
                status.HTTP_400_BAD_REQUEST,
                "File too large. Maximum size is 5 MB",
                "photo_too_large",
            ),
            (
                PhotoContentMismatchError("magic bytes disagree"),
                status.HTTP_400_BAD_REQUEST,
                "File content does not match declared type",
                "photo_content_mismatch",
            ),
            (
                PhotoDimensionsTooLargeError("canvas over the limit"),
                status.HTTP_400_BAD_REQUEST,
                "Image dimensions are too large. Maximum is 8192 pixels per side "
                "and about 16.8 megapixels in total",
                "photo_dimensions_too_large",
            ),
            (
                PhotoUnreadableError("header does not parse"),
                status.HTTP_400_BAD_REQUEST,
                "The image could not be read. Try saving it again as JPEG or PNG.",
                "photo_unreadable",
            ),
            (
                InvalidCredentialsError(email="x@example.com", reason="invalid_password"),
                status.HTTP_401_UNAUTHORIZED,
                "Incorrect email or password",
                "invalid_credentials",
            ),
            (
                DisposableEmailDomainError("disposable email domain: mailinator.com"),
                status.HTTP_400_BAD_REQUEST,
                "That looks like a temporary address",
                "disposable_email_domain",
            ),
            (
                UnresolvableEmailDomainError("domain has no mail-capable DNS records: x"),
                status.HTTP_400_BAD_REQUEST,
                "We could not find that domain. Check for a typo.",
                "unresolvable_email_domain",
            ),
            (
                ValuesOutOfRangeError("All values must be within project scale [0.0, 100.0]"),
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "All values must be within project scale [0.0, 100.0]",
                "values_out_of_range",
            ),
            (
                ScaleRangeError("scale_min (5.0) must be less than scale_max (5.0)"),
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "scale_min (5.0) must be less than scale_max (5.0)",
                "scale_range_invalid",
            ),
            (
                ScaleExcludesOpinionsError("opinion 40 outside"),
                status.HTTP_409_CONFLICT,
                "Existing opinions fall outside the new scale. "
                "Widen the range, or ask the experts to change their opinions first.",
                "scale_excludes_opinions",
            ),
            (
                InvalidProjectDispositionError("The new admin must be a member of the project."),
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "The new admin must be a member of the project.",
                "invalid_project_disposition",
            ),
            (
                AccountHasOwnedProjectsError("no disposition for a project"),
                status.HTTP_409_CONFLICT,
                "Cannot delete your account while you are the admin of one or more projects. "
                "Transfer ownership or delete those projects first.",
                "account_has_owned_projects",
            ),
            (
                AdminCannotLeaveProjectError("user 1 is the admin of project 2"),
                status.HTTP_409_CONFLICT,
                "The project admin cannot leave the project. "
                "Transfer ownership to another member first.",
                "admin_cannot_leave",
            ),
        ],
    )
    def test_refusal_answers_with_its_status_detail_and_code(
        self, exc, expected_status, detail, code
    ):
        """
        GIVEN a refusal that has a code
        WHEN the handler builds the response
        THEN the body is exactly the fixed detail plus the refusal's own code
        """
        # GIVEN
        request = MagicMock()

        # WHEN
        response = become_api_error_handler(request, exc)

        # THEN
        assert response.status_code == expected_status
        assert json.loads(response.body) == {"detail": detail, "code": code}

    def test_an_unknown_invitee_response_does_not_echo_the_address(self):
        """
        GIVEN the service message for an unknown invitee, which names the address
        WHEN the handler builds the response
        THEN the address appears nowhere in the body

        Without a mapped detail the handler would fall back to the exception message.
        """
        # GIVEN
        request = MagicMock()
        exc = UserNotFoundForInvitationError("No user found with email stranger@example.com")

        # WHEN
        response = become_api_error_handler(request, exc)

        # THEN
        assert b"stranger@example.com" not in response.body

    def test_a_pending_invitation_is_a_409_not_the_unmapped_422(self):
        """
        GIVEN AlreadyInvitedError, a ValidationError subclass
        WHEN its status is looked up
        THEN it is 409, not the 422 an unmapped ValidationError would get
        """
        # GIVEN
        exc = AlreadyInvitedError("User already has a pending invitation")

        # WHEN
        status_code, _ = _get_status_and_detail(exc)

        # THEN
        assert status_code == status.HTTP_409_CONFLICT

    def test_a_stale_ownership_transfer_is_a_409_with_a_fixed_detail(self):
        """
        GIVEN ProjectOwnershipChangedError, whose message names the project
        WHEN the handler builds the response
        THEN it is a 409 whose detail is the fixed sentence, not the message
        """
        # GIVEN
        request = MagicMock()
        exc = ProjectOwnershipChangedError("Project 1234 changed owner before the transfer")

        # WHEN
        response = become_api_error_handler(request, exc)

        # THEN
        assert response.status_code == status.HTTP_409_CONFLICT
        assert json.loads(response.body) == {
            "detail": "The project owner changed while this request was being processed. "
            "Reload the project and try again."
        }


class TestRegisterExceptionHandlers:
    """Tests for register_exception_handlers function."""

    def test_registers_handler_for_become_api_error(self):
        """
        GIVEN a FastAPI app
        WHEN register_exception_handlers is called
        THEN it registers become_api_error_handler for BeCoMeAPIError
        """
        # GIVEN
        app = FastAPI()

        # WHEN
        register_exception_handlers(app)

        # THEN
        assert BeCoMeAPIError in app.exception_handlers
        assert app.exception_handlers[BeCoMeAPIError] == become_api_error_handler


class TestExceptionLogging:
    """Tests that handled API errors are logged with context."""

    def test_logs_client_error_as_warning(self):
        """
        GIVEN a 4xx BeCoMeAPIError
        WHEN become_api_error_handler runs
        THEN it logs a WARNING carrying request_id, status, path and type
        """
        # GIVEN
        request = MagicMock()
        request.state.request_id = "rid-1"
        request.url.path = "/projects/123"
        exc = ProjectNotFoundError("Project 123 not found")

        # WHEN
        with patch("api.middleware.exception_handlers.logger") as mock_logger:
            become_api_error_handler(request, exc)

        # THEN
        mock_logger.log.assert_called_once()
        assert mock_logger.log.call_args[0][0] == logging.WARNING
        extra = mock_logger.log.call_args[1]["extra"]
        assert extra["event"] == "api_error_response"
        assert extra["status_code"] == status.HTTP_404_NOT_FOUND
        assert extra["request_id"] == "rid-1"
        assert extra["path"] == "/projects/123"
        assert extra["exception_type"] == "ProjectNotFoundError"

    def test_logs_server_error_as_error(self):
        """
        GIVEN a 5xx BeCoMeAPIError
        WHEN become_api_error_handler runs
        THEN it logs at ERROR
        """
        # GIVEN
        exc = StorageUploadError("upload failed")

        # WHEN
        with patch("api.middleware.exception_handlers.logger") as mock_logger:
            become_api_error_handler(MagicMock(), exc)

        # THEN
        mock_logger.log.assert_called_once()
        assert mock_logger.log.call_args[0][0] == logging.ERROR
        assert mock_logger.log.call_args[1]["extra"]["status_code"] == 503


class TestRequestValidationErrorHandler:
    """Tests for the request validation error handler."""

    @staticmethod
    def _error(input_value, loc=("body", "scale_min")):
        return RequestValidationError(
            [
                {
                    "type": "finite_number",
                    "loc": loc,
                    "msg": "Input should be finite",
                    "input": input_value,
                }
            ]
        )

    @pytest.mark.parametrize(
        ("value", "expected"),
        [(float("nan"), "nan"), (float("inf"), "inf"), (float("-inf"), "-inf")],
    )
    def test_top_level_non_finite_input_is_stringified(self, value, expected):
        """
        GIVEN a validation error whose rejected input is a non-finite float
        WHEN request_validation_error_handler runs
        THEN it returns 422 with the input as a string instead of failing to render
        """
        # GIVEN
        exc = self._error(value)

        # WHEN
        response = request_validation_error_handler(MagicMock(), exc)

        # THEN
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert json.loads(response.body)["detail"][0]["input"] == expected

    def test_nested_non_finite_input_is_stringified(self):
        """
        GIVEN a validation error whose rejected input holds non-finite floats at depth
        WHEN request_validation_error_handler runs
        THEN every one of them is stringified and finite values are untouched
        """
        # GIVEN
        exc = self._error({"peak": float("nan"), "bounds": [1.5, float("inf"), [float("-inf")]]})

        # WHEN
        response = request_validation_error_handler(MagicMock(), exc)

        # THEN
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert json.loads(response.body)["detail"][0]["input"] == {
            "peak": "nan",
            "bounds": [1.5, "inf", ["-inf"]],
        }

    def test_lone_surrogate_is_written_as_its_escape(self):
        """
        GIVEN a validation error with lone surrogates in the input, a key and the location
        WHEN request_validation_error_handler runs
        THEN it returns 422 with each of them as a readable escape and the other text untouched
        """
        # GIVEN
        text = "P\u0159\u00edklad \U0001f600"
        exc = self._error(
            {"name": "a\ud800b", "k\udfff": [text, "\ud83d"]}, loc=("body", "x\ud800")
        )

        # WHEN
        response = request_validation_error_handler(MagicMock(), exc)

        # THEN
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        error = json.loads(response.body)["detail"][0]
        assert error["input"] == {"name": r"a\ud800b", r"k\udfff": [text, r"\ud83d"]}
        assert error["loc"] == ["body", r"x\ud800"]

    @pytest.mark.parametrize("upload", [StarletteUploadFile, UploadFile])
    @pytest.mark.parametrize(
        ("filename", "expected"),
        [("photo.png", "photo.png"), ("a\ud800b", r"a\ud800b"), (None, "")],
        ids=["name", "surrogate", "no-name"],
    )
    def test_upload_is_named_by_its_file_name(self, upload, filename, expected):
        """
        GIVEN a validation error whose rejected input holds an uploaded file, alone or nested
        WHEN request_validation_error_handler runs
        THEN each upload is written as its file name and nothing else of it is in the body
        """
        # GIVEN
        file = upload(io.BytesIO(b"file content"), filename=filename)
        errors = [
            {"type": "string_type", "loc": ("body", "a"), "msg": "m", "input": file},
            {"type": "string_type", "loc": ("body", "b"), "msg": "m", "input": {"k": [file]}},
        ]

        # WHEN
        response = request_validation_error_handler(MagicMock(), RequestValidationError(errors))

        # THEN
        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        detail = json.loads(response.body)["detail"]
        assert [error["input"] for error in detail] == [expected, {"k": [expected]}]

    @pytest.mark.parametrize(
        "value",
        [
            "abc",
            "P\u0159\u00edklad \U0001f600 \\ud800",
            "a" * 1024,
            {"k": "a" * 1020},
            [1.5, True, None, {"k": ["b"] * 300}],
        ],
        ids=["short", "scripts", "longest-text", "longest-object", "nested"],
    )
    def test_ordinary_error_body_matches_fastapi_default(self, value):
        """
        GIVEN an ordinary validation error, with text of any script, a typed escape or the
            longest value that is still quoted whole
        WHEN request_validation_error_handler runs
        THEN its body equals what FastAPI's default handler produces
        """
        # GIVEN
        exc = self._error(value, loc=("body", "name"))

        # WHEN
        response = request_validation_error_handler(MagicMock(), exc)

        # THEN
        default = asyncio.run(request_validation_exception_handler(MagicMock(), exc))
        assert response.status_code == default.status_code
        assert json.loads(response.body) == json.loads(default.body)

    def test_long_upload_name_is_quoted_by_its_start(self):
        """
        GIVEN a validation error whose rejected input is an upload with a very long name
        WHEN request_validation_error_handler runs
        THEN the start of the name and its length are in the answer
        """
        # GIVEN
        exc = self._error(UploadFile(io.BytesIO(b""), filename="a" * 1025))

        # WHEN
        response = request_validation_error_handler(MagicMock(), exc)

        # THEN
        [error] = json.loads(response.body)["detail"]
        assert error["input"] == "a" * 1024 + "... (1025 characters)"

    @pytest.mark.parametrize(
        "value",
        [{"k": "a" * 1021}, {"a" * 1021: 1}, ["a" * 1022], [[]] * 400, [0] * 1023],
        ids=["value", "key", "item", "empty-lists", "numbers"],
    )
    def test_long_object_or_list_is_left_out(self, value):
        """
        GIVEN a validation error whose rejected input is an object or a list just too long
        WHEN request_validation_error_handler runs
        THEN the error keeps its place and message and carries no input
        """
        # WHEN
        response = request_validation_error_handler(MagicMock(), self._error(value))

        # THEN
        [error] = json.loads(response.body)["detail"]
        assert error.keys() == {"type", "loc", "msg"}

    def test_the_first_error_is_always_there(self, monkeypatch):
        """
        GIVEN a limit that not even one error fits into
        WHEN request_validation_error_handler runs on two errors
        THEN the first one is in the answer, because a client reads its message
        """
        # GIVEN
        monkeypatch.setattr("api.middleware.exception_handlers._MAX_DETAIL_LENGTH", 1)
        errors = [
            {"type": "missing", "loc": ("body", name), "msg": "Field required", "input": {}}
            for name in ("a", "b")
        ]

        # WHEN
        response = request_validation_error_handler(MagicMock(), RequestValidationError(errors))

        # THEN
        assert [error["loc"] for error in json.loads(response.body)["detail"]] == [["body", "a"]]

    def test_register_adds_validation_handler(self):
        """
        GIVEN a FastAPI app
        WHEN register_exception_handlers runs
        THEN request_validation_error_handler is registered for RequestValidationError
        """
        # GIVEN
        app = FastAPI()

        # WHEN
        register_exception_handlers(app)

        # THEN
        assert app.exception_handlers[RequestValidationError] == request_validation_error_handler


class TestUnhandledExceptionHandler:
    """Tests for the catch-all exception handler."""

    def test_returns_500_with_generic_detail(self):
        """
        GIVEN an unexpected exception
        WHEN unhandled_exception_handler runs
        THEN it returns a 500 response with a generic detail
        """
        # GIVEN
        request = MagicMock()
        request.state.request_id = "rid-2"
        request.url.path = "/boom"
        exc = RuntimeError("kaboom")

        # WHEN
        with patch("api.middleware.exception_handlers.logger"):
            response = unhandled_exception_handler(request, exc)

        # THEN
        assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
        assert response.body == b'{"detail":"Internal server error"}'

    def test_logs_error_with_traceback(self):
        """
        GIVEN an unexpected exception
        WHEN unhandled_exception_handler runs
        THEN it logs at ERROR level with the traceback attached
        """
        # GIVEN
        request = MagicMock()
        request.state.request_id = "rid-2"
        request.url.path = "/boom"
        exc = RuntimeError("kaboom")

        # WHEN
        with patch("api.middleware.exception_handlers.logger") as mock_logger:
            unhandled_exception_handler(request, exc)

        # THEN
        mock_logger.error.assert_called_once()
        assert mock_logger.error.call_args[1]["exc_info"] is exc

    def test_register_adds_catch_all_handler(self):
        """
        GIVEN a FastAPI app
        WHEN register_exception_handlers runs
        THEN a handler is registered for the base Exception type
        """
        # GIVEN
        app = FastAPI()

        # WHEN
        register_exception_handlers(app)

        # THEN
        assert Exception in app.exception_handlers

    def test_catch_all_handles_unexpected_error_end_to_end(self):
        """
        GIVEN an app whose endpoint raises an unexpected error
        WHEN the endpoint is called through the full stack
        THEN the catch-all returns a 500 JSON response
        """
        # GIVEN
        app = FastAPI()
        register_exception_handlers(app)

        @app.get("/explode")
        def explode():
            raise RuntimeError("kaboom")

        live_client = TestClient(app, raise_server_exceptions=False)

        # WHEN
        response = live_client.get("/explode")

        # THEN
        assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
        assert response.json() == {"detail": "Internal server error"}

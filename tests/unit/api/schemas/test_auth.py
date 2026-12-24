"""Tests for authentication schemas and validators."""

import re

import pytest
from pydantic import ValidationError

from api.schemas.auth import (
    ChangePasswordRequest,
    DeleteAccountRequest,
    LoginResponse,
    RefreshTokenRequest,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    UpdateUserRequest,
    UserResponse,
    VerifyEmailRequest,
    validate_name_format,
    validate_password_strength,
)
from tests.unit.api.schemas.test_route_bodies_forbid_extra import request_body_models

# A request field with such a name holds a credential.
_CREDENTIAL_NAME = re.compile("password|token|secret|credential|api_key")


class TestValidatePasswordStrength:
    """Tests for validate_password_strength function."""

    def test_valid_password_accepted(self):
        """
        GIVEN a password meeting all requirements
        WHEN validate_password_strength is called
        THEN the password is returned unchanged
        """
        # GIVEN
        password = "SecurePass123!"

        # WHEN
        result = validate_password_strength(password)

        # THEN
        assert result == password

    def test_missing_uppercase_rejected(self):
        """
        GIVEN a password without uppercase letters
        WHEN validate_password_strength is called
        THEN ValueError is raised
        """
        # GIVEN
        password = "securepass123!"

        # WHEN/THEN
        with pytest.raises(ValueError, match="uppercase"):
            validate_password_strength(password)

    def test_missing_lowercase_rejected(self):
        """
        GIVEN a password without lowercase letters
        WHEN validate_password_strength is called
        THEN ValueError is raised
        """
        # GIVEN
        password = "SECUREPASS123!"

        # WHEN/THEN
        with pytest.raises(ValueError, match="lowercase"):
            validate_password_strength(password)

    def test_missing_digit_rejected(self):
        """
        GIVEN a password without digits
        WHEN validate_password_strength is called
        THEN ValueError is raised
        """
        # GIVEN
        password = "SecurePassword!"

        # WHEN/THEN
        with pytest.raises(ValueError, match="digit"):
            validate_password_strength(password)

    def test_missing_special_char_rejected(self):
        """
        GIVEN a password without special characters
        WHEN validate_password_strength is called
        THEN ValueError is raised
        """
        # GIVEN
        password = "SecurePass12345"

        # WHEN/THEN
        with pytest.raises(ValueError, match="special"):
            validate_password_strength(password)


class TestValidateNameFormat:
    """Tests for validate_name_format function."""

    def test_valid_name_accepted(self):
        """
        GIVEN a valid name with letters
        WHEN validate_name_format is called
        THEN the name is returned unchanged
        """
        # GIVEN
        name = "John"

        # WHEN
        result = validate_name_format(name)

        # THEN
        assert result == name

    def test_name_with_hyphen_accepted(self):
        """
        GIVEN a name with hyphen
        WHEN validate_name_format is called
        THEN the name is returned unchanged
        """
        # GIVEN
        name = "Mary-Jane"

        # WHEN
        result = validate_name_format(name)

        # THEN
        assert result == name

    @pytest.mark.parametrize("name", ["O'Connor", "O\u2019Connor"], ids=["straight", "u2019"])
    def test_name_with_apostrophe_accepted(self, name):
        """
        GIVEN a name with a straight or a typographic apostrophe
        WHEN validate_name_format is called
        THEN the name is returned unchanged
        """
        # WHEN
        result = validate_name_format(name)

        # THEN
        assert result == name

    def test_unicode_letters_accepted(self):
        """
        GIVEN a name with Unicode letters (Cyrillic)
        WHEN validate_name_format is called
        THEN the name is returned unchanged
        """
        # GIVEN
        name = "Иван"

        # WHEN
        result = validate_name_format(name)

        # THEN
        assert result == name

    def test_name_with_digits_rejected(self):
        """
        GIVEN a name containing digits
        WHEN validate_name_format is called
        THEN ValueError is raised
        """
        # GIVEN
        name = "John123"

        # WHEN/THEN
        with pytest.raises(ValueError, match="letters"):
            validate_name_format(name)

    def test_name_with_special_chars_rejected(self):
        """
        GIVEN a name with invalid special characters
        WHEN validate_name_format is called
        THEN ValueError is raised
        """
        # GIVEN
        name = "John@Doe"

        # WHEN/THEN
        with pytest.raises(ValueError, match="letters"):
            validate_name_format(name)

    def test_name_with_control_separator_rejected(self):
        """
        GIVEN a name holding a control separator that str.isspace() counts as whitespace
        WHEN validate_name_format is called
        THEN ValueError is raised
        """
        # GIVEN
        name = "Anna\x1cBell"

        # WHEN/THEN
        with pytest.raises(ValueError, match="letters"):
            validate_name_format(name)

    @pytest.mark.parametrize(
        "char",
        ["\x0b", "\x0c", "\r", "\x85", "\u115f", "\u1160", "\u3164", "\uffa0"],
        ids=lambda char: f"U+{ord(char):04X}",
    )
    def test_name_with_character_that_strip_invisible_changes_rejected(self, char):
        """
        GIVEN a name holding a character that passes isspace or isalpha yet that
            strip_invisible removes or changes
        WHEN validate_name_format is called
        THEN ValueError is raised
        """
        # GIVEN
        name = f"Anna{char}Bell"

        # WHEN/THEN
        with pytest.raises(ValueError, match="letters"):
            validate_name_format(name)

    def test_empty_name_rejected(self):
        """
        GIVEN an empty name
        WHEN validate_name_format is called
        THEN ValueError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValueError, match="letters"):
            validate_name_format("")


class TestRegisterRequest:
    """Tests for RegisterRequest schema."""

    def test_valid_registration_accepted(self):
        """
        GIVEN valid registration data
        WHEN RegisterRequest is created
        THEN no error is raised
        """
        # WHEN
        request = RegisterRequest(
            email="test@example.com",
            password="SecurePass123!",
            first_name="John",
            last_name="Doe",
        )

        # THEN
        assert request.email == "test@example.com"
        assert request.first_name == "John"

    def test_non_ascii_email_rejected(self):
        """
        GIVEN email with non-ASCII characters
        WHEN RegisterRequest is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="ASCII"):
            RegisterRequest(
                email="тест@example.com",
                password="SecurePass123!",
                first_name="John",
                last_name="Doe",
            )

    def test_weak_password_rejected(self):
        """
        GIVEN a weak password
        WHEN RegisterRequest is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="uppercase"):
            RegisterRequest(
                email="test@example.com",
                password="weakpassword1!",
                first_name="John",
                last_name="Doe",
            )

    def test_invalid_first_name_rejected(self):
        """
        GIVEN invalid first name with digits
        WHEN RegisterRequest is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="letters"):
            RegisterRequest(
                email="test@example.com",
                password="SecurePass123!",
                first_name="John123",
                last_name="Doe",
            )

    def test_invalid_last_name_rejected(self):
        """
        GIVEN invalid last name with special characters
        WHEN RegisterRequest is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="letters"):
            RegisterRequest(
                email="test@example.com",
                password="SecurePass123!",
                first_name="John",
                last_name="Doe@123",
            )


class TestUpdateUserRequest:
    """Tests for UpdateUserRequest schema."""

    def test_valid_update_accepted(self):
        """
        GIVEN valid update data
        WHEN UpdateUserRequest is created
        THEN no error is raised
        """
        # WHEN
        request = UpdateUserRequest(first_name="Jane", last_name="Smith")

        # THEN
        assert request.first_name == "Jane"
        assert request.last_name == "Smith"

    def test_empty_string_converted_to_none(self):
        """
        GIVEN empty string for first_name
        WHEN UpdateUserRequest is created
        THEN empty string is converted to None
        """
        # WHEN
        request = UpdateUserRequest(first_name="", last_name="Smith")

        # THEN
        assert request.first_name is None
        assert request.last_name == "Smith"

    def test_none_values_preserved(self):
        """
        GIVEN None for both fields
        WHEN UpdateUserRequest is created
        THEN None values are preserved
        """
        # WHEN
        request = UpdateUserRequest(first_name=None, last_name=None)

        # THEN
        assert request.first_name is None
        assert request.last_name is None

    def test_invalid_name_rejected(self):
        """
        GIVEN invalid name with digits
        WHEN UpdateUserRequest is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="letters"):
            UpdateUserRequest(first_name="John123")


class TestChangePasswordRequest:
    """Tests for ChangePasswordRequest schema."""

    def test_valid_password_change_accepted(self):
        """
        GIVEN valid current and new passwords
        WHEN ChangePasswordRequest is created
        THEN no error is raised
        """
        # WHEN
        request = ChangePasswordRequest(
            current_password="old_password",
            new_password="NewSecure123!",
        )

        # THEN
        assert request.current_password == "old_password"
        assert request.new_password == "NewSecure123!"

    def test_weak_new_password_rejected(self):
        """
        GIVEN weak new password
        WHEN ChangePasswordRequest is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="uppercase"):
            ChangePasswordRequest(
                current_password="old_password",
                new_password="weakpassword1!",
            )


class TestResendVerificationRequest:
    """Tests for ResendVerificationRequest schema."""

    def test_weak_password_rejected(self):
        """
        GIVEN a weak password of the right length
        WHEN ResendVerificationRequest is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="uppercase"):
            ResendVerificationRequest(email="test@example.com", password="weakpassword1!")


class TestCredentialFieldsStayOutOfRepr:
    """Credential values must never appear in a model repr.

    Anything that reprs a request model would otherwise carry live credentials: a log
    record, a debugger, or a traceback frame shipped to an error tracker. The field
    values stay reachable through attribute access, only the repr drops them.
    """

    def test_no_request_body_shows_a_credential(self):
        """
        GIVEN every field with a credential's name in any JSON request body, nested models
            included
        WHEN a model holding a value in that field is repr'd
        THEN the value is absent
        """
        # GIVEN
        credentials = {
            (model, field)
            for model in request_body_models()
            for field in model.model_fields
            if _CREDENTIAL_NAME.search(field)
        }
        assert {
            (RegisterRequest, "password"),
            (ResendVerificationRequest, "password"),
            (VerifyEmailRequest, "token"),
            (VerifyEmailRequest, "password"),
            (RefreshTokenRequest, "refresh_token"),
            (ChangePasswordRequest, "current_password"),
            (ChangePasswordRequest, "new_password"),
            (ResetPasswordRequest, "token"),
            (ResetPasswordRequest, "new_password"),
            (DeleteAccountRequest, "current_password"),
        } <= credentials

        # WHEN
        shown = sorted(
            f"{model.__name__}.{field}"
            for model, field in credentials
            if "a-live-credential" in repr(model.model_construct(**{field: "a-live-credential"}))
        )

        # THEN
        assert shown == []

    def test_register_request_hides_password(self):
        """
        GIVEN a registration request carrying a password
        WHEN the model is repr'd
        THEN the password value is absent while the email is still shown
        """
        # GIVEN
        request = RegisterRequest(
            email="user@example.com",
            password="SecurePass123!",
            first_name="Test",
            last_name="User",
        )

        # WHEN
        rendered = repr(request)

        # THEN
        assert "SecurePass123!" not in rendered
        assert "user@example.com" in rendered
        assert request.password == "SecurePass123!"

    def test_resend_verification_request_hides_password(self):
        """
        GIVEN a request for a new activation link carrying a password
        WHEN the model is repr'd
        THEN the password value is absent while the email is still shown
        """
        # GIVEN
        request = ResendVerificationRequest(email="user@example.com", password="SecurePass123!")

        # WHEN
        rendered = repr(request)

        # THEN
        assert "SecurePass123!" not in rendered
        assert "user@example.com" in rendered
        assert request.password == "SecurePass123!"

    def test_login_answer_hides_the_tokens_and_the_user(self):
        """
        GIVEN the answer to a sign-in
        WHEN the model is repr'd
        THEN neither a token nor anything of the user appears
        """
        # GIVEN
        answer = LoginResponse(
            access_token="a-live-access-token",
            refresh_token="a-live-refresh-token",
            user=UserResponse(
                id="5b0e3c2a-9d1f-4a7e-8c55-0f1d2e3a4b5c",
                email="someone@example.com",
                first_name="Ada",
                last_name="Lovelace",
                assistant_objection=False,
            ),
        )

        # WHEN
        rendered = repr(answer)

        # THEN
        assert "a-live-access-token" not in rendered
        assert "a-live-refresh-token" not in rendered
        for private in ("someone@example.com", "Ada", "Lovelace", answer.user.id):
            assert private not in rendered
        assert answer.user.email == "someone@example.com"


class TestVerifyEmailRequestLanguage:
    """The UI language the activation carries, which the example is seeded in."""

    def test_defaults_to_english(self):
        """A client that sends no language still activates."""
        # GIVEN/WHEN
        request = VerifyEmailRequest(token="t", password="p")

        # THEN
        assert request.language == "en"

    def test_accepts_czech(self):
        """cs is the other language the content is authored in."""
        # GIVEN/WHEN
        request = VerifyEmailRequest(token="t", password="p", language="cs")

        # THEN
        assert request.language == "cs"

    def test_rejects_an_unsupported_language(self):
        """An unknown code is a client bug, not something to silently accept."""
        # GIVEN/WHEN / THEN
        with pytest.raises(ValidationError):
            VerifyEmailRequest(token="t", password="p", language="de")


class TestLengthIsCheckedBeforeTheContent:
    """A value of the wrong length is refused for its length, not for what it lacks."""

    @pytest.mark.parametrize(
        ("model", "field", "value", "error"),
        [
            (RegisterRequest, "password", "abc", "string_too_short"),
            (RegisterRequest, "password", "a" * 129, "string_too_long"),
            (ChangePasswordRequest, "new_password", "abc", "string_too_short"),
            (ResetPasswordRequest, "new_password", "abc", "string_too_short"),
            (ResendVerificationRequest, "password", "abc", "string_too_short"),
            (RegisterRequest, "first_name", "", "string_too_short"),
            (RegisterRequest, "last_name", "1" * 101, "string_too_long"),
        ],
    )
    def test_the_length_error_is_the_only_one(self, model, field, value, error):
        """
        GIVEN a value that breaks both the length limit and the content rule
        WHEN the model is validated
        THEN the field reports the length error alone
        """
        with pytest.raises(ValidationError) as refused:
            model(**{field: value})

        assert [e["type"] for e in refused.value.errors() if e["loc"] == (field,)] == [error]

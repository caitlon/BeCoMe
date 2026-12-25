"""Tests for project management schemas."""

import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from api.db.models import MemberRole, Project, ProjectMember, User
from api.schemas.project import (
    MemberResponse,
    ProjectCreate,
    ProjectResponse,
    ProjectUpdate,
    ProjectWithRoleResponse,
)
from api.schemas.validators import MAX_ABS_FUZZY_VALUE

_CREATE_PROJECT_FORM = (
    Path(__file__).resolve().parents[4] / "frontend/src/components/modals/CreateProjectModal.tsx"
)


class TestProjectCreate:
    """Tests for ProjectCreate schema."""

    def test_valid_project_accepted(self):
        """
        GIVEN valid project data
        WHEN ProjectCreate is created
        THEN no error is raised
        """
        # WHEN
        project = ProjectCreate(
            name="Test Project",
            description="A description",
            scale_min=0.0,
            scale_max=100.0,
            scale_unit="%",
        )

        # THEN
        assert project.name == "Test Project"
        assert project.scale_min == 0.0
        assert project.scale_max == 100.0

    def test_html_in_name_sanitized(self):
        """
        GIVEN project name with HTML tags
        WHEN ProjectCreate is created
        THEN HTML is removed from name
        """
        # WHEN
        project = ProjectCreate(name="<script>alert('xss')</script>Project")

        # THEN
        assert project.name == "alert('xss')Project"

    def test_html_in_description_sanitized(self):
        """
        GIVEN project description with HTML tags
        WHEN ProjectCreate is created
        THEN HTML is removed from description
        """
        # WHEN
        project = ProjectCreate(
            name="Project",
            description="<b>Bold</b> text",
        )

        # THEN
        assert project.description == "Bold text"

    def test_html_in_scale_unit_sanitized(self):
        """
        GIVEN scale_unit with HTML tags
        WHEN ProjectCreate is created
        THEN HTML is removed from scale_unit
        """
        # WHEN
        project = ProjectCreate(
            name="Project",
            scale_unit="<i>%</i>",
        )

        # THEN
        assert project.scale_unit == "%"

    def test_scale_min_equals_scale_max_rejected(self):
        """
        GIVEN scale_min equals scale_max
        WHEN ProjectCreate is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="scale_min"):
            ProjectCreate(
                name="Project",
                scale_min=50.0,
                scale_max=50.0,
            )

    def test_scale_min_greater_than_scale_max_rejected(self):
        """
        GIVEN scale_min greater than scale_max
        WHEN ProjectCreate is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="scale_min"):
            ProjectCreate(
                name="Project",
                scale_min=100.0,
                scale_max=50.0,
            )

    @pytest.mark.parametrize("field", ["scale_min", "scale_max"])
    @pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
    def test_non_finite_scale_rejected(self, field, literal):
        """
        GIVEN a JSON body with a non-finite number for a scale bound
        WHEN ProjectCreate is validated
        THEN ValidationError is raised
        """
        # GIVEN
        body = f'{{"name": "Project", "{field}": {literal}}}'

        # WHEN/THEN
        with pytest.raises(ValidationError) as exc_info:
            ProjectCreate.model_validate_json(body)
        assert any(
            error["type"] == "finite_number" and error["loc"] == (field,)
            for error in exc_info.value.errors()
        )

    def test_scale_at_magnitude_ceiling_accepted(self):
        """
        GIVEN scale bounds exactly at minus and plus 1e15
        WHEN ProjectCreate is created
        THEN both bounds are accepted
        """
        # WHEN
        project = ProjectCreate(name="Project", scale_min=-1e15, scale_max=1e15)

        # THEN
        assert project.scale_min == -1e15
        assert project.scale_max == 1e15

    @pytest.mark.parametrize("field", ["scale_min", "scale_max"])
    @pytest.mark.parametrize("value", [1e15 * 1.0001, -1e15 * 1.0001, 1.7e308, -1.7e308])
    def test_scale_beyond_magnitude_ceiling_rejected(self, field, value):
        """
        GIVEN a scale bound larger than 1e15 in absolute value
        WHEN ProjectCreate is created
        THEN ValidationError is raised for that field
        """
        # GIVEN
        bounds = {"scale_min": -1.0, "scale_max": 1.0, field: value}

        # WHEN/THEN
        with pytest.raises(ValidationError) as exc_info:
            ProjectCreate(name="Project", **bounds)
        assert any(error["loc"] == (field,) for error in exc_info.value.errors())


class TestProjectUpdate:
    """Tests for ProjectUpdate schema."""

    def test_valid_partial_update(self):
        """
        GIVEN partial update data
        WHEN ProjectUpdate is created
        THEN only provided fields are set
        """
        # WHEN
        update = ProjectUpdate(name="New Name")

        # THEN
        assert update.name == "New Name"
        assert update.description is None
        assert update.scale_min is None

    def test_html_in_name_sanitized(self):
        """
        GIVEN name with HTML tags
        WHEN ProjectUpdate is created
        THEN HTML is removed
        """
        # WHEN
        update = ProjectUpdate(name="<b>Name</b>")

        # THEN
        assert update.name == "Name"

    def test_html_in_description_sanitized(self):
        """
        GIVEN description with HTML tags
        WHEN ProjectUpdate is created
        THEN HTML is removed
        """
        # WHEN
        update = ProjectUpdate(description="<script>bad</script>Good")

        # THEN
        assert update.description == "badGood"

    def test_none_values_preserved(self):
        """
        GIVEN None values for all fields
        WHEN ProjectUpdate is created
        THEN all fields remain None
        """
        # WHEN
        update = ProjectUpdate()

        # THEN
        assert update.name is None
        assert update.description is None
        assert update.scale_min is None
        assert update.scale_max is None
        assert update.scale_unit is None

    @pytest.mark.parametrize("field", ["scale_min", "scale_max"])
    @pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
    def test_non_finite_scale_rejected(self, field, literal):
        """
        GIVEN a JSON body with a non-finite number for a scale bound
        WHEN ProjectUpdate is validated
        THEN ValidationError is raised
        """
        # GIVEN
        body = f'{{"{field}": {literal}}}'

        # WHEN/THEN
        with pytest.raises(ValidationError) as exc_info:
            ProjectUpdate.model_validate_json(body)
        assert any(
            error["type"] == "finite_number" and error["loc"] == (field,)
            for error in exc_info.value.errors()
        )

    @pytest.mark.parametrize("field", ["scale_min", "scale_max"])
    @pytest.mark.parametrize("value", [-1e15, 1e15])
    def test_scale_at_magnitude_ceiling_accepted(self, field, value):
        """
        GIVEN a scale bound exactly at plus or minus 1e15
        WHEN ProjectUpdate is created
        THEN the bound is accepted
        """
        # WHEN
        update = ProjectUpdate(**{field: value})

        # THEN
        assert getattr(update, field) == value

    @pytest.mark.parametrize("field", ["scale_min", "scale_max"])
    @pytest.mark.parametrize("value", [1e15 * 1.0001, -1e15 * 1.0001, 1.7e308, -1.7e308])
    def test_scale_beyond_magnitude_ceiling_rejected(self, field, value):
        """
        GIVEN a scale bound larger than 1e15 in absolute value
        WHEN ProjectUpdate is created
        THEN ValidationError is raised for that field
        """
        # WHEN/THEN
        with pytest.raises(ValidationError) as exc_info:
            ProjectUpdate(**{field: value})
        assert any(error["loc"] == (field,) for error in exc_info.value.errors())


# A bidirectional override, a zero-width space and a soft hyphen: they draw nothing.
INVISIBLE_CHARS = pytest.mark.parametrize("invisible", ["\u202e", "\u200b", "\u00ad"])


class TestProjectInvisibleCharacters:
    """Characters that render as nothing are removed from stored project text."""

    @INVISIBLE_CHARS
    def test_create_removes_them_from_every_text_field(self, invisible):
        """
        GIVEN name, description and scale unit holding an invisible character
        WHEN ProjectCreate is created
        THEN the character is gone and the line break and tab of the description stay
        """
        # WHEN
        project = ProjectCreate(
            name=f"Pro{invisible}ject",
            description=f"one{invisible}\n\ttwo",
            scale_unit=f"%{invisible}",
        )

        # THEN
        assert project.name == "Project"
        assert project.description == "one\n\ttwo"
        assert project.scale_unit == "%"

    @INVISIBLE_CHARS
    def test_update_removes_them_from_every_text_field(self, invisible):
        """
        GIVEN name, description and scale unit holding an invisible character
        WHEN ProjectUpdate is created
        THEN the character is gone and the line break and tab of the description stay
        """
        # WHEN
        update = ProjectUpdate(
            name=f"Pro{invisible}ject",
            description=f"one{invisible}\n\ttwo",
            scale_unit=f"%{invisible}",
        )

        # THEN
        assert update.name == "Project"
        assert update.description == "one\n\ttwo"
        assert update.scale_unit == "%"

    @INVISIBLE_CHARS
    def test_create_refuses_a_name_of_only_invisible_characters(self, invisible):
        """
        GIVEN a name made only of invisible characters
        WHEN ProjectCreate is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="Name must not be empty"):
            ProjectCreate(name=invisible * 3)

    @INVISIBLE_CHARS
    def test_update_refuses_a_name_of_only_invisible_characters(self, invisible):
        """
        GIVEN a name made only of invisible characters
        WHEN ProjectUpdate is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="Name must not be empty"):
            ProjectUpdate(name=f" {invisible} ")

    @pytest.mark.parametrize("name", ["<b></b>", "   "])
    def test_create_refuses_a_name_that_sanitizes_to_nothing(self, name):
        """
        GIVEN a name of empty HTML tags or of spaces only
        WHEN ProjectCreate is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="Name must not be empty"):
            ProjectCreate(name=name)

    @pytest.mark.parametrize("name", ["<b></b>", "   "])
    def test_update_refuses_a_name_that_sanitizes_to_nothing(self, name):
        """
        GIVEN a name of empty HTML tags or of spaces only
        WHEN ProjectUpdate is created
        THEN ValidationError is raised
        """
        # WHEN/THEN
        with pytest.raises(ValidationError, match="Name must not be empty"):
            ProjectUpdate(name=name)

    def test_update_without_a_name_still_passes(self):
        """
        GIVEN an update that leaves the name out
        WHEN ProjectUpdate is created
        THEN the name stays None
        """
        # WHEN
        update = ProjectUpdate(description="Only this")

        # THEN
        assert update.name is None

    def test_create_keeps_the_scale_unit_empty(self):
        """
        GIVEN a scale unit made only of an invisible character
        WHEN ProjectCreate is created
        THEN the unit is the empty string and nothing is refused
        """
        # WHEN
        project = ProjectCreate(name="Project", scale_unit="\u200b")

        # THEN
        assert project.scale_unit == ""


class TestProjectResponseFromModel:
    """Tests for ProjectResponse.from_model method."""

    def test_creates_response_from_model(self):
        """
        GIVEN a Project model and member count
        WHEN from_model is called
        THEN ProjectResponse is created with correct values
        """
        # GIVEN
        project_id = uuid4()
        admin_id = uuid4()
        created_at = datetime.now(UTC)
        project = Project(
            id=project_id,
            name="Test Project",
            description="Description",
            scale_min=0.0,
            scale_max=100.0,
            scale_unit="%",
            admin_id=admin_id,
            created_at=created_at,
        )

        # WHEN
        response = ProjectResponse.from_model(project, member_count=5)

        # THEN
        assert response.id == str(project_id)
        assert response.name == "Test Project"
        assert response.description == "Description"
        assert response.scale_min == 0.0
        assert response.scale_max == 100.0
        assert response.scale_unit == "%"
        assert response.admin_id == str(admin_id)
        assert response.created_at == created_at
        assert response.member_count == 5


class TestProjectWithRoleResponseFromModel:
    """Tests for ProjectWithRoleResponse.from_model_with_role method."""

    def test_creates_response_with_role(self):
        """
        GIVEN a Project model, member count, and role
        WHEN from_model_with_role is called
        THEN ProjectWithRoleResponse is created with correct values
        """
        # GIVEN
        project_id = uuid4()
        admin_id = uuid4()
        created_at = datetime.now(UTC)
        project = Project(
            id=project_id,
            name="Test Project",
            description=None,
            scale_min=1.0,
            scale_max=10.0,
            scale_unit="points",
            admin_id=admin_id,
            created_at=created_at,
        )

        # WHEN
        response = ProjectWithRoleResponse.from_model_with_role(
            project, member_count=3, role="admin"
        )

        # THEN
        assert response.id == str(project_id)
        assert response.name == "Test Project"
        assert response.description is None
        assert response.scale_min == 1.0
        assert response.scale_max == 10.0
        assert response.scale_unit == "points"
        assert response.admin_id == str(admin_id)
        assert response.member_count == 3
        assert response.role == "admin"


class TestMemberResponseFromModel:
    """Tests for MemberResponse.from_model method."""

    def test_creates_response_from_models(self):
        """
        GIVEN ProjectMember and User models
        WHEN from_model is called
        THEN MemberResponse is created with correct values
        """
        # GIVEN
        user_id = uuid4()
        joined_at = datetime.now(UTC)

        user = User(
            id=user_id,
            email="expert@example.com",
            hashed_password="hash",
            first_name="Jane",
            last_name="Doe",
        )
        member = ProjectMember(
            id=uuid4(),
            project_id=uuid4(),
            user_id=user_id,
            role=MemberRole.EXPERT,
            joined_at=joined_at,
        )

        # WHEN
        response = MemberResponse.from_model(member, user, show_email=True)

        # THEN
        assert response.user_id == str(user_id)
        assert response.email == "expert@example.com"
        assert response.first_name == "Jane"
        assert response.last_name == "Doe"
        assert response.photo_url is None
        assert response.role == "expert"
        assert response.joined_at == joined_at

    def test_hides_email_when_not_shown(self):
        """
        GIVEN ProjectMember and User models
        WHEN from_model is called with show_email False
        THEN email is None and the rest of the row is unchanged
        """
        # GIVEN
        user_id = uuid4()
        user = User(
            id=user_id,
            email="expert@example.com",
            hashed_password="hash",
            first_name="Jane",
            last_name="Doe",
        )
        member = ProjectMember(
            id=uuid4(),
            project_id=uuid4(),
            user_id=user_id,
            role=MemberRole.EXPERT,
            joined_at=datetime.now(UTC),
        )

        # WHEN
        response = MemberResponse.from_model(member, user, show_email=False)

        # THEN
        assert response.email is None
        assert response.model_dump()["email"] is None
        assert response.first_name == "Jane"
        assert response.user_id == str(user_id)

    def test_builds_photo_proxy_url(self):
        """
        GIVEN a user with a stored photo key
        WHEN from_model is called
        THEN photo_url is the public photo proxy URL for that user
        """
        # GIVEN
        user_id = uuid4()
        user = User(
            id=user_id,
            email="expert@example.com",
            hashed_password="hash",
            first_name="Jane",
            last_name="Doe",
            photo_url="profiles/jane/abc123def456.jpg",
        )
        member = ProjectMember(
            id=uuid4(),
            project_id=uuid4(),
            user_id=user_id,
            role=MemberRole.EXPERT,
            joined_at=datetime.now(UTC),
        )

        # WHEN
        response = MemberResponse.from_model(member, user, show_email=True)

        # THEN
        assert response.photo_url is not None
        assert response.photo_url.endswith(f"/api/v1/users/{user_id}/photo?v=abc123def456")

    def test_handles_none_last_name(self):
        """
        GIVEN User with None last_name
        WHEN from_model is called
        THEN MemberResponse has None last_name
        """
        # GIVEN
        user_id = uuid4()
        user = User(
            id=user_id,
            email="expert@example.com",
            hashed_password="hash",
            first_name="Jane",
            last_name=None,
        )
        member = ProjectMember(
            id=uuid4(),
            project_id=uuid4(),
            user_id=user_id,
            role=MemberRole.ADMIN,
            joined_at=datetime.now(UTC),
        )

        # WHEN
        response = MemberResponse.from_model(member, user, show_email=True)

        # THEN
        assert response.last_name is None
        assert response.role == "admin"


class TestProjectResponseIsExample:
    """The flag the UI reads to badge and explain a seeded project."""

    def test_carries_the_flag_from_the_model(self):
        """A seeded project is marked in the response."""
        # GIVEN
        project = Project(name="Example", admin_id=uuid4(), is_example=True)

        # WHEN
        response = ProjectResponse.from_model(project, member_count=14)

        # THEN
        assert response.is_example is True

    def test_ordinary_project_is_not_marked(self):
        """A project the user created carries a false flag, not a missing one."""
        # GIVEN
        project = Project(name="Real work", admin_id=uuid4())

        # WHEN
        response = ProjectResponse.from_model(project, member_count=1)

        # THEN
        assert response.is_example is False


class TestProjectWithRoleResponseIsExample:
    """list_projects and get_project build responses through from_model_with_role,
    not through ProjectResponse.from_model, so the flag needs to be verified on
    that path too or a seeded project would silently report is_example=False to
    the two pages this feature is meant to change.
    """

    def test_carries_the_flag_from_the_model(self):
        """A seeded project stays marked once a role is attached."""
        # GIVEN
        project = Project(name="Example", admin_id=uuid4(), is_example=True)

        # WHEN
        response = ProjectWithRoleResponse.from_model_with_role(
            project, member_count=14, role="admin"
        )

        # THEN
        assert response.is_example is True

    def test_ordinary_project_is_not_marked(self):
        """A project the user created carries a false flag, not a missing one."""
        # GIVEN
        project = Project(name="Real work", admin_id=uuid4())

        # WHEN
        response = ProjectWithRoleResponse.from_model_with_role(
            project, member_count=1, role="expert"
        )

        # THEN
        assert response.is_example is False


def test_the_web_form_refuses_the_same_scale_bounds_as_the_api():
    """
    GIVEN the web form refuses a scale bound before the API does
    WHEN its limit is read from its TypeScript source
    THEN it is the limit of the API
    """
    source = _CREATE_PROJECT_FORM.read_text(encoding="utf-8")

    declared = re.findall(r"^export const SCALE_BOUND_MAX = ([\d.e+]+);$", source, re.MULTILINE)

    assert len(declared) == 1
    assert float(declared[0]) == MAX_ABS_FUZZY_VALUE

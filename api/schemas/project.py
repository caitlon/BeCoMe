"""Project management schemas."""

from typing import TYPE_CHECKING, Any, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from api.pagination import ListCursor
from api.schemas.validators import MAX_ABS_FUZZY_VALUE
from api.utils.photo_links import build_photo_url
from api.utils.sanitization import sanitize_text, sanitize_text_or_none

if TYPE_CHECKING:
    from api.db.models import Project, ProjectMember, User


# Field caps.
PROJECT_NAME_MAX = 255
PROJECT_DESCRIPTION_MAX = 2000
PROJECT_SCALE_UNIT_MAX = 50


def _require_visible_name(name: str) -> str:
    """Refuse a name that is empty or only whitespace once sanitized.

    :param name: Sanitized project name
    :return: The name unchanged
    :raises ValueError: If nothing but whitespace is left
    """
    if not name.strip():
        msg = "Name must not be empty after sanitization"
        raise ValueError(msg)
    return name


class ProjectCreate(BaseModel):
    """Request to create a new project."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=PROJECT_NAME_MAX, description="Project name")
    description: str | None = Field(
        None, max_length=PROJECT_DESCRIPTION_MAX, description="Project description"
    )
    scale_min: float = Field(
        default=0.0,
        allow_inf_nan=False,
        ge=-MAX_ABS_FUZZY_VALUE,
        le=MAX_ABS_FUZZY_VALUE,
        description="Minimum scale value",
    )
    scale_max: float = Field(
        default=100.0,
        allow_inf_nan=False,
        ge=-MAX_ABS_FUZZY_VALUE,
        le=MAX_ABS_FUZZY_VALUE,
        description="Maximum scale value",
    )
    scale_unit: str = Field(
        default="",
        max_length=PROJECT_SCALE_UNIT_MAX,
        description="Scale unit (e.g., '%', 'points')",
    )

    @field_validator("name", mode="after")
    @classmethod
    def sanitize_name(cls, v: str) -> str:
        """Remove HTML and invisible characters from the name, which must keep some text.

        :param v: Name as parsed from the request
        :return: The name with markup and invisible characters removed
        :raises ValueError: If nothing but whitespace is left after sanitizing
        """
        return _require_visible_name(sanitize_text(v))

    @field_validator("scale_unit", mode="after")
    @classmethod
    def sanitize_scale_unit(cls, v: str) -> str:
        """Remove HTML and invisible characters from the scale unit.

        :param v: Scale unit as parsed from the request
        :return: The scale unit with markup and invisible characters removed
        """
        return sanitize_text(v)

    @field_validator("description", mode="after")
    @classmethod
    def sanitize_optional_text(cls, v: str | None) -> str | None:
        """Remove HTML and invisible characters from optional text fields."""
        return sanitize_text_or_none(v)

    @model_validator(mode="after")
    def validate_scale(self) -> Self:
        """Validate scale_min < scale_max."""
        if self.scale_min >= self.scale_max:
            msg = f"scale_min ({self.scale_min}) must be less than scale_max ({self.scale_max})"
            raise ValueError(msg)
        return self


# Every project column except `description` is NOT NULL. The `| None` on the fields below
# means "absent", which is what a partial update needs, and Pydantic cannot tell that apart
# from an explicit null by type alone. Sending one used to set the attribute to None and
# come back as an unhandled 500 from the database, or as a TypeError from the scale range
# check before the database was even reached.
_NON_NULLABLE_FIELDS = ("name", "scale_min", "scale_max", "scale_unit")


class ProjectUpdate(BaseModel):
    """Request to update a project (partial update)."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, min_length=1, max_length=PROJECT_NAME_MAX)
    description: str | None = Field(None, max_length=PROJECT_DESCRIPTION_MAX)
    scale_min: float | None = Field(
        None, allow_inf_nan=False, ge=-MAX_ABS_FUZZY_VALUE, le=MAX_ABS_FUZZY_VALUE
    )
    scale_max: float | None = Field(
        None, allow_inf_nan=False, ge=-MAX_ABS_FUZZY_VALUE, le=MAX_ABS_FUZZY_VALUE
    )
    scale_unit: str | None = Field(None, max_length=PROJECT_SCALE_UNIT_MAX)

    @model_validator(mode="before")
    @classmethod
    def reject_explicit_nulls(cls, data: Any) -> Any:
        """Refuse an explicit null for a column that cannot hold one.

        Runs before parsing, on the raw payload, because that is the only place where a
        key sent as null is still distinguishable from a key left out.

        :param data: Raw request payload
        :return: The payload unchanged when it carries no forbidden null
        :raises ValueError: If a non-nullable field was sent explicitly as null
        """
        if isinstance(data, dict):
            nulled = [name for name in _NON_NULLABLE_FIELDS if data.get(name, "") is None]
            if nulled:
                joined = ", ".join(nulled)
                raise ValueError(f"cannot be null: {joined}")
        return data

    @field_validator("name", mode="after")
    @classmethod
    def sanitize_name(cls, v: str | None) -> str | None:
        """Remove HTML and invisible characters from the name, which must keep some text.

        :param v: Name as parsed from the request; an absent field skips this validator and
            an explicit null is refused by ``reject_explicit_nulls``
        :return: The sanitized name
        :raises ValueError: If nothing but whitespace is left after sanitizing
        """
        sanitized = sanitize_text_or_none(v)
        return None if sanitized is None else _require_visible_name(sanitized)

    @field_validator("description", "scale_unit", mode="after")
    @classmethod
    def sanitize_text_fields(cls, v: str | None) -> str | None:
        """Remove HTML and invisible characters from text fields."""
        return sanitize_text_or_none(v)


class TransferOwnershipRequest(BaseModel):
    """Request to transfer project ownership to another project member."""

    model_config = ConfigDict(extra="forbid")

    new_admin_id: UUID = Field(..., description="User ID of the member to promote to admin")


class ProjectResponse(BaseModel):
    """Project details response."""

    id: str
    name: str
    description: str | None = None
    scale_min: float
    scale_max: float
    scale_unit: str
    admin_id: str
    created_at: AwareDatetime
    member_count: int
    is_example: bool = False

    @classmethod
    def from_model(cls, project: "Project", member_count: int) -> "ProjectResponse":
        """Create response from database model.

        :param project: Project database model
        :param member_count: Number of project members
        :return: ProjectResponse instance
        """
        return cls(
            id=str(project.id),
            name=project.name,
            description=project.description,
            scale_min=project.scale_min,
            scale_max=project.scale_max,
            scale_unit=project.scale_unit,
            admin_id=str(project.admin_id),
            created_at=project.created_at,
            member_count=member_count,
            is_example=project.is_example,
        )


class ProjectWithRoleResponse(ProjectResponse):
    """Project details with user's role."""

    role: str

    @classmethod
    def from_model_with_role(
        cls, project: "Project", member_count: int, role: str
    ) -> "ProjectWithRoleResponse":
        """Create response from database model with role.

        Delegates every field but ``role`` to :meth:`ProjectResponse.from_model`, so
        a field added there only ever needs adding once. Before that delegation, ``is_example``
        had to be added here too, and was briefly dead code in the response that actually
        renders it, until that was caught.

        :param project: Project database model
        :param member_count: Number of project members
        :param role: User's role in the project (admin/expert)
        :return: ProjectWithRoleResponse instance
        """
        base = ProjectResponse.from_model(project, member_count)
        return cls(**base.model_dump(), role=role)


class ProjectListItem(ProjectWithRoleResponse):
    """One row of the project list, which also names its own place in that list."""

    cursor: str

    @classmethod
    def from_list_row(cls, project: "Project", member_count: int, role: str) -> "ProjectListItem":
        """Create a list row from database model with role.

        :param project: Project database model
        :param member_count: Number of project members
        :param role: User's role in the project (admin/expert)
        :return: ProjectListItem instance
        """
        base = ProjectWithRoleResponse.from_model_with_role(project, member_count, role)
        cursor = ListCursor(project.created_at, project.id).encode()
        return cls(**base.model_dump(), cursor=cursor)


class MemberResponse(BaseModel):
    """Project member details."""

    user_id: str
    email: str | None
    first_name: str
    last_name: str | None = None
    photo_url: str | None = None
    role: str
    joined_at: AwareDatetime

    @classmethod
    def from_model(
        cls, member: "ProjectMember", user: "User", *, show_email: bool
    ) -> "MemberResponse":
        """Create response from database models.

        :param member: ProjectMember database model
        :param user: User database model
        :param show_email: Whether the viewer may see the address (project admin or the member)
        :return: MemberResponse instance, with ``email`` null when hidden
        """
        return cls(
            user_id=str(user.id),
            email=user.email if show_email else None,
            first_name=user.first_name,
            last_name=user.last_name,
            photo_url=build_photo_url(user.id, user.photo_url),
            role=member.role.value,
            joined_at=member.joined_at,
        )

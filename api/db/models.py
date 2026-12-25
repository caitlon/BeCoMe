"""SQLModel table definitions for BeCoMe database."""

import enum
from datetime import datetime
from typing import Optional
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint, text
from sqlmodel import Field, Relationship, SQLModel

from api.db.utils import utc_now

_USERS_FK = "users.id"
_PROJECTS_FK = "projects.id"
_CASCADE_ALL_DELETE_ORPHAN = "all, delete-orphan"


class MemberRole(enum.StrEnum):
    """Role of a member within a project."""

    ADMIN = "admin"
    EXPERT = "expert"


class User(SQLModel, table=True):
    """User account in the system."""

    __tablename__ = "users"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    email: str = Field(index=True, unique=True, max_length=255)
    hashed_password: str = Field(max_length=255)
    first_name: str = Field(max_length=100)
    last_name: str = Field(max_length=100)
    # Storage object key for the profile photo, served through the photo proxy
    # endpoint; None when unset. The public URL is built at serialization time.
    photo_url: str | None = Field(default=None, max_length=500)
    created_at: datetime = Field(default_factory=utc_now)
    # NULL means the address is unverified. The email verification flow sets it, and
    # from the release that wires that flow up the login route refuses to authenticate
    # an account still carrying NULL. The column ships one release ahead of that and
    # sits inert until then, so it is read by nothing in between.
    email_verified_at: datetime | None = Field(default=None)
    # Service accounts that hold the opinions in every seeded example project. They
    # are excluded from every lookup that resolves an email address, so nobody can
    # invite one into a real project or claim one through registration.
    is_demo: bool = Field(default=False)
    # GDPR Art. 21 objection to the assistant reading this user's opinions on behalf
    # of other project members. One flag for every project; the user's own assistant
    # still sees their own rows.
    assistant_objection: bool = Field(default=False)

    owned_projects: list["Project"] = Relationship(
        back_populates="admin",
        sa_relationship_kwargs={"passive_deletes": True},
    )
    memberships: list["ProjectMember"] = Relationship(
        back_populates="user",
        sa_relationship_kwargs={"passive_deletes": True},
    )
    opinions: list["ExpertOpinion"] = Relationship(
        back_populates="user",
        sa_relationship_kwargs={"passive_deletes": True},
    )
    reset_tokens: list["PasswordResetToken"] = Relationship(
        back_populates="user",
        sa_relationship_kwargs={"passive_deletes": True},
    )
    verification_tokens: list["EmailVerificationToken"] = Relationship(
        back_populates="user",
        sa_relationship_kwargs={"passive_deletes": True},
    )


class Project(SQLModel, table=True):
    """A project for group decision-making.

    ``admin_id`` is the project's one ADMIN member: the database requires a matching ADMIN
    row in ``project_members`` at commit, so create a project together with its membership
    and change owners only through ``ProjectService.transfer_ownership``.
    """

    __tablename__ = "projects"
    # The bounds CHECK also refuses NaN and both infinities: PostgreSQL orders NaN above every
    # number, so it fails the upper test, and the infinities fall outside the range. The literal
    # matches the migration and the API's MAX_ABS_FUZZY_VALUE, and a test pins that constant.
    __table_args__ = (
        CheckConstraint("scale_min < scale_max", name="ck_projects_scale_order"),
        CheckConstraint(
            "scale_min >= -1e15 AND scale_min <= 1e15 AND scale_max >= -1e15 AND scale_max <= 1e15",
            name="ck_projects_scale_bounds",
        ),
        CheckConstraint("admin_role = 'ADMIN'", name="ck_projects_admin_role_is_admin"),
        # Deferred, so a transfer can demote the old admin and promote the new one inside one
        # transaction; it is checked at commit. use_alter keeps it out of the table creation
        # order, since project_members already points back at projects.
        ForeignKeyConstraint(
            ["id", "admin_id", "admin_role"],
            ["project_members.project_id", "project_members.user_id", "project_members.role"],
            name="fk_projects_admin_membership",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    name: str = Field(max_length=255)
    description: str | None = Field(default=None)
    # RESTRICT (not CASCADE): deleting a user who still admins a project is blocked
    # at the DB level, so account erasure cannot silently wipe other experts' work.
    # The API rejects such deletes with 409 first (see delete_current_user); this is
    # the defense-in-depth backstop. Ownership transfer keeps admin_id in sync.
    admin_id: UUID = Field(foreign_key=_USERS_FK, index=True, ondelete="RESTRICT")
    # Always ADMIN: the CHECK pins it, and the composite foreign key to project_members
    # (id, admin_id, admin_role) then requires admin_id to hold that project's ADMIN
    # membership. The column exists only to carry that tie, so the API never exposes it.
    admin_role: MemberRole = Field(
        default=MemberRole.ADMIN,
        sa_column_kwargs={"server_default": "ADMIN"},
    )
    scale_min: float = Field(default=0.0)
    scale_max: float = Field(default=100.0)
    scale_unit: str = Field(default="", max_length=50)
    # Seeded into an account on activation. Drives the badge and the banner in the UI;
    # in every other respect the project behaves like one the user created.
    is_example: bool = Field(default=False)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(
        default_factory=utc_now,
        sa_column_kwargs={"onupdate": utc_now},
    )

    admin: User = Relationship(back_populates="owned_projects")
    members: list["ProjectMember"] = Relationship(
        back_populates="project",
        sa_relationship_kwargs={
            "cascade": _CASCADE_ALL_DELETE_ORPHAN,
            # The composite admin foreign key is a second path between the two tables.
            "foreign_keys": "[ProjectMember.project_id]",
        },
    )
    invitations: list["Invitation"] = Relationship(
        back_populates="project",
        sa_relationship_kwargs={"cascade": _CASCADE_ALL_DELETE_ORPHAN},
    )
    opinions: list["ExpertOpinion"] = Relationship(
        back_populates="project",
        sa_relationship_kwargs={"cascade": _CASCADE_ALL_DELETE_ORPHAN},
    )
    result: Optional["CalculationResult"] = Relationship(
        back_populates="project",
        sa_relationship_kwargs={"uselist": False, "cascade": _CASCADE_ALL_DELETE_ORPHAN},
    )


class ProjectMember(SQLModel, table=True):
    """Many-to-many relationship between users and projects with roles.

    One user can be a member of a project only once (unique constraint), and a project has
    exactly one ADMIN member, the user in ``projects.admin_id``. The partial unique index
    allows at most one ADMIN row per project, and the deferred composite foreign key on
    ``projects`` requires that row to exist and to belong to ``admin_id``. The unique
    constraint over (project_id, user_id, role) is that foreign key's target.
    """

    __tablename__ = "project_members"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id"),
        UniqueConstraint(
            "project_id", "user_id", "role", name="uq_project_members_project_user_role"
        ),
        Index(
            "uq_project_members_one_admin",
            "project_id",
            unique=True,
            postgresql_where=text("role = 'ADMIN'"),
            sqlite_where=text("role = 'ADMIN'"),
        ),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    project_id: UUID = Field(foreign_key=_PROJECTS_FK, index=True, ondelete="CASCADE")
    user_id: UUID = Field(foreign_key=_USERS_FK, index=True, ondelete="CASCADE")
    role: MemberRole = Field(default=MemberRole.EXPERT)
    joined_at: datetime = Field(default_factory=utc_now)

    project: Project = Relationship(
        back_populates="members",
        sa_relationship_kwargs={"foreign_keys": "[ProjectMember.project_id]"},
    )
    user: User = Relationship(back_populates="memberships")


class Invitation(SQLModel, table=True):
    """Invitation to join a project as an expert.

    Email-based invitations: invitee_id specifies who the invitation is for.
    """

    __tablename__ = "invitations"
    __table_args__ = (UniqueConstraint("project_id", "invitee_id"),)

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    project_id: UUID = Field(foreign_key=_PROJECTS_FK, index=True, ondelete="CASCADE")
    invitee_id: UUID = Field(foreign_key=_USERS_FK, index=True, ondelete="CASCADE")
    inviter_id: UUID = Field(foreign_key=_USERS_FK, index=True, ondelete="CASCADE")
    created_at: datetime = Field(default_factory=utc_now)

    project: Project = Relationship(back_populates="invitations")
    invitee: "User" = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[Invitation.invitee_id]"}
    )
    inviter: "User" = Relationship(
        sa_relationship_kwargs={"foreign_keys": "[Invitation.inviter_id]"}
    )


class ExpertOpinion(SQLModel, table=True):
    """Expert opinion expressed as a fuzzy triangular number.

    One expert can have only one opinion per project (unique constraint).
    """

    __tablename__ = "expert_opinions"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id"),
        CheckConstraint(
            "lower_bound <= peak AND peak <= upper_bound",
            name="ck_expert_opinions_fuzzy_order",
        ),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    project_id: UUID = Field(foreign_key=_PROJECTS_FK, index=True, ondelete="CASCADE")
    user_id: UUID = Field(foreign_key=_USERS_FK, index=True, ondelete="CASCADE")
    position: str = Field(max_length=255)
    lower_bound: float
    peak: float
    upper_bound: float
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(
        default_factory=utc_now,
        sa_column_kwargs={"onupdate": utc_now},
    )

    project: Project = Relationship(back_populates="opinions")
    user: User = Relationship(back_populates="opinions")


class PasswordResetToken(SQLModel, table=True):
    """Token for password reset via email.

    Only the SHA-256 hash of the reset token is stored, never the raw value. The
    reset flow is expected to generate a high-entropy token (for example via
    ``secrets.token_urlsafe``), email the RAW token to the user, and persist only
    ``hashlib.sha256(raw.encode()).hexdigest()`` in ``token_hash``. Validation
    re-hashes the incoming token and looks it up by ``token_hash``, so a database
    leak never exposes a usable token. (The reset flow is implemented in
    ``PasswordResetService``.)
    """

    __tablename__ = "password_reset_tokens"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    user_id: UUID = Field(foreign_key=_USERS_FK, index=True, ondelete="CASCADE")
    # SHA-256 hex digest of the raw token (exactly 64 chars); the raw token is never stored.
    token_hash: str = Field(unique=True, index=True, min_length=64, max_length=64)
    created_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime
    used_at: datetime | None = Field(default=None)

    user: User = Relationship(back_populates="reset_tokens")


class EmailVerificationToken(SQLModel, table=True):
    """Token for verifying a user's email address after registration.

    Only the SHA-256 hash of the verification token is stored, never the raw
    value, mirroring ``PasswordResetToken``: a high-entropy token (for example
    via ``secrets.token_urlsafe``) is emailed to the user as the activation
    link, and only ``hashlib.sha256(raw.encode()).hexdigest()`` is persisted in
    ``token_hash``. Validation re-hashes the incoming token and looks it up by
    ``token_hash``, so a database leak never hands out a usable activation link.

    Every token carries the credentials of the submission that minted it, and they are
    written to the account only when this token is redeemed. Binding them to the token
    rather than to the account is what keeps one submission from deciding what another
    submission's activation link opens. Redeeming also requires the password the token
    carries, so a link that reaches the wrong inbox cannot be followed to completion.
    """

    __tablename__ = "email_verification_tokens"

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    user_id: UUID = Field(foreign_key=_USERS_FK, index=True, ondelete="CASCADE")
    # SHA-256 hex digest of the raw token (exactly 64 chars); the raw token is never stored.
    token_hash: str = Field(unique=True, index=True, min_length=64, max_length=64)
    # The submission this link was minted for, applied to the account on redemption and
    # proved by the password posted with the token. Never null: a link nobody has to
    # authenticate against is a link a stranger's submission can ride.
    hashed_password: str = Field(max_length=255)
    first_name: str = Field(max_length=100)
    last_name: str = Field(max_length=100)
    created_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime
    used_at: datetime | None = Field(default=None)

    user: User = Relationship(back_populates="verification_tokens")


class CalculationResult(SQLModel, table=True):
    """Cached BeCoMe calculation result for a project."""

    __tablename__ = "calculation_results"
    __table_args__ = (
        CheckConstraint(
            "best_compromise_lower <= best_compromise_peak "
            "AND best_compromise_peak <= best_compromise_upper",
            name="ck_calculation_results_best_compromise_order",
        ),
        CheckConstraint(
            "arithmetic_mean_lower <= arithmetic_mean_peak "
            "AND arithmetic_mean_peak <= arithmetic_mean_upper",
            name="ck_calculation_results_arithmetic_mean_order",
        ),
        CheckConstraint(
            "median_lower <= median_peak AND median_peak <= median_upper",
            name="ck_calculation_results_median_order",
        ),
        CheckConstraint("num_experts > 0", name="ck_calculation_results_num_experts_positive"),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    project_id: UUID = Field(foreign_key=_PROJECTS_FK, unique=True, index=True, ondelete="CASCADE")
    best_compromise_lower: float
    best_compromise_peak: float
    best_compromise_upper: float
    arithmetic_mean_lower: float
    arithmetic_mean_peak: float
    arithmetic_mean_upper: float
    median_lower: float
    median_peak: float
    median_upper: float
    max_error: float
    num_experts: int
    calculated_at: datetime = Field(default_factory=utc_now)

    project: Project = Relationship(back_populates="result")

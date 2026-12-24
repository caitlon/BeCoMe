"""Internal Data Transfer Objects for service layer.

These dataclasses replace raw tuples returned by services,
following the Interface Segregation Principle (ISP): clients
work with well-defined types instead of anonymous tuples.
"""

from dataclasses import dataclass

from api.db.models import (
    ExpertOpinion,
    MemberRole,
    Project,
    ProjectMember,
    User,
)


@dataclass(frozen=True)
class ProjectWithMemberCountAndRole:
    """Project with member count and user's role.

    Used for listing projects with role information.
    Note: role is stored as MemberRole enum from SQLModel query.
    """

    project: Project
    member_count: int
    role: MemberRole


@dataclass(frozen=True)
class MemberWithUser:
    """Project membership with user details.

    Replaces tuple[ProjectMember, User] for better type safety.
    """

    membership: ProjectMember
    user: User


@dataclass(frozen=True)
class OpinionWithUser:
    """Expert opinion with user details.

    Replaces tuple[ExpertOpinion, User] for better type safety.
    """

    opinion: ExpertOpinion
    user: User


@dataclass(frozen=True)
class UpsertResult:
    """Result of upsert operation with creation flag.

    Replaces tuple[ExpertOpinion, bool] for better type safety.
    """

    opinion: ExpertOpinion
    is_new: bool

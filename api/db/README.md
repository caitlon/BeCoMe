# Database layer

SQLModel-based database layer for BeCoMe API.

## Contents

- [Tables](#tables)
- [Entity relationships](#entity-relationships)
- [Usage](#usage)
    - [Creating tables](#creating-tables)
    - [Session dependency](#session-dependency)
    - [Model examples](#model-examples)
- [Configuration](#configuration)
- [File structure](#file-structure)

## Tables

| Table | Description |
|-------|-------------|
| `users` | User accounts with authentication data |
| `projects` | Decision-making projects with scale configuration. `admin_id` is the project's one ADMIN member: a deferred composite foreign key on `(id, admin_id, admin_role)` ties it to `project_members`, and `admin_role` is always `ADMIN` |
| `project_members` | Many-to-many: users ↔ projects with roles. At most one `ADMIN` row per project (partial unique index `uq_project_members_one_admin`) |
| `invitations` | Per-user invitations to join a project (unique per project+invitee) |
| `expert_opinions` | Fuzzy triangular numbers from experts (unique per user+project) |
| `calculation_results` | Cached BeCoMe calculation results. Holds the numbers only: the Likert agreement verdict is derived from the project scale on read (`api/services/likert_verdict.py`), never stored, so it cannot drift from the project |
| `password_reset_tokens` | Tokens for password reset via email |
| `email_verification_tokens` | Activation tokens for the email verification flow, stored as SHA-256 hashes |

Every timestamp is stored with a time zone (`timestamp with time zone` on PostgreSQL), and the
models take and return aware datetimes in UTC.

## Entity relationships

```
users (1:N) ──► projects (admin ownership)
      │
      ├─(N:M)─► project_members ◄─(N:M)─ projects
      │
      ├─(1:N)─► expert_opinions ◄─(N:1)─ projects
      │
      ├─(1:N)─► password_reset_tokens
      │
      ├─(1:N)─► email_verification_tokens
      │
      └─(1:N)─► invitations (invitee_id, inviter_id) ◄─(N:1)─ projects

projects (1:1) ──► calculation_results
```

## Usage

### Creating tables

```python
from api.db.engine import create_db_and_tables

create_db_and_tables()
```

The FastAPI lifespan hook calls `create_db_and_tables()` at startup. It runs
`create_all` only for SQLite and for `TESTING=1` runs, including the end-to-end tests on
PostgreSQL. Alembic owns the schema of any other PostgreSQL database, local or deployed:
the migrations live in `migrations/` and run before each Railway deploy, and
`create_db_and_tables()` returns without doing anything there. For how schema management
works, see [Environments](https://docs.becomify.app/environments/).

### Session dependency

A dependency takes the session as `DbSession`, which closes it when the route function has
returned, so no connection stays checked out while the answer is sent.

```python
from api.db.session import DbSession


@app.get("/users/{user_id}")
def get_user(user_id: UUID, session: DbSession):
    user = session.get(User, user_id)
    return user
```

### Model examples

```python
from api.db.models import User, Project, ProjectMember, ExpertOpinion, MemberRole

# Create user
user = User(
    email="expert@example.com",
    hashed_password="$2b$12$...",
    first_name="John",
    last_name="Doe",
)

# Create project
project = Project(
    name="Budget Allocation 2024",
    description="Annual budget distribution",
    admin_id=user.id,
    scale_min=0.0,
    scale_max=100.0,
    scale_unit="%",
)

# Its admin is also its one ADMIN member; the database refuses to commit a project
# without that membership
membership = ProjectMember(project_id=project.id, user_id=user.id, role=MemberRole.ADMIN)

# Add expert opinion (fuzzy triangular number)
opinion = ExpertOpinion(
    project_id=project.id,
    user_id=user.id,
    position="Financial Analyst",
    lower_bound=30.0,  # pessimistic
    peak=45.0,  # most likely
    upper_bound=60.0,  # optimistic
)
```

## Configuration

Set the database URL with the `DATABASE_URL` environment variable:

```bash
# Local development: the PostgreSQL from docker/docker-compose.yml
#   docker compose --env-file .env -f docker/docker-compose.yml up -d db
DATABASE_URL=postgresql://become:become@localhost:5432/become

# Deployed environments: the least-privilege become_app role on the managed instance
DATABASE_URL=postgresql://user:pass@host:5432/become

# Fallback when Docker is not available. Boots, but uses create_all rather than
# Alembic, so it never exercises a migration.
DATABASE_URL=sqlite:///./become.db
```

## File structure

```
api/db/
├── __init__.py     # Package marker
├── engine.py       # Database engine and table creation
├── error_text.py   # Exception text for log tracebacks and the Sentry filter
├── models.py       # SQLModel table definitions
├── session.py      # Database session management (get_session)
├── utils.py        # Utilities (utc_now, ensure_utc)
└── README.md       # This file
```

`error_text.py` decides what the text of an exception may show in a log traceback, and the Sentry
filter takes its database reduction from the same module. A database error prints its type, the
first line of its message cut at the first quote mark, the SQLSTATE and the constraint, table and
column names. Every other exception prints its class name alone, because the message of any
exception can hold what a user wrote. The frames and the chain of causes and contexts stay. A class
whose message is built from type names, code places, counts and the names an operator chose can mark
itself with `keeps_its_message` and then prints the first line of that message.

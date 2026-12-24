"""Migration tests: run Alembic against a clean PostgreSQL database.

These exercise the migration scripts themselves (upgrade/downgrade), not just the
models, so a reversible schema change is proven end to end. Skipped when
PostgreSQL is not installed.
"""

import io
import logging
import shutil
from datetime import UTC, datetime
from typing import NamedTuple
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import (
    CheckConstraint,
    ForeignKeyConstraint,
    UniqueConstraint,
    create_engine,
    inspect,
    text,
)
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlmodel import SQLModel

from api.data.example_project import EXAMPLE_EXPERTS
from api.db.models import Invitation, Project, ProjectMember
from api.schemas.validators import MAX_ABS_FUZZY_VALUE

pytestmark = pytest.mark.skipif(
    not shutil.which("pg_ctl"),
    reason="PostgreSQL not installed (pg_ctl not found in PATH)",
)

_TOKENS = "email_verification_tokens"


def _url(pg) -> str:
    """Build a psycopg2 URL for the temporary database."""
    return f"postgresql+psycopg2://{pg.info.user}:@{pg.info.host}:{pg.info.port}/{pg.info.dbname}"


def _delete_rule(engine, constraint_name: str) -> str | None:
    """Return the ON DELETE rule of a foreign key from information_schema."""
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT delete_rule FROM information_schema.referential_constraints "
                "WHERE constraint_name = :name"
            ),
            {"name": constraint_name},
        ).scalar()


class TestProjectAdminRestrictMigration:
    """The migration switching projects.admin_id to ON DELETE RESTRICT."""

    def test_upgrade_sets_restrict_and_downgrade_restores_cascade(self, postgresql, monkeypatch):
        """upgrade applies RESTRICT, downgrade reverts to CASCADE, and it is reversible."""
        # GIVEN: a clean database with Alembic aimed at it
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        config = Config("alembic.ini")
        engine = create_engine(url)

        try:
            # WHEN: migrated up to (and including) this migration. Pinned to its
            # own revision id rather than "head": later migrations land on top of
            # this one, and "head"/"-1" addressing would silently start exercising
            # them instead of the RESTRICT change this test is about.
            command.upgrade(config, "b1d9f4a2c7e3")

            # THEN: admin_id is protected by RESTRICT
            assert _delete_rule(engine, "projects_admin_id_fkey") == "RESTRICT"

            # WHEN: this migration is rolled back to its own down_revision
            command.downgrade(config, "f3a7c2b9d1e4")

            # THEN: the constraint reverts to CASCADE (downgrade works)
            assert _delete_rule(engine, "projects_admin_id_fkey") == "CASCADE"

            # WHEN: re-applied (reversibility holds)
            command.upgrade(config, "b1d9f4a2c7e3")

            # THEN
            assert _delete_rule(engine, "projects_admin_id_fkey") == "RESTRICT"
        finally:
            engine.dispose()


class TestEmailVerificationMigration:
    """The migration adding email_verified_at and email_verification_tokens."""

    def test_upgrade_backfills_existing_users_and_downgrade_reverts(self, postgresql, monkeypatch):
        """A pre-existing user is backfilled to verified, and the migration reverses cleanly."""
        # GIVEN: a database migrated up to the revision just before this one
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        config = Config("alembic.ini")
        engine = create_engine(url)

        try:
            command.upgrade(config, "b1d9f4a2c7e3")

            # A user row as it existed before email_verified_at was added
            user_id = uuid4()
            created_at = datetime(2026, 1, 1, tzinfo=UTC)
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO users "
                        "(id, email, hashed_password, first_name, last_name, created_at) "
                        "VALUES (:id, :email, :hashed_password, :first_name, :last_name, "
                        ":created_at)"
                    ),
                    {
                        "id": str(user_id),
                        "email": "preexisting@example.com",
                        "hashed_password": "hash",
                        "first_name": "Pre",
                        "last_name": "Existing",
                        "created_at": created_at,
                    },
                )

            # WHEN: the email verification migration is applied. Pinned to its own
            # revision id rather than "head" for the same reason as the RESTRICT
            # migration above: a later migration landing on top would otherwise
            # silently change what this test exercises.
            command.upgrade(config, "21261c13bb2b")

            # THEN: the pre-existing row is backfilled to its own created_at
            with engine.connect() as conn:
                row = conn.execute(
                    text("SELECT email_verified_at, created_at FROM users WHERE id = :id"),
                    {"id": str(user_id)},
                ).one()
            assert row.email_verified_at == row.created_at

            # WHEN: the migration is rolled back to its own down_revision (pinned,
            # not "-1", for the same reason)
            command.downgrade(config, "b1d9f4a2c7e3")

            # THEN: the column and the token table are gone (downgrade works)
            inspector = inspect(engine)
            columns = [c["name"] for c in inspector.get_columns("users")]
            assert "email_verified_at" not in columns
            assert _TOKENS not in inspector.get_table_names()

            # WHEN: re-applied (reversibility holds)
            command.upgrade(config, "21261c13bb2b")

            # THEN
            assert _TOKENS in inspect(engine).get_table_names()
        finally:
            engine.dispose()


class TestEmailVerificationCredentialsMigration:
    """The migration adding hashed_password/first_name/last_name to the tokens table.

    Split from the table-creation migration so the two ship in separate pull
    requests: PR 1 creates the empty table, behaviourally inert, and PR 2 adds
    these columns once the code that writes and reads them lands.
    """

    def test_upgrade_adds_not_null_columns_and_downgrade_reverts(self, postgresql, monkeypatch):
        """The credential columns land as NOT NULL, and the migration reverses cleanly."""
        # GIVEN: a database migrated up to the table-creation revision only, the
        # state PR 1 leaves behind
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        config = Config("alembic.ini")
        engine = create_engine(url)

        try:
            command.upgrade(config, "21261c13bb2b")

            # THEN: the table exists, but not yet with the credential columns
            token_columns = {c["name"] for c in inspect(engine).get_columns(_TOKENS)}
            assert not {"hashed_password", "first_name", "last_name"} & token_columns

            # WHEN: this migration is applied. Pinned to its own revision id rather
            # than "head" for the same reason as the migrations above: a later
            # migration landing on top would otherwise silently change what this
            # test exercises.
            command.upgrade(config, "5b9977c1b5c1")

            # THEN: the credential columns exist and are NOT NULL
            columns = {c["name"]: c["nullable"] for c in inspect(engine).get_columns(_TOKENS)}
            assert columns["hashed_password"] is False
            assert columns["first_name"] is False
            assert columns["last_name"] is False

            # WHEN: rolled back to its own down_revision
            command.downgrade(config, "21261c13bb2b")

            # THEN: the credential columns are gone (downgrade works)
            token_columns = {c["name"] for c in inspect(engine).get_columns(_TOKENS)}
            assert not {"hashed_password", "first_name", "last_name"} & token_columns

            # WHEN: re-applied (reversibility holds)
            command.upgrade(config, "5b9977c1b5c1")

            # THEN
            columns = {c["name"]: c["nullable"] for c in inspect(engine).get_columns(_TOKENS)}
            assert columns["last_name"] is False
        finally:
            engine.dispose()

    def test_a_token_cannot_exist_without_a_submission(self, postgresql, monkeypatch):
        """All three credential columns are required, not merely written together.

        Redemption checks the posted password against ``hashed_password`` and writes
        all three, so a row missing any of them would be a link nobody has to
        authenticate against, which is the takeover the whole flow closes.
        """
        # GIVEN: a database at this migration, holding one account
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        engine = create_engine(url)

        try:
            command.upgrade(Config("alembic.ini"), "5b9977c1b5c1")
            user_id = uuid4()
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO users "
                        "(id, email, hashed_password, first_name, last_name, created_at) "
                        "VALUES (:id, 'partial@example.com', 'hash', 'Part', 'Ial', :created_at)"
                    ),
                    {"id": str(user_id), "created_at": datetime(2026, 1, 1, tzinfo=UTC)},
                )

            # WHEN/THEN: a token with a password but no names is rejected
            with pytest.raises(IntegrityError, match="not-null"), engine.begin() as c:
                c.execute(
                    text(
                        f"INSERT INTO {_TOKENS} "  # noqa: S608 - constant table name
                        "(id, user_id, token_hash, hashed_password, created_at, expires_at) "
                        "VALUES (:id, :user_id, :token_hash, 'a-hash', :now, :now)"
                    ),
                    {
                        "id": str(uuid4()),
                        "user_id": str(user_id),
                        "token_hash": "a" * 64,
                        "now": datetime(2026, 1, 1, tzinfo=UTC),
                    },
                )
        finally:
            engine.dispose()


class TestExampleProjectSupportMigration:
    """The migration adding is_example, is_demo and the demo expert pool."""

    def test_upgrade_creates_the_pool_and_downgrade_removes_it(self, postgresql, monkeypatch):
        """The pool lands already verified, and the migration reverses cleanly.

        The downgrade's project deletion is exercised here too, not left to run
        against an empty ``projects`` table: an untouched example project is
        deleted, an unrelated ordinary project is unaffected, an example project a
        real colleague was invited into survives because the CASCADE foreign keys
        behind it would otherwise take that colleague's own membership down along
        with the demo data, an example project whose only member is the admin
        survives once that admin has authored their own opinion in it (a
        contribution, not just a membership, has to spare the project from the
        same CASCADE), and an example project with an outstanding invitation to a
        real colleague survives even though that colleague has neither joined nor
        opined yet. It also covers what the deletion leaves behind: a surviving
        project whose only opinions were the demo pool's own is left with a stored
        result describing experts who no longer have one, and that stale result
        must not survive even though the project does.
        """
        # GIVEN: a clean database with Alembic aimed at it
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        config = Config("alembic.ini")
        engine = create_engine(url)

        try:
            # WHEN: migrated up to this migration, pinned to its own revision id so
            # a later migration landing on top cannot silently change what is tested
            command.upgrade(config, "c4e81f7a9d23")

            # THEN: every demo account exists, and none of them is claimable through
            # the registration branch that treats an unverified address as pending
            with engine.connect() as conn:
                rows = conn.execute(
                    text(
                        "SELECT email, email_verified_at, hashed_password FROM users "
                        "WHERE is_demo = true ORDER BY email"
                    )
                ).all()
            assert len(rows) == len(EXAMPLE_EXPERTS)
            assert all(row.email_verified_at is not None for row in rows)
            assert {row.email for row in rows} == {e.email for e in EXAMPLE_EXPERTS}
            # AND: every row holds a real bcrypt hash, not an empty or placeholder
            # string: hash_password's own output always carries bcrypt's "$2" prefix
            assert all(row.hashed_password.startswith("$2") for row in rows)
            assert all(len(row.hashed_password) >= 50 for row in rows)

            # AND: both flags exist as columns
            inspector = inspect(engine)
            assert "is_demo" in {c["name"] for c in inspector.get_columns("users")}
            assert "is_example" in {c["name"] for c in inspector.get_columns("projects")}

            # GIVEN: a real account with five projects: one untouched example
            # project, one ordinary project, one example project a real colleague
            # was invited into, one example project the admin never invited anyone
            # into but did add their own opinion to, and one example project with
            # an outstanding invitation nobody has answered yet
            real_admin_id = uuid4()
            real_colleague_id = uuid4()
            pending_invitee_id = uuid4()
            untouched_example_id = uuid4()
            ordinary_project_id = uuid4()
            touched_example_id = uuid4()
            admin_authored_example_id = uuid4()
            pending_invitation_example_id = uuid4()
            demo_expert_id = EXAMPLE_EXPERTS[0].user_id
            created_at = datetime(2026, 1, 1, tzinfo=UTC)
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO users "
                        "(id, email, hashed_password, first_name, last_name, created_at) "
                        "VALUES "
                        "(:admin_id, 'real.admin@example.com', 'hash', 'Real', 'Admin', :now), "
                        "(:colleague_id, 'real.colleague@example.com', 'hash', 'Real', "
                        "'Colleague', :now), "
                        "(:invitee_id, 'pending.invitee@example.com', 'hash', 'Pending', "
                        "'Invitee', :now)"
                    ),
                    {
                        "admin_id": str(real_admin_id),
                        "colleague_id": str(real_colleague_id),
                        "invitee_id": str(pending_invitee_id),
                        "now": created_at,
                    },
                )
                conn.execute(
                    text(
                        "INSERT INTO projects "
                        "(id, name, admin_id, scale_min, scale_max, scale_unit, "
                        "created_at, updated_at, is_example) "
                        "VALUES "
                        "(:untouched_id, 'Untouched example', :admin_id, 0, 100, '', "
                        ":now, :now, true), "
                        "(:ordinary_id, 'Ordinary project', :admin_id, 0, 100, '', "
                        ":now, :now, false), "
                        "(:touched_id, 'Touched example', :admin_id, 0, 100, '', "
                        ":now, :now, true), "
                        "(:authored_id, 'Admin-authored example', :admin_id, 0, 100, '', "
                        ":now, :now, true), "
                        "(:pending_id, 'Pending-invitation example', :admin_id, 0, 100, '', "
                        ":now, :now, true)"
                    ),
                    {
                        "untouched_id": str(untouched_example_id),
                        "ordinary_id": str(ordinary_project_id),
                        "touched_id": str(touched_example_id),
                        "authored_id": str(admin_authored_example_id),
                        "pending_id": str(pending_invitation_example_id),
                        "admin_id": str(real_admin_id),
                        "now": created_at,
                    },
                )
                conn.execute(
                    text(
                        "INSERT INTO project_members (id, project_id, user_id, role, joined_at) "
                        "VALUES (:id, :project_id, :user_id, 'EXPERT', :now)"
                    ),
                    {
                        "id": str(uuid4()),
                        "project_id": str(touched_example_id),
                        "user_id": str(real_colleague_id),
                        "now": created_at,
                    },
                )
                # The admin never joins project_members in this fixture either (see
                # the untouched-example case above). admin_id on the project row
                # is what identifies them. What is new here is their own opinion.
                conn.execute(
                    text(
                        "INSERT INTO expert_opinions "
                        "(id, project_id, user_id, position, lower_bound, peak, "
                        "upper_bound, created_at, updated_at) "
                        "VALUES (:id, :project_id, :user_id, 'Admin', 0, 50, 100, "
                        ":now, :now)"
                    ),
                    {
                        "id": str(uuid4()),
                        "project_id": str(admin_authored_example_id),
                        "user_id": str(real_admin_id),
                        "now": created_at,
                    },
                )
                # An invitation the colleague has neither accepted nor declined:
                # the one real action that leaves no project_members and no
                # expert_opinions row behind, so it needs its own survival check.
                conn.execute(
                    text(
                        "INSERT INTO invitations "
                        "(id, project_id, invitee_id, inviter_id, created_at) "
                        "VALUES (:id, :project_id, :invitee_id, :inviter_id, :now)"
                    ),
                    {
                        "id": str(uuid4()),
                        "project_id": str(pending_invitation_example_id),
                        "invitee_id": str(pending_invitee_id),
                        "inviter_id": str(real_admin_id),
                        "now": created_at,
                    },
                )
                # The touched example project's only opinion is the demo pool's own,
                # so it is what the colleague's membership spares from the project
                # deletion but not from losing every opinion to the demo cleanup,
                # exactly the case a stale calculation_results row is left behind in.
                conn.execute(
                    text(
                        "INSERT INTO expert_opinions "
                        "(id, project_id, user_id, position, lower_bound, peak, "
                        "upper_bound, created_at, updated_at) "
                        "VALUES (:id, :project_id, :user_id, 'Demo', 30, 50, 70, "
                        ":now, :now)"
                    ),
                    {
                        "id": str(uuid4()),
                        "project_id": str(touched_example_id),
                        "user_id": str(demo_expert_id),
                        "now": created_at,
                    },
                )
                # A stored result on each of the two surviving example projects that
                # carry opinions: one where every opinion is about to be cascaded
                # away with the demo pool (must not survive), and one where the
                # admin's own opinion remains regardless (must survive untouched).
                conn.execute(
                    text(
                        "INSERT INTO calculation_results "
                        "(id, project_id, best_compromise_lower, best_compromise_peak, "
                        "best_compromise_upper, arithmetic_mean_lower, arithmetic_mean_peak, "
                        "arithmetic_mean_upper, median_lower, median_peak, median_upper, "
                        "max_error, num_experts, calculated_at) "
                        "VALUES "
                        "(:id1, :touched_id, 30, 50, 70, 30, 50, 70, 30, 50, 70, 5, 1, :now), "
                        "(:id2, :authored_id, 30, 50, 70, 30, 50, 70, 30, 50, 70, 5, 1, :now)"
                    ),
                    {
                        "id1": str(uuid4()),
                        "id2": str(uuid4()),
                        "touched_id": str(touched_example_id),
                        "authored_id": str(admin_authored_example_id),
                        "now": created_at,
                    },
                )

            # WHEN: rolled back to its own down_revision (pinned, not "-1")
            command.downgrade(config, "5b9977c1b5c1")

            # THEN: both columns are gone (downgrade works)
            inspector = inspect(engine)
            assert "is_demo" not in {c["name"] for c in inspector.get_columns("users")}
            assert "is_example" not in {c["name"] for c in inspector.get_columns("projects")}

            # AND: the untouched example project is gone, but the ordinary project
            # and the touched example project both survive. is_example no longer
            # exists at this point, so survivors are identified by id, not the flag.
            with engine.connect() as conn:
                assert (
                    conn.execute(
                        text("SELECT 1 FROM projects WHERE id = :id"),
                        {"id": str(untouched_example_id)},
                    ).scalar()
                    is None
                )
                assert (
                    conn.execute(
                        text("SELECT 1 FROM projects WHERE id = :id"),
                        {"id": str(ordinary_project_id)},
                    ).scalar()
                    == 1
                )
                assert (
                    conn.execute(
                        text("SELECT 1 FROM projects WHERE id = :id"),
                        {"id": str(touched_example_id)},
                    ).scalar()
                    == 1
                )
                # AND: the real colleague's own membership in the surviving example
                # project was never touched by the demo cleanup
                assert (
                    conn.execute(
                        text(
                            "SELECT 1 FROM project_members "
                            "WHERE project_id = :project_id AND user_id = :user_id"
                        ),
                        {"project_id": str(touched_example_id), "user_id": str(real_colleague_id)},
                    ).scalar()
                    == 1
                )
                # AND: the project the admin never invited anyone into survives too,
                # because they contributed their own opinion to it. Membership alone
                # is not the bar: a solo admin who did exactly what the feature
                # invites, meaning open the example, add a fourteenth opinion, and
                # invite nobody, must not lose that opinion to the demo cleanup.
                assert (
                    conn.execute(
                        text("SELECT 1 FROM projects WHERE id = :id"),
                        {"id": str(admin_authored_example_id)},
                    ).scalar()
                    == 1
                )
                assert (
                    conn.execute(
                        text(
                            "SELECT 1 FROM expert_opinions "
                            "WHERE project_id = :project_id AND user_id = :user_id"
                        ),
                        {
                            "project_id": str(admin_authored_example_id),
                            "user_id": str(real_admin_id),
                        },
                    ).scalar()
                    == 1
                )
                # AND: the project with an outstanding invitation survives too: the
                # colleague has neither joined nor opined, so membership and opinion
                # alone would have missed this case and deleted the project, taking
                # the invitation down with it via CASCADE.
                assert (
                    conn.execute(
                        text("SELECT 1 FROM projects WHERE id = :id"),
                        {"id": str(pending_invitation_example_id)},
                    ).scalar()
                    == 1
                )
                assert (
                    conn.execute(
                        text(
                            "SELECT 1 FROM invitations "
                            "WHERE project_id = :project_id AND invitee_id = :invitee_id"
                        ),
                        {
                            "project_id": str(pending_invitation_example_id),
                            "invitee_id": str(pending_invitee_id),
                        },
                    ).scalar()
                    == 1
                )
                # AND: the touched example project's stored result is gone: its only
                # opinion belonged to the demo pool, so once that opinion cascaded
                # away with the demo accounts, the result was left describing an
                # expert who no longer has one, and the cleanup discards it.
                assert (
                    conn.execute(
                        text("SELECT 1 FROM calculation_results WHERE project_id = :id"),
                        {"id": str(touched_example_id)},
                    ).scalar()
                    is None
                )
                # AND: the admin-authored example project's stored result survives,
                # because that project never loses its only opinion: the cleanup must
                # not discard a result just because a project was touched by the
                # demo pool's deletion, only when it is left with no opinion at all.
                assert (
                    conn.execute(
                        text("SELECT 1 FROM calculation_results WHERE project_id = :id"),
                        {"id": str(admin_authored_example_id)},
                    ).scalar()
                    == 1
                )

            # WHEN: re-applied (reversibility holds; the downgrade deleted the pool,
            # so the insert cannot collide with a leftover row)
            command.upgrade(config, "c4e81f7a9d23")

            # THEN
            with engine.connect() as conn:
                count = conn.execute(
                    text("SELECT count(*) FROM users WHERE is_demo = true")
                ).scalar()
            assert count == len(EXAMPLE_EXPERTS)
        finally:
            engine.dispose()


class TestClearStaleLikertVerdictsMigration:
    """The migration clearing likert_value/likert_decision for non-Likert projects.

    ``_is_likert_scale`` was fixed in a prior commit to require an empty
    ``scale_unit`` in addition to the 0-100 range. This migration is the one-time
    cleanup for rows a ``recalculate`` wrote before that fix existed.
    """

    def test_upgrade_clears_verdict_only_where_the_new_rule_disagrees(
        self, postgresql, monkeypatch
    ):
        """A stored verdict is cleared for exactly the rows the new rule rejects.

        Four projects cover the shapes ``_is_likert_scale`` distinguishes: a 0-100
        scale with a non-empty unit, where a verdict was stored under the old rule
        and must now be cleared; a 0-100 scale with an empty unit, a genuine Likert
        project whose verdict must survive; a scale outside 0-100, which never
        received a verdict under either rule and whose NULL row must survive
        untouched; and a 0-100 scale whose unit is a single tab character, which
        ``_is_likert_scale`` also calls empty and whose verdict must equally survive.
        The fourth case is the one a SQL ``TRIM(scale_unit) = ''`` filter gets wrong:
        ``TRIM`` with no explicit character list strips only the plain space, not a
        tab, in both PostgreSQL and SQLite, so it would leave the unit looking
        non-empty and wrongly clear a verdict the application rule calls genuine.
        """
        # GIVEN: a database migrated up to the revision just before this one
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        config = Config("alembic.ini")
        engine = create_engine(url)

        try:
            command.upgrade(config, "c4e81f7a9d23")

            admin_id = uuid4()
            percent_project_id = uuid4()
            likert_project_id = uuid4()
            budget_project_id = uuid4()
            tab_project_id = uuid4()
            now = datetime(2026, 1, 1, tzinfo=UTC)

            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO users "
                        "(id, email, hashed_password, first_name, last_name, created_at) "
                        "VALUES (:id, 'admin@example.com', 'hash', 'Admin', 'User', :now)"
                    ),
                    {"id": str(admin_id), "now": now},
                )
                # A flood question measured in percent and a budget question in
                # billions of CZK, the two examples from the bug this fix closed,
                # alongside the genuine 0-100 unitless scale they were confused with,
                # and a 0-100 scale whose unit is a bare tab, whitespace that
                # Python's str.strip() empties out but SQL's TRIM() does not.
                conn.execute(
                    text(
                        "INSERT INTO projects "
                        "(id, name, admin_id, scale_min, scale_max, scale_unit, "
                        "created_at, updated_at) "
                        "VALUES "
                        "(:percent_id, 'Flood extent', :admin_id, 0, 100, '%', :now, :now), "
                        "(:likert_id, 'Agreement scale', :admin_id, 0, 100, '', :now, :now), "
                        "(:budget_id, 'Reservoir budget', :admin_id, 0, 500, 'CZK bn', "
                        ":now, :now), "
                        "(:tab_id, 'Tab-unit scale', :admin_id, 0, 100, '\t', :now, :now)"
                    ),
                    {
                        "percent_id": str(percent_project_id),
                        "likert_id": str(likert_project_id),
                        "budget_id": str(budget_project_id),
                        "tab_id": str(tab_project_id),
                        "admin_id": str(admin_id),
                        "now": now,
                    },
                )
                # The percent, likert and tab projects each carry a stored verdict,
                # as the old, unit-blind rule would have written for all three. The
                # budget project's row has none, since even the old rule required
                # the 0-100 range and 500 never qualified.
                conn.execute(
                    text(
                        "INSERT INTO calculation_results "
                        "(id, project_id, best_compromise_lower, best_compromise_peak, "
                        "best_compromise_upper, arithmetic_mean_lower, arithmetic_mean_peak, "
                        "arithmetic_mean_upper, median_lower, median_peak, median_upper, "
                        "max_error, num_experts, likert_value, likert_decision, calculated_at) "
                        "VALUES "
                        "(:id1, :percent_id, 30, 50, 70, 30, 50, 70, 30, 50, 70, 5, 3, "
                        "75, 'Agree', :now), "
                        "(:id2, :likert_id, 30, 50, 70, 30, 50, 70, 30, 50, 70, 5, 3, "
                        "75, 'Agree', :now), "
                        "(:id3, :budget_id, 30, 50, 70, 30, 50, 70, 30, 50, 70, 5, 3, "
                        "NULL, NULL, :now), "
                        "(:id4, :tab_id, 30, 50, 70, 30, 50, 70, 30, 50, 70, 5, 3, "
                        "75, 'Agree', :now)"
                    ),
                    {
                        "id1": str(uuid4()),
                        "id2": str(uuid4()),
                        "id3": str(uuid4()),
                        "id4": str(uuid4()),
                        "percent_id": str(percent_project_id),
                        "likert_id": str(likert_project_id),
                        "budget_id": str(budget_project_id),
                        "tab_id": str(tab_project_id),
                        "now": now,
                    },
                )

            # WHEN: this migration is applied. Pinned to its own revision id rather
            # than "head" for the same reason as the migrations above: a later
            # migration landing on top would otherwise silently change what this
            # test exercises.
            command.upgrade(config, "a8d7ba4fcdde")

            # THEN: the percent-scale project's stale verdict is cleared
            with engine.connect() as conn:
                percent_row = conn.execute(
                    text(
                        "SELECT likert_value, likert_decision FROM calculation_results "
                        "WHERE project_id = :id"
                    ),
                    {"id": str(percent_project_id)},
                ).one()
            assert percent_row.likert_value is None
            assert percent_row.likert_decision is None

            # AND: the genuine Likert project's verdict survives untouched
            with engine.connect() as conn:
                likert_row = conn.execute(
                    text(
                        "SELECT likert_value, likert_decision FROM calculation_results "
                        "WHERE project_id = :id"
                    ),
                    {"id": str(likert_project_id)},
                ).one()
            assert likert_row.likert_value == 75
            assert likert_row.likert_decision == "Agree"

            # AND: the tab-unit project's verdict survives too: a bare tab is
            # whitespace under _is_likert_scale's own scale_unit.strip() check, so
            # this project is Likert by the application's rule just as much as the
            # empty-unit one above. SQL's TRIM() strips only the plain space, so a
            # WHERE clause built on TRIM(scale_unit) = '' would have missed this
            # unit and cleared the verdict a Python-side strip() correctly keeps.
            with engine.connect() as conn:
                tab_row = conn.execute(
                    text(
                        "SELECT likert_value, likert_decision FROM calculation_results "
                        "WHERE project_id = :id"
                    ),
                    {"id": str(tab_project_id)},
                ).one()
            assert tab_row.likert_value == 75
            assert tab_row.likert_decision == "Agree"

            # AND: the out-of-range project's row, which never had a verdict, is
            # left alone rather than erroring or acquiring one
            with engine.connect() as conn:
                budget_row = conn.execute(
                    text(
                        "SELECT likert_value, likert_decision FROM calculation_results "
                        "WHERE project_id = :id"
                    ),
                    {"id": str(budget_project_id)},
                ).one()
            assert budget_row.likert_value is None
            assert budget_row.likert_decision is None

            # WHEN: rolled back to its own down_revision (pinned, not "-1"). The
            # downgrade is a documented no-op: the verdict this migration clears is
            # derived data that was never stored anywhere to restore it from.
            command.downgrade(config, "c4e81f7a9d23")

            # THEN: nothing about the data changed; the downgrade did nothing
            with engine.connect() as conn:
                percent_row = conn.execute(
                    text(
                        "SELECT likert_value, likert_decision FROM calculation_results "
                        "WHERE project_id = :id"
                    ),
                    {"id": str(percent_project_id)},
                ).one()
                likert_row = conn.execute(
                    text(
                        "SELECT likert_value, likert_decision FROM calculation_results "
                        "WHERE project_id = :id"
                    ),
                    {"id": str(likert_project_id)},
                ).one()
            assert percent_row.likert_value is None
            assert likert_row.likert_value == 75

            # WHEN: re-applied (idempotent: clearing an already-cleared row and
            # leaving an untouched one alone both repeat cleanly)
            command.upgrade(config, "a8d7ba4fcdde")

            # THEN: both surviving verdicts are still there. The tab-unit project
            # is re-checked alongside the empty-unit one because it is the only one
            # of the two that a TRIM-based filter would get wrong: an empty unit
            # survives TRIM and Python alike, so on its own it cannot tell a
            # correct re-run from a regressed one.
            with engine.connect() as conn:
                likert_row = conn.execute(
                    text(
                        "SELECT likert_value, likert_decision FROM calculation_results "
                        "WHERE project_id = :id"
                    ),
                    {"id": str(likert_project_id)},
                ).one()
                tab_row = conn.execute(
                    text(
                        "SELECT likert_value, likert_decision FROM calculation_results "
                        "WHERE project_id = :id"
                    ),
                    {"id": str(tab_project_id)},
                ).one()
            assert likert_row.likert_value == 75
            assert likert_row.likert_decision == "Agree"
            assert tab_row.likert_value == 75
            assert tab_row.likert_decision == "Agree"
        finally:
            engine.dispose()


class TestAssistantObjectionMigration:
    """The migration adding users.assistant_objection."""

    # Pinned to the revision ids, so a later migration cannot change what is tested.
    BEFORE = "d5c1a7e93b02"  # pragma: allowlist secret
    REVISION = "e7b3d2a94c18"  # pragma: allowlist secret

    def test_upgrade_defaults_existing_users_to_no_objection_and_downgrade_drops_it(
        self, postgresql, monkeypatch
    ):
        """A user that predates the column gets False, and the column is NOT NULL."""
        # GIVEN: a database one revision before this one, holding a user
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        config = Config("alembic.ini")
        engine = create_engine(url)

        try:
            command.upgrade(config, self.BEFORE)
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO users "
                        "(id, email, hashed_password, first_name, last_name, created_at) "
                        "VALUES (:id, 'old@example.com', 'hash', 'Old', 'User', :now)"
                    ),
                    {"id": str(uuid4()), "now": datetime(2026, 1, 1, tzinfo=UTC)},
                )

            # WHEN
            command.upgrade(config, self.REVISION)

            # THEN: the existing row reads False and the column refuses NULL
            with engine.connect() as conn:
                value = conn.execute(
                    text("SELECT assistant_objection FROM users WHERE email = 'old@example.com'")
                ).scalar()
            assert value is False
            column = next(
                c
                for c in inspect(engine).get_columns("users")
                if c["name"] == "assistant_objection"
            )
            assert column["nullable"] is False

            # WHEN: rolled back
            command.downgrade(config, self.BEFORE)

            # THEN
            assert "assistant_objection" not in {
                c["name"] for c in inspect(engine).get_columns("users")
            }
        finally:
            engine.dispose()


class TestProjectScaleBoundsMigration:
    """The migration adding ck_projects_scale_bounds."""

    # Pinned to the revision ids, so a later migration cannot change what is tested.
    BEFORE = "e7b3d2a94c18"  # pragma: allowlist secret
    REVISION = "c4e8a1f7b265"  # pragma: allowlist secret

    def test_api_cap_matches_the_database_check(self):
        """
        GIVEN the 1e15 bound written into the migration and the model CHECK
        WHEN the API cap and both CHECK texts are read
        THEN the model and the migration carry the same text and the cap is still 1e15, so
        raising it needs a new migration first (otherwise the API would accept values the
        database refuses, a 500)
        """
        migration = ScriptDirectory.from_config(Config("alembic.ini")).get_revision(self.REVISION)
        model_check = next(
            c
            for c in Project.__table__.constraints
            if isinstance(c, CheckConstraint) and c.name == "ck_projects_scale_bounds"
        )
        assert str(model_check.sqltext) == migration.module._CONDITION
        assert MAX_ABS_FUZZY_VALUE == 1e15

    @staticmethod
    def _insert_project(engine, admin_id, scale_min: str, scale_max: str) -> None:
        """Insert one project; the bounds are cast from text so NaN and Infinity can be sent."""
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO projects "
                    "(id, name, admin_id, scale_min, scale_max, scale_unit, created_at, "
                    "updated_at) "
                    "VALUES (:id, 'Scale', :admin_id, CAST(:scale_min AS double precision), "
                    "CAST(:scale_max AS double precision), '', :now, :now)"
                ),
                {
                    "id": str(uuid4()),
                    "admin_id": str(admin_id),
                    "scale_min": scale_min,
                    "scale_max": scale_max,
                    "now": datetime(2026, 1, 1, tzinfo=UTC),
                },
            )

    def test_upgrade_refuses_non_finite_and_huge_bounds_and_downgrade_lifts_it(
        self, postgresql, monkeypatch
    ):
        """The constraint refuses NaN, infinities and 1e16, and the migration reverses cleanly."""
        # GIVEN: a database one revision before this one, holding an admin user
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        config = Config("alembic.ini")
        engine = create_engine(url)
        admin_id = uuid4()

        try:
            command.upgrade(config, self.BEFORE)
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO users "
                        "(id, email, hashed_password, first_name, last_name, created_at) "
                        "VALUES (:id, 'admin@example.com', 'hash', 'Ad', 'Min', :now)"
                    ),
                    {"id": str(admin_id), "now": datetime(2026, 1, 1, tzinfo=UTC)},
                )

            # WHEN
            command.upgrade(config, self.REVISION)

            # THEN: a normal row and the exact ceiling pass
            self._insert_project(engine, admin_id, "0", "100")
            self._insert_project(engine, admin_id, "-1e15", "1e15")

            # THEN: every non-finite or oversized bound is refused
            for scale_min, scale_max in [
                ("0", "NaN"),
                ("0", "Infinity"),
                ("-Infinity", "0"),
                ("0", "1e16"),
                ("-1e16", "0"),
                ("-1.7e308", "1.7e308"),
            ]:
                with pytest.raises(IntegrityError):
                    self._insert_project(engine, admin_id, scale_min, scale_max)

            # WHEN: rolled back
            command.downgrade(config, self.BEFORE)

            # THEN: the constraint is gone and the NaN bound is accepted again
            self._insert_project(engine, admin_id, "0", "NaN")

            # WHEN: re-applied over a table that now holds a NaN row
            with pytest.raises(IntegrityError):
                command.upgrade(config, self.REVISION)
        finally:
            engine.dispose()

    def test_upgrade_downgrade_upgrade_round_trips(self, postgresql, monkeypatch):
        """Applying, reverting and re-applying leaves the constraint in force."""
        # GIVEN
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        config = Config("alembic.ini")
        engine = create_engine(url)

        try:
            # WHEN
            command.upgrade(config, self.REVISION)
            command.downgrade(config, self.BEFORE)
            command.upgrade(config, self.REVISION)

            # THEN
            with engine.connect() as conn:
                found = conn.execute(
                    text(
                        "SELECT 1 FROM pg_constraint "
                        "WHERE conname = 'ck_projects_scale_bounds' AND contype = 'c'"
                    )
                ).scalar()
            assert found == 1
        finally:
            engine.dispose()


class TestOneAdminPerProjectMigration:
    """The migration tying projects.admin_id to the project's one ADMIN membership."""

    # Pinned to the revision ids, so a later migration cannot change what is tested.
    BEFORE = "c4e8a1f7b265"  # pragma: allowlist secret
    REVISION = "9b2f6c4d1a87"  # pragma: allowlist secret

    _INDEX = "uq_project_members_one_admin"
    _UNIQUE = "uq_project_members_project_user_role"
    _CHECK = "ck_projects_admin_role_is_admin"
    _FOREIGN_KEY = "fk_projects_admin_membership"

    @classmethod
    def _migrated(cls, postgresql, monkeypatch, revision: str):
        """Point Alembic at the clean database, upgrade it to ``revision``, return (config, engine)."""
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        config = Config("alembic.ini")
        command.upgrade(config, revision)
        return config, create_engine(url)

    @staticmethod
    def _insert_user(conn, name: str):
        """Insert one user and return its id."""
        user_id = uuid4()
        conn.execute(
            text(
                "INSERT INTO users "
                "(id, email, hashed_password, first_name, last_name, created_at) "
                "VALUES (:id, :email, 'hash', :name, 'User', :now)"
            ),
            {
                "id": str(user_id),
                "email": f"{name}@example.com",
                "name": name,
                "now": datetime(2026, 1, 1, tzinfo=UTC),
            },
        )
        return user_id

    @staticmethod
    def _insert_project(conn, admin_id):
        """Insert one project administered by ``admin_id`` and return its id."""
        project_id = uuid4()
        conn.execute(
            text(
                "INSERT INTO projects "
                "(id, name, admin_id, scale_min, scale_max, scale_unit, created_at, updated_at) "
                "VALUES (:id, 'Admin', :admin_id, 0, 100, '', :now, :now)"
            ),
            {
                "id": str(project_id),
                "admin_id": str(admin_id),
                "now": datetime(2026, 1, 1, tzinfo=UTC),
            },
        )
        return project_id

    @staticmethod
    def _insert_member(conn, project_id, user_id, role: str) -> None:
        """Insert one project membership."""
        conn.execute(
            text(
                "INSERT INTO project_members (id, project_id, user_id, role, joined_at) "
                "VALUES (:id, :project_id, :user_id, :role, :now)"
            ),
            {
                "id": str(uuid4()),
                "project_id": str(project_id),
                "user_id": str(user_id),
                "role": role,
                "now": datetime(2026, 1, 1, tzinfo=UTC),
            },
        )

    @classmethod
    def _seed_project(cls, engine, *, admin_role: str = "ADMIN", expert_role: str = "EXPERT"):
        """Commit a project and two members; return (project_id, admin_id, expert_id).

        ``projects.admin_id`` is the first user whatever roles the two memberships hold, which
        lets a caller seed a project the new rules refuse.
        """
        with engine.begin() as conn:
            admin_id = cls._insert_user(conn, "admin")
            expert_id = cls._insert_user(conn, "expert")
            project_id = cls._insert_project(conn, admin_id)
            cls._insert_member(conn, project_id, admin_id, admin_role)
            cls._insert_member(conn, project_id, expert_id, expert_role)
        return project_id, admin_id, expert_id

    @staticmethod
    def _objects(engine) -> dict[str, bool]:
        """Report which of the five objects this migration adds exist."""
        with engine.connect() as conn:
            constraints = set(
                conn.execute(
                    text(
                        "SELECT conname FROM pg_constraint WHERE conname IN "
                        "('uq_project_members_project_user_role', "
                        "'ck_projects_admin_role_is_admin', 'fk_projects_admin_membership')"
                    )
                ).scalars()
            )
            index = conn.execute(
                text(
                    "SELECT 1 FROM pg_indexes WHERE indexname = 'uq_project_members_one_admin' "
                    "AND tablename = 'project_members'"
                )
            ).scalar()
        columns = {c["name"] for c in inspect(engine).get_columns("projects")}
        return {
            "index": index == 1,
            "unique": "uq_project_members_project_user_role" in constraints,
            "column": "admin_role" in columns,
            "check": "ck_projects_admin_role_is_admin" in constraints,
            "foreign_key": "fk_projects_admin_membership" in constraints,
        }

    def test_model_matches_the_migration(self):
        """
        GIVEN the names and predicates written into the migration
        WHEN the models are read
        THEN every constraint, index and column carries the same name and text, because
        SQLite tests and the end-to-end suite build their schema from the models
        """
        migration = ScriptDirectory.from_config(Config("alembic.ini")).get_revision(self.REVISION)
        module = migration.module
        projects = Project.__table__
        members = ProjectMember.__table__

        check = next(
            c
            for c in projects.constraints
            if isinstance(c, CheckConstraint) and c.name == module._ADMIN_ROLE_CHECK
        )
        foreign_key = next(
            c
            for c in projects.constraints
            if isinstance(c, ForeignKeyConstraint) and c.name == module._ADMIN_FK
        )
        unique = next(
            c
            for c in members.constraints
            if isinstance(c, UniqueConstraint) and c.name == module._MEMBERSHIP_UNIQUE
        )
        index = next(i for i in members.indexes if i.name == module._ONE_ADMIN_INDEX)

        assert str(check.sqltext) == module._ADMIN_ROLE_CONDITION
        assert [c.name for c in foreign_key.columns] == ["id", "admin_id", "admin_role"]
        assert [e.target_fullname for e in foreign_key.elements] == [
            "project_members.project_id",
            "project_members.user_id",
            "project_members.role",
        ]
        assert foreign_key.deferrable is True
        assert foreign_key.initially == "DEFERRED"
        assert [c.name for c in unique.columns] == ["project_id", "user_id", "role"]
        assert index.unique is True
        assert [c.name for c in index.columns] == ["project_id"]
        assert str(index.dialect_options["postgresql"]["where"]) == module._ONE_ADMIN_PREDICATE
        assert str(index.dialect_options["sqlite"]["where"]) == module._ONE_ADMIN_PREDICATE
        column = projects.c.admin_role
        assert column.nullable is False
        assert str(column.server_default.arg) == "ADMIN"

    @pytest.mark.parametrize(
        ("admin_role", "expert_role"),
        [
            pytest.param("EXPERT", "EXPERT", id="no-admin-row"),
            pytest.param("ADMIN", "ADMIN", id="two-admin-rows"),
            pytest.param("EXPERT", "ADMIN", id="admin-row-belongs-to-another-user"),
        ],
    )
    def test_upgrade_refuses_a_project_that_breaks_the_rule_and_changes_nothing(
        self, postgresql, monkeypatch, admin_role, expert_role
    ):
        """
        GIVEN a project whose memberships break the one-admin rule
        WHEN the migration runs
        THEN it aborts with an integrity error and leaves none of its objects behind
        """
        # GIVEN
        config, engine = self._migrated(postgresql, monkeypatch, self.BEFORE)

        try:
            self._seed_project(engine, admin_role=admin_role, expert_role=expert_role)

            # WHEN / THEN
            with pytest.raises(IntegrityError):
                command.upgrade(config, self.REVISION)
            assert not any(self._objects(engine).values())
        finally:
            engine.dispose()

    def test_upgrade_accepts_a_valid_project_and_fills_the_admin_role(
        self, postgresql, monkeypatch
    ):
        """
        GIVEN a project with one ADMIN membership that belongs to admin_id
        WHEN the migration runs
        THEN it succeeds, every object exists and the project reads admin_role ADMIN
        """
        # GIVEN
        config, engine = self._migrated(postgresql, monkeypatch, self.BEFORE)

        try:
            self._seed_project(engine)

            # WHEN
            command.upgrade(config, self.REVISION)

            # THEN
            assert all(self._objects(engine).values())
            with engine.connect() as conn:
                assert conn.execute(text("SELECT admin_role::text FROM projects")).scalar() == (
                    "ADMIN"
                )
        finally:
            engine.dispose()

    @pytest.mark.parametrize(
        "statement",
        [
            pytest.param(
                "UPDATE project_members SET role = 'ADMIN' WHERE user_id = :expert_id",
                id="second-admin",
            ),
            pytest.param(
                "UPDATE project_members SET role = 'EXPERT' WHERE user_id = :admin_id",
                id="admin-demoted-without-a-promotion",
            ),
            pytest.param(
                "DELETE FROM project_members WHERE user_id = :admin_id",
                id="admin-membership-deleted",
            ),
            pytest.param(
                "UPDATE projects SET admin_id = :expert_id",
                id="admin-id-moved-without-a-promotion",
            ),
        ],
    )
    def test_the_database_refuses_a_change_that_breaks_the_rule(
        self, postgresql, monkeypatch, statement
    ):
        """
        GIVEN a migrated database holding a valid project
        WHEN one statement breaks the rule and the transaction commits
        THEN the commit fails and the project keeps its admin
        """
        # GIVEN
        _, engine = self._migrated(postgresql, monkeypatch, self.REVISION)

        try:
            project_id, admin_id, expert_id = self._seed_project(engine)

            # WHEN / THEN
            with pytest.raises(IntegrityError), engine.begin() as conn:
                conn.execute(
                    text(statement), {"admin_id": str(admin_id), "expert_id": str(expert_id)}
                )
            with engine.connect() as conn:
                admins = conn.execute(
                    text(
                        "SELECT user_id FROM project_members "
                        "WHERE project_id = :id AND role = 'ADMIN'"
                    ),
                    {"id": str(project_id)},
                ).all()
            assert [row.user_id for row in admins] == [admin_id]
        finally:
            engine.dispose()

    def test_a_project_without_an_admin_membership_is_refused_at_commit(
        self, postgresql, monkeypatch
    ):
        """
        GIVEN a migrated database
        WHEN a project is inserted with no membership at all
        THEN the commit fails
        """
        # GIVEN
        _, engine = self._migrated(postgresql, monkeypatch, self.REVISION)

        try:
            with engine.begin() as conn:
                admin_id = self._insert_user(conn, "admin")

            # WHEN / THEN
            with pytest.raises(IntegrityError), engine.begin() as conn:
                self._insert_project(conn, admin_id)
        finally:
            engine.dispose()

    def test_a_valid_project_a_swap_and_a_delete_pass(self, postgresql, monkeypatch):
        """
        GIVEN a migrated database
        WHEN a project is created with its membership in one transaction, ownership is swapped
        by demoting before promoting in one transaction, and the project is deleted
        THEN each commit succeeds and the delete cascades to the memberships
        """
        # GIVEN
        _, engine = self._migrated(postgresql, monkeypatch, self.REVISION)

        try:
            # WHEN: created with its membership
            project_id, admin_id, expert_id = self._seed_project(engine)

            # WHEN: ownership moves to the expert
            with engine.begin() as conn:
                conn.execute(
                    text("UPDATE project_members SET role = 'EXPERT' WHERE user_id = :id"),
                    {"id": str(admin_id)},
                )
                conn.execute(
                    text("UPDATE project_members SET role = 'ADMIN' WHERE user_id = :id"),
                    {"id": str(expert_id)},
                )
                conn.execute(
                    text("UPDATE projects SET admin_id = :id WHERE id = :project_id"),
                    {"id": str(expert_id), "project_id": str(project_id)},
                )

            # THEN
            with engine.connect() as conn:
                admins = conn.execute(
                    text(
                        "SELECT user_id FROM project_members "
                        "WHERE project_id = :id AND role = 'ADMIN'"
                    ),
                    {"id": str(project_id)},
                ).all()
            assert [row.user_id for row in admins] == [expert_id]

            # WHEN: the project is deleted
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM projects WHERE id = :id"), {"id": str(project_id)})

            # THEN
            with engine.connect() as conn:
                assert conn.execute(text("SELECT count(*) FROM project_members")).scalar() == 0
        finally:
            engine.dispose()

    def test_downgrade_removes_all_five_objects_and_keeps_the_role_type(
        self, postgresql, monkeypatch
    ):
        """
        GIVEN a migrated database
        WHEN the migration is rolled back
        THEN the index, both constraints, the foreign key and the column are gone, the
        memberrole type stays, and a project without an admin row is accepted again
        """
        # GIVEN
        config, engine = self._migrated(postgresql, monkeypatch, self.REVISION)

        try:
            assert all(self._objects(engine).values())

            # WHEN
            command.downgrade(config, self.BEFORE)

            # THEN
            assert not any(self._objects(engine).values())
            with engine.connect() as conn:
                assert (
                    conn.execute(
                        text("SELECT 1 FROM pg_type WHERE typname = 'memberrole'")
                    ).scalar()
                    == 1
                )
            with engine.begin() as conn:
                self._insert_project(conn, self._insert_user(conn, "orphan"))
        finally:
            engine.dispose()

    def test_upgrade_downgrade_upgrade_round_trips(self, postgresql, monkeypatch):
        """Applying, reverting and re-applying leaves all five objects in force."""
        # GIVEN
        config, engine = self._migrated(postgresql, monkeypatch, self.REVISION)

        try:
            # WHEN
            command.downgrade(config, self.BEFORE)
            command.upgrade(config, self.REVISION)

            # THEN
            assert all(self._objects(engine).values())
        finally:
            engine.dispose()


class _IndexMigration(NamedTuple):
    """A migration that adds one index on one foreign key.

    Pinned to the revision ids, so a later migration cannot change what is tested.
    """

    before: str
    revision: str
    model: type[SQLModel]
    index: str
    column: str


class TestForeignKeyIndexMigrations:
    """The migrations indexing projects.admin_id and invitations.inviter_id."""

    @pytest.mark.parametrize(
        "migration",
        [
            _IndexMigration(
                "3d7a9e5c1f42",  # pragma: allowlist secret
                "7c2e9d4b6a13",  # pragma: allowlist secret
                Project,
                "ix_projects_admin_id",
                "admin_id",
            ),
            _IndexMigration(
                "b4f81d6e2c95",  # pragma: allowlist secret
                "e5a3c80f7d21",  # pragma: allowlist secret
                Invitation,
                "ix_invitations_inviter_id",
                "inviter_id",
            ),
        ],
        ids=lambda migration: migration.index,
    )
    def test_upgrade_adds_the_index_of_the_model_and_downgrade_drops_it(
        self, postgresql, monkeypatch, migration
    ):
        """The index matches the model's, is not unique, and the change is reversible."""
        # GIVEN: a database one revision before this one, without the index
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        config = Config("alembic.ini")
        engine = create_engine(url)
        table = migration.model.__table__

        def indexes() -> dict:
            return {index["name"]: index for index in inspect(engine).get_indexes(table.name)}

        try:
            command.upgrade(config, migration.before)
            assert migration.index not in indexes()

            # WHEN
            command.upgrade(config, migration.revision)

            # THEN: the index is there, on the columns the model declares
            index = indexes()[migration.index]
            model_index = next(i for i in table.indexes if i.name == migration.index)
            model_columns = [column.name for column in model_index.columns]
            assert not index["unique"]
            assert index["column_names"] == model_columns
            assert model_columns == [migration.column]

            # WHEN: rolled back
            command.downgrade(config, migration.before)

            # THEN
            assert migration.index not in indexes()

            # WHEN: applied again
            command.upgrade(config, migration.revision)

            # THEN
            assert migration.index in indexes()
        finally:
            engine.dispose()

    def test_every_foreign_key_of_the_migrated_schema_has_an_index(self, postgresql, monkeypatch):
        """A full index or the primary key leads on the first column of each foreign key."""
        # GIVEN
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        engine = create_engine(url)

        # WHEN
        command.upgrade(Config("alembic.ini"), "head")

        # THEN
        try:
            inspector = inspect(engine)
            keys, missing = 0, []
            for table in inspector.get_table_names():
                leading = {
                    index["column_names"][0]
                    for index in inspector.get_indexes(table)
                    if "postgresql_where" not in index.get("dialect_options", {})
                }
                leading.update(inspector.get_pk_constraint(table)["constrained_columns"][:1])
                for key in inspector.get_foreign_keys(table):
                    keys += 1
                    if key["constrained_columns"][0] not in leading:
                        missing.append((table, key["constrained_columns"]))
        finally:
            engine.dispose()
        assert keys > 10
        assert missing == []


class TestTimestampTimeZoneMigration:
    """The migration storing every timestamp as timestamp with time zone."""

    # Pinned to the revision ids, so a later migration cannot change what is tested.
    BEFORE = "7c2e9d4b6a13"  # pragma: allowlist secret
    REVISION = "b4f81d6e2c95"  # pragma: allowlist secret

    @classmethod
    def _columns(cls) -> tuple:
        """Return the (table, ((column, nullable), ...)) list written into the migration."""
        script = ScriptDirectory.from_config(Config("alembic.ini"))
        return script.get_revision(cls.REVISION).module._COLUMNS

    @classmethod
    def _migrated(cls, postgresql, monkeypatch, revision: str):
        """Point Alembic at the clean database, upgrade it to ``revision``, return (config, engine).

        The database's sessions, the migration's included, run in a zone that is not UTC, so
        a conversion that leans on the session's TimeZone moves every value.
        """
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        config = Config("alembic.ini")
        engine = create_engine(url)
        with engine.begin() as conn:
            conn.execute(
                text(f"ALTER DATABASE \"{postgresql.info.dbname}\" SET timezone TO 'Asia/Tokyo'")
            )
        engine.dispose()
        command.upgrade(config, revision)
        return config, engine

    @staticmethod
    def _seed(engine) -> dict[tuple[str, str], dict[str, datetime | None]]:
        """Insert rows into every table, naive UTC as stored before this migration.

        The values differ by the microsecond and sit around both European clock changes of
        2026. Every nullable column holds one NULL and one value.

        :return: The timestamps of each row, keyed by (table, row id).
        """
        clock_changes = (
            datetime(2026, 3, 29, 0, 59, 59, 999999),
            datetime(2026, 3, 29, 2, 30, 0, 1),
            datetime(2026, 10, 25, 0, 59, 59, 999999),
            datetime(2026, 10, 25, 2, 30, 0, 1),
        )
        written: dict[tuple[str, str], dict[str, datetime | None]] = {}
        stamps = iter(
            moment.replace(microsecond=(moment.microsecond + step) % 1_000_000)
            for step in range(20)
            for moment in clock_changes
        )

        def insert(conn, table: str, values: dict, times: dict) -> str:
            row_id = str(uuid4())
            row = {"id": row_id, **values, **times}
            conn.execute(sa.insert(sa.table(table, *map(sa.column, row))), row)
            written[(table, row_id)] = times
            return row_id

        def user(conn, name: str, verified_at: datetime | None) -> str:
            return insert(
                conn,
                "users",
                {
                    "email": f"{name}@example.com",
                    "hashed_password": "hash",
                    "first_name": name,
                    "last_name": "User",
                },
                {"created_at": next(stamps), "email_verified_at": verified_at},
            )

        with engine.begin() as conn:
            admin_id = user(conn, "admin", next(stamps))
            expert_id = user(conn, "expert", None)
            project_id = insert(
                conn,
                "projects",
                {
                    "name": "Zones",
                    "admin_id": admin_id,
                    "scale_min": 0,
                    "scale_max": 100,
                    "scale_unit": "",
                },
                {"created_at": next(stamps), "updated_at": next(stamps)},
            )
            for member_id, role in ((admin_id, "ADMIN"), (expert_id, "EXPERT")):
                insert(
                    conn,
                    "project_members",
                    {"project_id": project_id, "user_id": member_id, "role": role},
                    {"joined_at": next(stamps)},
                )
            insert(
                conn,
                "invitations",
                {"project_id": project_id, "invitee_id": expert_id, "inviter_id": admin_id},
                {"created_at": next(stamps)},
            )
            insert(
                conn,
                "expert_opinions",
                {
                    "project_id": project_id,
                    "user_id": expert_id,
                    "position": "Expert",
                    "lower_bound": 1,
                    "peak": 2,
                    "upper_bound": 3,
                },
                {"created_at": next(stamps), "updated_at": next(stamps)},
            )
            for index, used_at in enumerate((next(stamps), None)):
                insert(
                    conn,
                    "password_reset_tokens",
                    {"user_id": admin_id, "token_hash": f"{index}" * 64},
                    {"created_at": next(stamps), "expires_at": next(stamps), "used_at": used_at},
                )
            for index, used_at in enumerate((next(stamps), None)):
                insert(
                    conn,
                    "email_verification_tokens",
                    {
                        "user_id": admin_id,
                        "token_hash": f"{index}" * 64,
                        "hashed_password": "hash",
                        "first_name": "Ada",
                        "last_name": "Admin",
                    },
                    {"created_at": next(stamps), "expires_at": next(stamps), "used_at": used_at},
                )
            results = {
                f"{kind}_{part}": 1
                for kind in ("best_compromise", "arithmetic_mean", "median")
                for part in ("lower", "peak", "upper")
            }
            insert(
                conn,
                "calculation_results",
                {"project_id": project_id, **results, "max_error": 0, "num_experts": 1},
                {"calculated_at": next(stamps)},
            )
        return written

    def _read(self, engine, *, as_text: bool = False) -> dict[tuple[str, str], dict]:
        """Read every timestamp of every row, as the driver returns it or as stored text."""
        rows = {}
        with engine.connect() as conn:
            for table_name, columns in self._columns():
                names = [column for column, _ in columns]
                table = sa.table(table_name, *map(sa.column, ["id", *names]))
                selected = [
                    sa.cast(table.c[name], sa.Text).label(name) if as_text else table.c[name]
                    for name in names
                ]
                for row in conn.execute(sa.select(table.c.id, *selected)):
                    values = dict(row._mapping)
                    rows[(table_name, str(values.pop("id")))] = values
        return rows

    def _column_types(self, engine) -> dict[tuple[str, str], tuple[bool, bool]]:
        """Report (has a time zone, is nullable) for every column the migration lists."""
        inspector = inspect(engine)
        found = {}
        for table, columns in self._columns():
            actual = {column["name"]: column for column in inspector.get_columns(table)}
            for column, _ in columns:
                found[(table, column)] = (
                    actual[column]["type"].timezone,
                    actual[column]["nullable"],
                )
        return found

    def _expected_types(self, *, with_zone: bool) -> dict[tuple[str, str], tuple[bool, bool]]:
        """The types and nullability the listed columns have on one side of the migration."""
        return {
            (table, column): (with_zone, nullable)
            for table, columns in self._columns()
            for column, nullable in columns
        }

    def test_upgrade_and_downgrade_keep_every_instant(self, postgresql, monkeypatch):
        """
        GIVEN naive UTC values in every table, on sessions whose TimeZone is not UTC
        WHEN the migration is applied, rolled back and applied again
        THEN each value is the same instant to the microsecond, NULL stays NULL, nullability is
        unchanged, and the downgrade leaves the stored text as it was
        """
        # GIVEN
        config, engine = self._migrated(postgresql, monkeypatch, self.BEFORE)

        try:
            with engine.connect() as conn:
                assert conn.execute(text("SHOW timezone")).scalar() == "Asia/Tokyo"
            written = self._seed(engine)
            assert {table for table, _ in written} == {table for table, _ in self._columns()}
            # The migrations themselves add rows (the example experts), checked as well.
            stored = self._read(engine)
            assert {key: stored[key] for key in written} == written
            originals = self._read(engine, as_text=True)
            assert self._column_types(engine) == self._expected_types(with_zone=False)
            instants = {
                key: {
                    column: None if value is None else value.replace(tzinfo=UTC)
                    for column, value in times.items()
                }
                for key, times in stored.items()
            }

            # WHEN
            command.upgrade(config, self.REVISION)

            # THEN
            assert self._column_types(engine) == self._expected_types(with_zone=True)
            assert self._read(engine) == instants

            # WHEN
            command.downgrade(config, self.BEFORE)

            # THEN
            assert self._column_types(engine) == self._expected_types(with_zone=False)
            assert self._read(engine, as_text=True) == originals

            # WHEN
            command.upgrade(config, self.REVISION)

            # THEN
            assert self._read(engine) == instants
        finally:
            engine.dispose()

    def test_upgrade_gives_up_on_a_locked_table_and_changes_nothing(self, postgresql, monkeypatch):
        """
        GIVEN another transaction that has read the last table the migration alters
        WHEN the migration runs
        THEN it fails with a lock timeout, and the tables altered before are rolled back too
        """
        # GIVEN
        config, engine = self._migrated(postgresql, monkeypatch, self.BEFORE)
        last_table = self._columns()[-1][0]
        with engine.begin() as conn:
            # Ends a migration that waits without a limit, with an error of another name.
            conn.execute(
                text(f"ALTER DATABASE \"{postgresql.info.dbname}\" SET statement_timeout TO '30s'")
            )
        engine.dispose()

        try:
            with engine.connect() as blocker:
                blocker.execute(text(f"LOCK TABLE {last_table} IN ACCESS SHARE MODE"))

                # WHEN / THEN
                with pytest.raises(OperationalError, match="lock timeout"):
                    command.upgrade(config, self.REVISION)

            assert self._column_types(engine) == self._expected_types(with_zone=False)
            with engine.connect() as conn:
                version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
            assert version == self.BEFORE
        finally:
            engine.dispose()

    def test_offline_sql_limits_the_lock_wait_around_the_changes_only(self, monkeypatch):
        """
        GIVEN Alembic in offline mode, where no result can be read back
        WHEN the SQL of this migration is written
        THEN the lock timeout is set before the first ALTER and reset after the last one
        """
        # GIVEN
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", "postgresql://u:p@localhost:5432/app")
        output = io.StringIO()
        config = Config("alembic.ini", output_buffer=output)

        # WHEN
        command.upgrade(config, f"{self.BEFORE}:{self.REVISION}", sql=True)

        # THEN
        sql = output.getvalue()
        assert sql.count("ALTER TABLE") == sum(len(columns) for _, columns in self._columns())
        assert sql.index("SET LOCAL lock_timeout = '5s'") < sql.index("ALTER TABLE")
        assert sql.rindex("ALTER TABLE") < sql.index("SET LOCAL lock_timeout TO DEFAULT")

    def test_the_migrated_schema_matches_the_models(self, postgresql, monkeypatch):
        """
        GIVEN a database migrated to head
        WHEN ``alembic check`` compares it with the models
        THEN it finds no difference, so no timestamp column was left without a time zone
        """
        # GIVEN
        config, engine = self._migrated(postgresql, monkeypatch, "head")
        engine.dispose()

        # WHEN / THEN: check raises when it finds a difference
        command.check(config)


class TestMigrationsKeepAppLoggers:
    """Running Alembic in process leaves the application's own loggers working."""

    def test_an_api_logger_created_before_a_migration_still_emits(self, postgresql, monkeypatch):
        """
        GIVEN an api.* logger that already exists when Alembic runs
        WHEN a migration runs through the project's alembic.ini
        THEN the logger still emits afterwards

        migrations/env.py hands alembic.ini to logging.config.fileConfig, which by
        default disables every logger that exists at that moment and is not named in
        the file. The app's loggers are created at import time, so a migration run
        in the test process used to silence them for the rest of the session.
        """
        # GIVEN
        url = _url(postgresql)
        monkeypatch.setenv("ALEMBIC_DATABASE_URL", url)
        records: list[logging.LogRecord] = []

        class _Collector(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                records.append(record)

        logger = logging.getLogger("api.test_migration_logging_probe")
        handler = _Collector()
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False

        try:
            # WHEN
            command.upgrade(Config("alembic.ini"), "b1d9f4a2c7e3")
            logger.info("emitted after the migration")
        finally:
            logger.removeHandler(handler)
            logger.propagate = True

        # THEN
        assert [record.getMessage() for record in records] == ["emitted after the migration"]

"""Tests for the evaluation fixture seeder (in-memory SQLite, no network)."""

import json
from pathlib import Path
from uuid import UUID

import pytest
from sqlmodel import Session, select

from api.auth.password import verify_password
from api.config import Environment, Settings
from api.data.example_project import EXAMPLE_EXPERTS
from api.db.models import CalculationResult, ExpertOpinion, Project, User
from examples.utils.data_loading import load_data_from_txt
from src.calculators.become_calculator import BeCoMeCalculator
from tests.shared.database import sqlite_engine
from tests.shared.helpers import insert_demo_experts
from tests.shared.scripts import load_script

ROOT = Path(__file__).resolve().parents[4]

seed = load_script("scripts/assistant/seed_eval_fixtures.py")

# A throwaway value, joined at import so no literal in the file looks like a credential.
PASSWORD = "-".join(["eval", "pw", "for", "tests"])


def _settings(environment: Environment, database_url: str, railway: str | None = None) -> Settings:
    """Settings built without validation, so the real `.env` never leaks in."""
    return Settings.model_construct(
        environment=environment,
        database_url=database_url,
        railway_environment_name=railway,
        testing=False,
    )


def _row_counts(session: Session) -> list[int]:
    """Row counts of the tables a seed run writes to."""
    return [len(session.exec(select(model)).all()) for model in (User, Project, ExpertOpinion)]


@pytest.fixture
def engine():
    """In-memory SQLite engine with all tables created and no demo pool."""
    with sqlite_engine() as eng:
        yield eng


@pytest.fixture
def session(engine):
    """Session on the in-memory engine."""
    with Session(engine) as db_session:
        yield db_session


@pytest.fixture
def run_main(engine, monkeypatch, capsys):
    """Run `main` against the in-memory engine under the local dev profile."""
    monkeypatch.setattr(seed, "get_settings", lambda: _settings(Environment.DEV, "sqlite://"))
    monkeypatch.setattr(seed, "get_engine", lambda: engine)
    monkeypatch.setattr(seed, "create_db_and_tables", lambda: None)

    def run(*args: str):
        code = seed.main(list(args))
        return code, capsys.readouterr()

    return run


class TestCheckTarget:
    """The seeder only ever touches a local database under the dev profile."""

    @pytest.mark.parametrize(
        "database_url",
        [
            "sqlite:///./become.db",
            "sqlite://",
            "postgresql+psycopg://u@127.0.0.1:5432/db",
            "postgresql+psycopg://u@localhost/db",
        ],
    )
    def test_accepts_dev_profile_on_a_local_database(self, database_url):
        """
        GIVEN the dev profile and a SQLite or loopback database
        WHEN the target is checked
        THEN no error is raised
        """
        seed.check_target(_settings(Environment.DEV, database_url))

    @pytest.mark.parametrize(
        ("environment", "database_url", "railway"),
        [
            (Environment.TEST, "sqlite://", None),
            (Environment.PROD, "sqlite://", None),
            (Environment.DEV, "postgresql+psycopg://u@db.example.com/db", None),
            (Environment.DEV, "postgresql+psycopg://u@127.0.0.1/db?host=db.example.com", None),
            (Environment.DEV, "sqlite://", "dev"),
        ],
    )
    def test_refuses_anything_deployed_or_remote(self, environment, database_url, railway):
        """
        GIVEN a deployed profile, a remote host, or a Railway process
        WHEN the target is checked
        THEN it is refused with UnsafeTargetError
        """
        with pytest.raises(seed.UnsafeTargetError):
            seed.check_target(_settings(environment, database_url, railway))

    def test_main_exits_2_and_never_opens_the_database(self, monkeypatch, capsys):
        """
        GIVEN settings for a deployed database
        WHEN main runs
        THEN it exits with 2, says why on stderr, and never asks for an engine
        """
        monkeypatch.setattr(
            seed,
            "get_settings",
            lambda: _settings(Environment.PROD, "postgresql+psycopg://u@db.example.com/db"),
        )

        def boom():
            raise AssertionError("engine requested for a refused target")

        monkeypatch.setattr(seed, "get_engine", boom)

        code = seed.main([])

        captured = capsys.readouterr()
        assert code == 2
        assert "refus" in captured.err.lower()
        assert captured.out == ""


class TestSeedFixtures:
    """What a run leaves in the database."""

    def test_creates_one_activated_owner(self, session):
        """
        GIVEN an empty database
        WHEN the fixtures are seeded
        THEN one verified, non-demo owner exists with the given password
        """
        seed.seed_fixtures(session, PASSWORD)

        owner = session.exec(select(User).where(User.email == seed.OWNER_EMAIL)).one()
        assert owner.email_verified_at is not None
        assert owner.is_demo is False
        assert verify_password(PASSWORD, owner.hashed_password)

    def test_example_project_has_the_thirteen_floods_experts(self, session):
        """
        GIVEN an empty database without the demo pool
        WHEN the fixtures are seeded
        THEN the owner has the example project with 13 expert opinions
        """
        outcome = seed.seed_fixtures(session, PASSWORD)

        example = next(p for p in outcome.payload["projects"] if p["key"] == "example")
        project = session.get(Project, UUID(example["id"]))
        assert project is not None
        assert project.is_example is True
        assert example["expert_count"] == len(EXAMPLE_EXPERTS) == 13
        assert example["result"]["num_experts"] == 13

    def test_pendlers_result_equals_the_calculator_on_the_case_data(self, session):
        """
        GIVEN the pendlers case file
        WHEN the fixtures are seeded
        THEN the stored result equals what the calculator gives for that data
        """
        outcome = seed.seed_fixtures(session, PASSWORD)

        opinions, _ = load_data_from_txt(str(ROOT / "examples" / "data" / "pendlers_case.txt"))
        expected = BeCoMeCalculator().calculate_compromise(opinions)
        projects = {p["key"]: p for p in outcome.payload["projects"]}
        pendlers = projects["pendlers"]
        result = pendlers["result"]
        assert pendlers["expert_count"] == len(opinions) == 22
        assert result["best_compromise"]["lower"] == expected.best_compromise.lower_bound
        assert result["best_compromise"]["peak"] == expected.best_compromise.peak
        assert result["best_compromise"]["upper"] == expected.best_compromise.upper_bound
        assert result["best_compromise"]["centroid"] == expected.best_compromise.centroid
        assert result["max_error"] == expected.max_error
        assert result["num_experts"] == expected.num_experts
        assert pendlers["name"] != projects["example"]["name"]

    def test_each_result_carries_the_readings_of_its_numbers(self, session):
        """
        GIVEN an empty database
        WHEN the fixtures are seeded
        THEN each result has the agreement level of its max error, and only the pendlers
            project, whose scale has no unit, has a verdict
        """
        outcome = seed.seed_fixtures(session, PASSWORD)

        readings = {
            p["key"]: (
                p["result"]["likert_value"],
                p["result"]["likert_decision"],
                p["result"]["agreement_level"],
            )
            for p in outcome.payload["projects"]
        }
        assert readings == {
            "example": (None, None, "moderate"),
            "pendlers": (25, "Rather disagree", "moderate"),
        }

    def test_the_readings_come_from_the_compromise_and_the_max_error(self):
        """
        GIVEN a result whose compromise, mean and median would each read as another verdict,
            with a max error of 2 percent of the scale
        WHEN its payload is built
        THEN the verdict is the one of the compromise and the agreement is high
        """
        project = Project(name="Readings", scale_min=0.0, scale_max=100.0, scale_unit="")
        result = CalculationResult(
            best_compromise_lower=25.0,
            best_compromise_peak=30.0,
            best_compromise_upper=35.0,
            arithmetic_mean_lower=50.0,
            arithmetic_mean_peak=55.0,
            arithmetic_mean_upper=60.0,
            median_lower=75.0,
            median_peak=80.0,
            median_upper=85.0,
            max_error=2.0,
            num_experts=3,
        )

        payload = seed._result_payload(project, result)

        assert payload["likert_value"] == 25
        assert payload["agreement_level"] == "high"

    def test_second_run_changes_nothing(self, session):
        """
        GIVEN fixtures that were seeded once
        WHEN they are seeded again
        THEN no row is added, the ids are the same and nothing is reported as created
        """
        first = seed.seed_fixtures(session, PASSWORD)
        counts = _row_counts(session)

        second = seed.seed_fixtures(session, None)

        assert _row_counts(session) == counts
        assert second.payload["user"] == first.payload["user"]
        assert [p["id"] for p in second.payload["projects"]] == [
            p["id"] for p in first.payload["projects"]
        ]
        assert first.created == {"user", "example", "pendlers"}
        assert second.created == set()

    def test_interrupted_pendlers_run_is_completed_by_the_next_one(self, engine, monkeypatch):
        """
        GIVEN a first run that failed at the 10th pendlers opinion
        WHEN the fixtures are seeded again in a new session
        THEN the project is completed: 22 opinions, a result, and the full payload
        """
        real = seed.OpinionService.upsert_opinion
        calls = []

        def flaky(self, *args, **kwargs):
            calls.append(1)
            if len(calls) == 10:
                raise RuntimeError("interrupted")
            return real(self, *args, **kwargs)

        with monkeypatch.context() as patched:
            patched.setattr(seed.OpinionService, "upsert_opinion", flaky)
            with Session(engine) as first, pytest.raises(RuntimeError):
                seed.seed_fixtures(first, PASSWORD)

        with Session(engine) as second:
            outcome = seed.seed_fixtures(second, None)

            pendlers = next(p for p in outcome.payload["projects"] if p["key"] == "pendlers")
            assert pendlers["expert_count"] == pendlers["result"]["num_experts"] == 22
            assert len(second.exec(select(Project)).all()) == 2

    def test_existing_demo_pool_is_reused(self, session):
        """
        GIVEN a database that already carries the demo pool (as after the migration)
        WHEN the fixtures are seeded
        THEN the pool is not duplicated
        """
        insert_demo_experts(session)

        seed.seed_fixtures(session, PASSWORD)

        pool = [u.email for u in session.exec(select(User)).all() if u.email.endswith(".invalid")]
        assert len(pool) == len(set(pool)) == len(EXAMPLE_EXPERTS)


class TestMain:
    """The command line: JSON on stdout, secrets handled with care."""

    def test_prints_the_documented_json_shape(self, run_main):
        """
        GIVEN a fresh database
        WHEN main runs with a password
        THEN stdout is one JSON document with the documented keys
        """
        code, captured = run_main("--password", PASSWORD)

        payload = json.loads(captured.out)
        assert code == 0
        assert set(payload) == {"user", "projects"}
        assert set(payload["user"]) == {"id", "email"}
        assert payload["user"]["email"] == seed.OWNER_EMAIL
        assert [p["key"] for p in payload["projects"]] == ["example", "pendlers"]
        for project in payload["projects"]:
            assert set(project) == {"key", "id", "name", "expert_count", "result"}
            assert set(project["result"]) == {
                "best_compromise",
                "arithmetic_mean",
                "median",
                "max_error",
                "num_experts",
                "agreement_level",
                "likert_value",
                "likert_decision",
            }
            assert set(project["result"]["best_compromise"]) == {
                "lower",
                "peak",
                "upper",
                "centroid",
            }

    def test_output_option_writes_the_same_json_to_a_file(self, run_main, tmp_path):
        """
        GIVEN --output pointing at a file
        WHEN main runs
        THEN the file holds the JSON and stdout does not
        """
        target = tmp_path / "fixtures.json"

        code, captured = run_main("--password", PASSWORD, "--output", str(target))

        written = json.loads(target.read_text(encoding="utf-8"))
        assert code == 0
        assert captured.out == ""
        assert written["user"]["email"] == seed.OWNER_EMAIL
        assert [p["key"] for p in written["projects"]] == ["example", "pendlers"]

    def test_output_option_creates_the_missing_parent_directory(self, run_main, tmp_path):
        """
        GIVEN --output inside a directory that does not exist yet
        WHEN main runs
        THEN the directory is created and the file written
        """
        target = tmp_path / "nested" / "dir" / "fixtures.json"

        code, _ = run_main("--password", PASSWORD, "--output", str(target))

        assert code == 0
        assert target.is_file()

    def test_prompted_password_opens_the_account_and_is_asked_once(
        self, run_main, session, monkeypatch
    ):
        """
        GIVEN no password argument and no owner account yet
        WHEN main runs twice
        THEN the first run asks for the password once and it opens the account, the password
            reaches neither stdout nor stderr, and the second run does not ask again and
            reports the fixtures as already present
        """
        prompts: list[str] = []

        def answer(prompt: str) -> str:
            prompts.append(prompt)
            return PASSWORD

        monkeypatch.setattr(seed.getpass, "getpass", answer)

        _, first = run_main()
        _, second = run_main()

        owner = session.exec(select(User).where(User.email == seed.OWNER_EMAIL)).one()
        assert prompts == [f"Password for {seed.OWNER_EMAIL}: "]
        assert verify_password(PASSWORD, owner.hashed_password)
        for stream in (first.out, first.err, second.out, second.err):
            assert PASSWORD not in stream
        assert "already present" in second.err

    def test_empty_password_refuses_and_creates_no_account(self, run_main, session, monkeypatch):
        """
        GIVEN no password argument and a prompt answered with nothing
        WHEN main runs
        THEN it exits with 2, says so on stderr, and no owner account exists
        """
        monkeypatch.setattr(seed.getpass, "getpass", lambda prompt: "")

        code, captured = run_main()

        assert code == 2
        assert "Refusing to seed" in captured.err
        assert captured.out == ""
        assert session.exec(select(User)).all() == []

    def test_no_terminal_refuses_and_creates_no_account(self, run_main, session, monkeypatch):
        """
        GIVEN no password argument and no terminal to prompt on (stdin at EOF)
        WHEN main runs
        THEN it exits with 2, says so on stderr instead of failing with a traceback, and
            no owner account exists
        """

        def no_terminal(prompt: str) -> str:
            raise EOFError

        monkeypatch.setattr(seed.getpass, "getpass", no_terminal)

        code, captured = run_main()

        assert code == 2
        assert "Refusing to seed" in captured.err
        assert "--password" in captured.err
        assert captured.out == ""
        assert session.exec(select(User)).all() == []

"""Tests for the log field names a record may not carry, and for the check of every record."""

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from typing import NamedTuple

import pytest
from pydantic import BaseModel

from api.config import Settings
from tests.guards import log_field_guard
from tests.guards.log_field_guard import (
    ALLOWED_KEYS,
    FORBIDDEN_KEY_PARTS,
    ORDINARY_WORDS,
    forbidden_paths,
    is_forbidden,
    names_forbidden_part,
    take_violations,
)

pytest_plugins = ["pytester"]

_INNER_ARGS = ("-p", "no:cacheprovider", "-o", "asyncio_default_fixture_loop_scope=function")
_CONFTEST = (
    "from tests.conftest import _no_forbidden_log_field, pytest_sessionfinish  # noqa: F401\n"
)

# An xdist worker reports a failed run to its controller through session.shouldfail.
_SHOW_SHOULDFAIL = """
def pytest_sessionfinish(session):
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    reporter.write_line("SHOULDFAIL=" + str(session.shouldfail))
"""


@pytest.fixture(autouse=True)
def _forget_deliberate_violations() -> Iterator[None]:
    """Drop the violations these tests cause, so the root check sees only real ones.

    The root fixture is torn down after this one, so it finds only what was there before the
    test: a violation of a module or session fixture is still reported.

    :yield: Control to the test.
    """
    before = take_violations()
    yield
    take_violations()
    log_field_guard.violations.extend(before)


@dataclass
class _Account:
    email: str


class _Row(NamedTuple):
    token: str


class _Held(NamedTuple):
    held: object


class _Named(_Held):
    """A subclass with an empty ``__dict__`` beside the values of the tuple."""


@dataclass(slots=True)
class _Slots:
    held: object


class _PropertyRow(tuple):
    """Like a database row: ``_fields`` is a property, so the class names no field."""

    __slots__ = ()

    @property
    def _fields(self) -> tuple[str, ...]:
        return ("held",)


class _Model(BaseModel):
    phone: str


@dataclass
class _Lazy:
    held: object

    def __getattr__(self, name: str) -> object:
        raise RuntimeError(f"{name} was loaded")


def _spellings(part: str) -> list[str]:
    """Return the ways a field can spell a part: joined by ``_``, ``-``, capitals or nothing."""
    words = part.split()
    capitalised = [word.title() for word in words]
    return [
        "_".join(words),
        "-".join(words),
        "".join(words),
        "".join([words[0], *capitalised[1:]]),
        "".join(capitalised),
        "_".join(words).upper(),
        f"x-{'-'.join(words)}",
        f"old_{'_'.join(words)}_value",
        f"{'_'.join(words)}s",
        f"{'_'.join(words)}2",
    ]


class TestFieldNames:
    """Which names a log field may not have."""

    @pytest.mark.parametrize("part", FORBIDDEN_KEY_PARTS)
    def test_a_part_is_found_in_every_spelling(self, part):
        """GIVEN a forbidden part, WHEN a field spells it in each common way, THEN each is refused."""
        assert [key for key in _spellings(part) if not is_forbidden(key)] == []

    @pytest.mark.parametrize("part", FORBIDDEN_KEY_PARTS)
    def test_a_part_is_found_inside_a_compound_word(self, part):
        """GIVEN a part, WHEN a longer word contains it, THEN the name is refused."""
        assert is_forbidden(f"user{part.replace(' ', '')}")

    @pytest.mark.parametrize(
        "key",
        [
            "apikey",
            "api-key",
            "x-api-key",
            "access_key",
            "s3AccessKeyId",
            "private_key",
            "auth_header",
            "passWord",
            "JWTValue",
            "userName",
            "e-mail",
            "user_e_mail",
            "phonenumber",
            "Set-Cookie",
            "totp_code",
            "otpauth_url",
            "OTPs",
            "OTPcode",
            "PHONEs",
            "mobilephone",
            "telephone",
            "session_identifier",
            "session_IDs",
            "jsession_id",
            "openapi_key",
            "api_keyid",
            "footprint_otp",
        ],
    )
    def test_a_name_that_carries_a_secret_or_an_identifier_is_refused(self, key):
        """GIVEN a known spelling of a credential or an identifier, WHEN it is read, THEN it is refused."""
        assert is_forbidden(key)

    @pytest.mark.parametrize(
        "key",
        [
            "footprint",
            "microphone",
            "hotpath_ms",
            "robot_path",
            "welcome_mail_sent",
            "key",
            "key_prefix",
            "session_count",
            "auth_flow",
            "api_version",
            "user_id",
            "event",
            "",
        ],
    )
    def test_a_name_that_only_looks_like_a_part_passes(self, key):
        """GIVEN a name with only the letters or one word of a part, WHEN it is read, THEN it passes."""
        assert not is_forbidden(key)

    @pytest.mark.parametrize("word", ORDINARY_WORDS)
    def test_every_ordinary_word_holds_a_part(self, word):
        """GIVEN an ordinary word, WHEN it is searched, THEN a part is in it, so no entry is idle."""
        assert any(part in word for part in FORBIDDEN_KEY_PARTS)
        assert not is_forbidden(word)

    def test_every_allowed_name_would_be_refused_without_its_entry(self):
        """GIVEN ALLOWED_KEYS, WHEN each name is matched, THEN a part matches it, so no entry is idle."""
        assert [key for key in sorted(ALLOWED_KEYS) if not names_forbidden_part(key)] == []


class TestForbiddenPaths:
    """Where in the fields of a record a forbidden name is found."""

    @pytest.mark.parametrize(
        ("fields", "paths"),
        [
            ({"password": 1}, ["password"]),
            ({"context": {"password": 1}}, ["context.password"]),
            ({"context": {"a": {"b": {"token": 1}}}}, ["context.a.b.token"]),
            ({"sources": [{"n": 1}, {"email": 1}]}, ["sources[].email"]),
            ({"pair": ({"cookie": 1},)}, ["pair[].cookie"]),
            ({"rows": {"a": {"cookie": 1}}.values()}, ["rows[].cookie"]),
            ({"token": {"secret": 1}}, ["token", "token.secret"]),
            ({"user": _Account(email="x")}, ["user.email"]),
            ({"users": [_Row("x")]}, ["users[].token"]),
            ({"user": _Named({"otp": 1})}, ["user.held.otp", "user[].otp"]),
            ({"row": _PropertyRow([{"otp": 1}])}, ["row[].otp"]),
            ({"user": _Slots({"otp": 1})}, ["user.held.otp"]),
            ({"user": _Model(phone="x")}, ["user.phone"]),
            ({"event": "password", "names": ["email"], "email_hash": "x"}, []),
            ({1: {"otp": 1}}, ["1.otp"]),
        ],
    )
    def test_a_name_is_found_at_every_depth_and_a_value_is_not_read(self, fields, paths):
        """GIVEN nested fields, WHEN they are walked, THEN each forbidden name is listed by its path."""
        assert list(forbidden_paths(fields)) == paths

    def test_a_value_that_holds_itself_is_read_once(self):
        """GIVEN a list and an object that hold themselves, WHEN they are walked, THEN the walk ends."""
        rows: list[object] = [{"token": 1}]
        rows.append(rows)
        slot = _Slots(rows)
        rows.append(slot)

        found = set(forbidden_paths({"rows": rows, "slot": slot}))

        assert {"rows[].token", "slot.held[].token"} <= found

    def test_a_field_that_is_not_loaded_is_not_read(self):
        """GIVEN a field that loads on access, WHEN the object is walked, THEN it stays unloaded."""
        lazy = _Lazy(1)
        del lazy.__dict__["held"]

        assert list(forbidden_paths({"user": lazy})) == []


class TestEmittedRecords:
    """The check that runs on every record while the tests run."""

    @pytest.mark.parametrize("name", ["api", "api.security", "api.some.module"])
    @pytest.mark.parametrize("level", [logging.DEBUG, logging.INFO, logging.ERROR])
    def test_a_nested_name_the_source_does_not_show_is_recorded(self, name, level):
        """GIVEN a value built elsewhere, WHEN an ``api`` logger emits it at any level, THEN it is recorded."""
        payload = dict([("pass" + "word", "x")])

        logging.getLogger(name).log(level, "m", extra={"event": "x", "context": payload})

        assert take_violations() == [f"{name}: context.password"]
        assert take_violations() == []

    def test_a_record_is_emitted_before_any_test_opens_the_logger(self, monkeypatch):
        """GIVEN a fresh ``api`` logger, WHEN the check is installed, THEN a DEBUG record is checked."""
        monkeypatch.setattr(logging.Logger, "makeRecord", logging.Logger.makeRecord)
        monkeypatch.delattr(logging.Logger, log_field_guard._INSTALLED_MARK)
        logging.getLogger("api").setLevel(logging.WARNING)

        log_field_guard.install()
        once = logging.Logger.makeRecord
        log_field_guard.install()
        logging.getLogger("api.x").debug("m", extra={"token": "x"})

        assert take_violations() == ["api.x: token"]
        assert logging.Logger.makeRecord is once

    def test_an_app_built_in_a_test_keeps_the_debug_records(self):
        """GIVEN the environment of a test run, WHEN settings load, THEN the level is DEBUG."""
        assert Settings().log_level == "DEBUG"

    @pytest.mark.parametrize("name", ["apiary", "httpx", "tests"])
    def test_a_logger_outside_the_api_tree_is_not_checked(self, name):
        """GIVEN another logger, WHEN it emits a forbidden name, THEN nothing is recorded."""
        logging.getLogger(name).error("m", extra={"password": "x"})

        assert take_violations() == []

    def test_a_test_whose_code_emits_a_forbidden_field_fails(self, pytester):
        """GIVEN one bad and one clean test, WHEN they run, THEN only the bad one fails, with the path."""
        pytester.makeconftest(_CONFTEST)
        pytester.makepyfile(
            """
            import logging

            def test_bad():
                try:
                    logging.getLogger("api.x").info("m", extra={"context": {"token": 1}})
                except Exception:
                    pass

            def test_clean():
                logging.getLogger("api.x").info("m", extra={"event": "x"})
            """
        )

        result = pytester.runpytest_inprocess(*_INNER_ARGS)

        result.assert_outcomes(passed=2, errors=1)
        result.stdout.fnmatch_lines(["*forbidden log field(s): api.x: context.token*"])

    def test_a_test_that_raises_the_level_does_not_blind_the_next(self, pytester):
        """GIVEN a test that leaves WARNING, WHEN the next logs a bad DEBUG field, THEN that one fails."""
        pytester.makeconftest(_CONFTEST)
        pytester.makepyfile(
            """
            import logging

            def test_first():
                logging.getLogger("api").setLevel(logging.WARNING)

            def test_second():
                logging.getLogger("api.x").debug("m", extra={"token": 1})
            """
        )

        result = pytester.runpytest_inprocess(*_INNER_ARGS)

        result.assert_outcomes(passed=2, errors=1)

    def test_a_forbidden_field_emitted_after_the_last_test_fails_the_run(self, pytester):
        """GIVEN a session fixture that logs at teardown, WHEN the run ends, THEN the run fails."""
        pytester.makeconftest(_CONFTEST)
        pytester.syspathinsert()
        pytester.makepyfile(plug=_SHOW_SHOULDFAIL)
        pytester.makepyfile(
            """
            import logging
            import pytest

            @pytest.fixture(scope="session", autouse=True)
            def _late():
                yield
                logging.getLogger("api.x").info("m", extra={"secret": 1})

            def test_ok():
                pass
            """
        )

        result = pytester.runpytest_inprocess(*_INNER_ARGS, "-p", "plug")

        assert result.ret == pytest.ExitCode.TESTS_FAILED
        result.stdout.fnmatch_lines(["SHOULDFAIL=forbidden log field(s) outside a test: *secret*"])

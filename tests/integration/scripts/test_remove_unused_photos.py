"""Tests for the script that removes unused photos (SQLite and an S3 client in memory)."""

import logging
import sys
import warnings
from datetime import timedelta
from uuid import UUID

import pytest
from sqlmodel import Session

from api.db.models import User
from tests.shared.database import sqlite_engine
from tests.shared.fake_s3 import FakeS3Client, fake_bucket_storage
from tests.shared.scripts import load_script

script = load_script("scripts/remove_unused_photos.py")

OLD = timedelta(hours=30)


@pytest.fixture
def engine():
    with sqlite_engine() as eng:
        yield eng


@pytest.fixture
def bucket():
    return FakeS3Client()


@pytest.fixture
def run(engine, bucket, monkeypatch, capsys):
    """Run the script and return its exit code and output."""
    storage = fake_bucket_storage(bucket)
    monkeypatch.setattr(script, "get_engine", lambda: engine)
    monkeypatch.setattr(script, "get_storage_service", lambda: storage)

    def invoke(*arguments: str) -> tuple[int, str]:
        try:
            code = script.main(list(arguments))
        finally:
            logging.disable(logging.NOTSET)
        captured = capsys.readouterr()
        return code, captured.out + captured.err

    return invoke


def _account(engine, photo_url: str | None = None) -> UUID:
    with Session(engine) as session:
        user = User(email="", hashed_password="x", first_name="P", last_name="Q")
        user.email = f"{user.id}@example.com"
        user.photo_url = photo_url
        session.add(user)
        session.commit()
        return user.id


def _used(engine, bucket: FakeS3Client, *, age: timedelta = OLD) -> str:
    """An object that an account names."""
    key = f"profiles/used-{len(bucket.objects)}/photo.jpg"
    bucket.store(key, age=age)
    _account(engine, key)
    return key


def _unused(bucket: FakeS3Client, *, age: timedelta = OLD) -> str:
    key = f"profiles/gone-{len(bucket.objects)}/photo.jpg"
    bucket.store(key, age=age)
    return key


def test_a_dry_run_removes_nothing(engine, bucket, run):
    # GIVEN
    _used(engine, bucket)
    _unused(bucket)
    _unused(bucket, age=timedelta(minutes=5))
    _account(engine, "profiles/nowhere/photo.jpg")
    _account(engine)
    before = dict(bucket.objects)

    # WHEN
    code, output = run()

    # THEN
    assert code == 0
    assert output == (
        "dry run, nothing removed\nin_use: 1\nrecent: 1\nunused: 1\nmissing: 1\nfailed: 0\n"
        "accounts name photos that are not stored: check the database and the bucket; "
        "--apply needs --force\n"
    )
    assert bucket.objects == before
    assert bucket.batches == []


def test_apply_removes_only_old_unused_objects(engine, bucket, run):
    # GIVEN listings of two keys a page, and an object outside the photos
    bucket.page_size = 2
    used = [_used(engine, bucket), _used(engine, bucket, age=timedelta(minutes=5))]
    unused = [_unused(bucket) for _ in range(2)]
    recent = _unused(bucket, age=timedelta(hours=23))
    bucket.store("exports/report.pdf", age=OLD)

    # WHEN
    code, output = run("--apply")

    # THEN
    assert code == 0
    assert output == "in_use: 2\nrecent: 1\nremoved: 2\nmissing: 0\nfailed: 0\n"
    assert set(bucket.objects) == {*used, recent, "exports/report.pdf"}
    assert sorted(bucket.batches[0]) == sorted(unused)

    # WHEN it runs again
    code, output = run("--apply")

    # THEN
    assert code == 0
    assert "removed: 0\n" in output
    assert len(bucket.batches) == 1


@pytest.mark.parametrize(("hours", "removed"), [("29", 1), ("31", 0)])
def test_the_age_limit_is_an_option(engine, bucket, run, hours, removed):
    _used(engine, bucket)
    _unused(bucket)

    code, output = run("--apply", "--older-than-hours", hours)

    assert code == 0
    assert f"removed: {removed}\n" in output
    assert len(bucket.objects) == 2 - removed


def test_an_age_limit_under_an_hour_is_refused(engine, bucket, run):
    _used(engine, bucket)
    _unused(bucket, age=timedelta(minutes=5))

    with pytest.raises(SystemExit) as exit_info:
        run("--apply", "--older-than-hours", "0")

    assert exit_info.value.code == 2
    assert len(bucket.objects) == 2


@pytest.mark.parametrize(("arguments", "outcome"), [([], "unused"), (["--apply"], "removed")])
def test_an_object_recorded_after_the_listing_stays(engine, bucket, run, arguments, outcome):
    # GIVEN an old object that an account starts to name once the bucket is listed
    _used(engine, bucket)
    late = _unused(bucket)
    bucket.after_list = lambda: _account(engine, late)

    # WHEN
    code, output = run(*arguments)

    # THEN
    assert code == 0
    assert f"in_use: 2\nrecent: 0\n{outcome}: 0\n" in output
    assert late in bucket.objects


def test_the_rows_are_read_again_before_each_batch(engine, bucket, run, monkeypatch):
    # GIVEN batches of one, and an account that names the second object during the first batch
    monkeypatch.setattr(script, "_BATCH_SIZE", 1)
    _used(engine, bucket)
    first, second = sorted([_unused(bucket), _unused(bucket)])
    bucket.after_delete = lambda: _account(engine, second)

    # WHEN
    code, output = run("--apply", "--force")

    # THEN
    assert code == 0
    assert "in_use: 2\nrecent: 0\nremoved: 1\n" in output
    assert first not in bucket.objects
    assert second in bucket.objects
    assert bucket.batches == [[first]]


@pytest.mark.parametrize("in_use", [0, 1])
def test_more_unused_than_used_objects_need_force(engine, bucket, run, in_use):
    # GIVEN a bucket that the database may not belong to
    used = [_used(engine, bucket) for _ in range(in_use)]
    _unused(bucket)
    _unused(bucket)

    # WHEN/THEN the dry run says so, the removal is refused, and --force overrides it
    code, output = run()
    assert (code, "--apply needs --force\n" in output) == (0, True)
    code, output = run("--apply")
    assert code == 1
    assert output.startswith("refused: more objects are unused than in use")
    assert len(bucket.objects) == in_use + 2
    code, output = run("--apply", "--force")
    assert (code, "removed: 2\n" in output) == (0, True)
    assert list(bucket.objects) == used


def test_an_empty_bucket_is_not_refused(engine, run):
    _account(engine)

    assert run("--apply") == (0, "in_use: 0\nrecent: 0\nremoved: 0\nmissing: 0\nfailed: 0\n")


def test_an_empty_bucket_that_accounts_name_is_refused(engine, run):
    _account(engine, "profiles/elsewhere/photo.jpg")

    code, output = run()
    assert (code, "--apply needs --force\n" in output) == (0, True)
    code, output = run("--apply")
    assert code == 1
    assert output.startswith("refused: accounts name photos that are not stored, so ")


def test_a_missing_photo_needs_force(engine, bucket, run):
    # GIVEN a database that names a photo the bucket does not have, as an old copy does
    used = [_used(engine, bucket) for _ in range(3)]
    _account(engine, "profiles/replaced/photo.jpg")
    _unused(bucket)

    # WHEN/THEN
    code, output = run("--apply")
    assert code == 1
    assert output.startswith("refused: accounts name photos that are not stored, so ")
    assert len(bucket.objects) == 4
    code, output = run("--apply", "--force")
    assert (code, "removed: 1\nmissing: 1\n" in output) == (0, True)
    assert list(bucket.objects) == used


@pytest.mark.parametrize("replaced", [False, True], ids=["uploaded", "replaced"])
def test_a_photo_that_changes_during_the_run_is_not_missing(
    engine, bucket, run, monkeypatch, replaced
):
    # GIVEN a photo that is stored and recorded after the listing, and may be replaced again
    _used(engine, bucket)
    _unused(bucket)
    read = script._used_keys

    def upload() -> None:
        bucket.after_list = lambda: None
        bucket.store("profiles/late/first.jpg")
        account = _account(engine, "profiles/late/first.jpg")

        def read_then_replace(source: object) -> set[str]:
            monkeypatch.setattr(script, "_used_keys", read)
            keys = read(source)
            with Session(engine) as session:
                bucket.store("profiles/late/second.jpg")
                session.get_one(User, account).photo_url = "profiles/late/second.jpg"
                session.commit()
            del bucket.objects["profiles/late/first.jpg"]
            return keys

        if replaced:
            monkeypatch.setattr(script, "_used_keys", read_then_replace)

    bucket.after_list = upload

    # WHEN
    code, output = run("--apply")

    # THEN
    assert code == 0
    assert "removed: 1\nmissing: 0\n" in output


def test_a_failed_batch_is_counted_and_the_rest_goes_on(engine, bucket, run, monkeypatch):
    # GIVEN batches of one, and a bucket that refuses one object
    monkeypatch.setattr(script, "_BATCH_SIZE", 1)
    used = _used(engine, bucket)
    refused, _ = sorted([_unused(bucket), _unused(bucket)])
    bucket.refused.add(refused)

    # WHEN
    code, output = run("--apply", "--force")

    # THEN the whole output is counts and a type name: no key or id
    assert code == 1
    assert output == (
        "in_use: 1\nrecent: 0\nremoved: 1\nmissing: 0\nfailed: 1\n"
        "failure types: StorageDeleteError\n"
    )
    assert set(bucket.objects) == {used, refused}


def test_a_database_that_stops_answering_is_counted(engine, bucket, run, monkeypatch):
    # GIVEN batches of one, and accounts that cannot be read for the second one
    monkeypatch.setattr(script, "_BATCH_SIZE", 1)
    _used(engine, bucket)
    _used(engine, bucket)
    first, second = sorted([_unused(bucket), _unused(bucket)])

    def lost(_engine: object) -> set[str]:
        raise ConnectionError(second)

    bucket.after_delete = lambda: monkeypatch.setattr(script, "_used_keys", lost)

    # WHEN
    code, output = run("--apply")

    # THEN what is done is reported, and the object that was not checked stays
    assert code == 1
    assert "removed: 1\nmissing: 0\nfailed: 1\nfailure types: ConnectionError\n" in output
    assert first not in bucket.objects
    assert second in bucket.objects
    assert second not in output


def test_nothing_else_is_printed(engine, bucket, run, monkeypatch):
    """Log records and warnings of the layers below can name accounts and keys."""
    _used(engine, bucket)
    key = _unused(bucket)
    handler = logging.StreamHandler()
    logger = logging.getLogger("api.service.storage")
    monkeypatch.setattr(logger, "handlers", [handler])

    def show(message: Warning, *_args: object, **_kwargs: object) -> None:
        print(message, file=sys.stderr)  # pytest records warnings instead of printing them

    monkeypatch.setattr(warnings, "showwarning", show)

    def noisy() -> None:
        logger.error("deleting %s", key)
        warnings.warn(key, stacklevel=1)

    bucket.after_delete = noisy

    code, output = run("--apply")

    assert code == 0
    assert output == "in_use: 1\nrecent: 0\nremoved: 1\nmissing: 0\nfailed: 0\n"


def test_a_listing_that_fails_is_reported_by_type(engine, bucket, run):
    _used(engine, bucket)
    bucket.broken.add("list_objects_v2")

    assert run("--apply") == (1, "failed: StorageError\n")


def test_a_missing_storage_is_reported(run, monkeypatch):
    monkeypatch.setattr(script, "get_storage_service", lambda: None)

    assert run() == (1, "storage is not configured\n")

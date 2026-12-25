"""Tests for the script that normalises stored photos (SQLite and a storage in memory)."""

import logging
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from PIL import Image
from sqlmodel import Session

from api.db.models import User
from api.services.storage.base import ListedObject, StorageService
from api.services.storage.exceptions import StorageDeleteError, StorageError
from api.services.storage.normalisation import normalise_image
from api.services.user_cache import CachedUserData, InMemoryUserCache
from api.services.user_service import PhotoKeyUnconfirmedError
from api.utils.stored_object import StoredObject
from tests.shared.database import sqlite_engine
from tests.shared.scripts import load_script

script = load_script("scripts/normalise_photos.py")


def _photo(shade: int = 120, size: tuple[int, int] = (16, 8), **options: object) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", size, shade).save(buffer, format="JPEG", **options)
    return buffer.getvalue()


def _turned() -> bytes:
    exif = Image.Exif()
    exif[0x0112] = 6
    return _photo(exif=exif)


class MemoryStorage(StorageService):
    """A bucket in memory that can fail on chosen keys and run code before an upload."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.broken: set[str | None] = set()
        self.before_upload = lambda: None
        self.keeps_objects = False

    def upload(self, content: bytes, content_type: str, user_id: str) -> str:
        self.before_upload()
        key = f"profiles/{user_id}/new-{len(self.objects)}.jpg"
        self.objects[key] = content
        return key

    def open(self, key: str) -> StoredObject | None:
        if key in self.broken:
            raise StorageError(f"Failed to read {key}")
        body = self.objects.get(key)
        return None if body is None else StoredObject(BytesIO(body), "image/jpeg", len(body))

    def delete(self, key: str) -> bool:
        if self.keeps_objects:
            raise StorageDeleteError("Failed to delete file")
        self.objects.pop(key, None)
        return True

    def list_objects(self, prefix: str) -> Iterator[ListedObject]:
        keys = [key for key in self.objects if key.startswith(prefix)]
        return (ListedObject(key, datetime.now(UTC)) for key in keys)

    def delete_many(self, keys: Sequence[str]) -> None:
        for key in keys:
            self.delete(key)


@pytest.fixture
def engine():
    with sqlite_engine() as eng:
        yield eng


@pytest.fixture
def storage():
    return MemoryStorage()


@pytest.fixture
def cache():
    return InMemoryUserCache()


@pytest.fixture
def run(engine, storage, cache, monkeypatch, capsys):
    """Run the script and return its exit code and output."""
    monkeypatch.setattr(script, "get_engine", lambda: engine)
    monkeypatch.setattr(script, "get_storage_service", lambda: storage)
    monkeypatch.setattr(script, "get_user_cache", lambda: cache)

    def invoke(*arguments: str) -> tuple[int, str]:
        try:
            code = script.main(list(arguments))
        finally:
            logging.disable(logging.NOTSET)
        return code, capsys.readouterr().out

    return invoke


def _account(engine, storage: MemoryStorage, content: bytes | None) -> UUID:
    """An account whose photo key leads to ``content``, or to nothing when that is None."""
    with Session(engine) as session:
        user = User(email="", hashed_password="x", first_name="P", last_name="Q")
        user.email = f"{user.id}@example.com"
        user.photo_url = f"profiles/{user.id}/old.jpg"
        if content is not None:
            storage.objects[user.photo_url] = content
        session.add(user)
        session.commit()
        return user.id


def _key(engine, user_id: UUID) -> str:
    with Session(engine) as session:
        return session.get_one(User, user_id).photo_url or ""


def test_a_dry_run_writes_nothing(engine, storage, run):
    user_id = _account(engine, storage, _turned())
    before = (dict(storage.objects), _key(engine, user_id))

    code, output = run()

    assert code == 0
    assert "to_normalise: 1" in output
    assert (storage.objects, _key(engine, user_id)) == before


def test_apply_replaces_a_photo_once(engine, storage, cache, run):
    # GIVEN a photo that has to be turned, one to rewrite only, and one that is clean
    turned = _account(engine, storage, _turned())
    rewritten = _account(engine, storage, _photo(comment=b"note"))
    clean = _account(engine, storage, _photo())
    with Session(engine) as session:
        cache.set(CachedUserData.from_user(session.get_one(User, turned)), 60)

    # WHEN
    code, output = run("--apply")

    # THEN
    assert code == 0
    assert "normalised: 2\nalready_normal: 1\n" in output
    assert sorted(storage.objects) == sorted(
        _key(engine, one) for one in (turned, rewritten, clean)
    )
    assert _key(engine, clean).endswith("old.jpg")
    with Image.open(BytesIO(storage.objects[_key(engine, turned)])) as image:
        assert image.size == (8, 16)
    assert cache.get(turned) is None
    assert "normalised: 0\nalready_normal: 3\n" in run("--apply")[1]


def test_a_photo_changed_meanwhile_is_left_to_its_owner(engine, storage, run):
    # GIVEN an owner who uploads another photo while the script stores its own
    user_id = _account(engine, storage, _turned())
    newer = f"profiles/{user_id}/newer.jpg"

    def upload_of_the_owner() -> None:
        storage.objects[newer] = _photo()
        with Session(engine) as session:
            session.get_one(User, user_id).photo_url = newer
            session.commit()

    storage.before_upload = upload_of_the_owner

    # WHEN
    code, output = run("--apply")

    # THEN
    assert code == 0
    assert "changed_meanwhile: 1" in output
    assert _key(engine, user_id) == newer
    assert not any("new-" in key for key in storage.objects)


def test_one_bad_photo_does_not_stop_the_rest(engine, storage, run):
    # GIVEN
    bad = [
        _account(engine, storage, content)
        for content in (None, b"not a picture", _photo()[:-100] + b"\xff\xdb\xff\xff", _turned())
    ]
    storage.broken.add(_key(engine, bad[-1]))
    good = _account(engine, storage, _turned())

    # WHEN
    code, output = run("--apply")

    # THEN
    assert code == 1
    assert "normalised: 1\n" in output
    assert "missing: 1\nunreadable: 2\nfailed: 1\n" in output
    assert output.endswith("failure types: StorageError\n")
    assert "new-" in _key(engine, good)
    assert not any(str(user_id) in output for user_id in [*bad, good])
    assert "profiles/" not in output and "example.com" not in output


@pytest.mark.parametrize(
    ("target", "replacement", "failure"),
    [
        (script, ("normalise_image", lambda *_: _photo()[:-2]), "failed"),
        (script, ("normalise_image", lambda *_: _photo(20)), "VerificationError"),
        (
            script.UserService,
            ("replace_photo_key", MagicMock(side_effect=RuntimeError)),
            "RuntimeError",
        ),
    ],
    ids=["copy-does-not-decode", "copy-shows-something-else", "commit-fails"],
)
def test_a_failure_leaves_the_old_photo(
    engine, storage, run, monkeypatch, target, replacement, failure
):
    user_id = _account(engine, storage, _photo(comment=b"note"))
    monkeypatch.setattr(target, *replacement)

    code, output = run("--apply")

    assert code == 1
    assert failure in output
    assert list(storage.objects) == [_key(engine, user_id)]
    assert _key(engine, user_id).endswith("old.jpg")


@pytest.mark.parametrize(
    ("swap", "points_at"),
    [
        (None, "new-"),
        (MagicMock(side_effect=RuntimeError), "old.jpg"),
        (MagicMock(return_value=None), "old.jpg"),
    ],
    ids=["old-object", "new-object-after-a-failure", "new-object-of-a-changed-account"],
)
def test_an_object_that_stays_is_counted(engine, storage, run, monkeypatch, swap, points_at):
    user_id = _account(engine, storage, _photo(comment=b"note"))
    storage.keeps_objects = True
    if swap is not None:
        monkeypatch.setattr(script.UserService, "replace_photo_key", swap)

    code, output = run("--apply")

    assert code == 1
    assert "object_left: 1\n" in output
    assert points_at in _key(engine, user_id)
    assert len(storage.objects) == 2


def test_an_unconfirmed_key_keeps_both_objects(engine, storage, run, monkeypatch):
    """The row may name either object, so deleting one could take the photo away."""
    _account(engine, storage, _photo(comment=b"note"))
    swap = MagicMock(side_effect=PhotoKeyUnconfirmedError)
    monkeypatch.setattr(script.UserService, "replace_photo_key", swap)

    code, output = run("--apply")

    assert code == 1
    assert "failure types: PhotoKeyUnconfirmedError\n" in output
    assert len(storage.objects) == 2


def _animation(*greys: int) -> bytes:
    first, *rest = [Image.new("L", (16, 8), grey) for grey in greys]
    output = BytesIO()
    first.save(output, "GIF", save_all=True, append_images=rest, duration=100)
    return output.getvalue()


def _palette_png(grey: int) -> bytes:
    image = Image.new("P", (16, 8), 0)
    image.putpalette([grey] * 3)
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


@pytest.mark.parametrize(
    ("original", "copy", "content_type"),
    [
        (_palette_png(10), _palette_png(200), "image/png"),
        (_turned(), _photo(), "image/jpeg"),
        (_turned(), _photo(20, size=(8, 16)), "image/jpeg"),
        (_animation(10, 90, 170), _animation(10, 90, 250), "image/gif"),
        (_animation(10, 90, 170), _animation(10, 90), "image/gif"),
    ],
    ids=["another-palette", "not-turned", "turned-something-else", "a-later-frame", "a-frame-less"],
)
def test_another_picture_does_not_pass_the_check(original, copy, content_type):
    with pytest.raises(script.VerificationError):
        script._verify(original, copy, content_type)


def test_a_turned_photo_with_a_mistyped_tag_passes_the_check():
    """Pillow reads such an EXIF block and cannot write it again."""
    # GIVEN a GPS version stored as text, big-endian: orientation, then the GPS directory
    entries = b"\x01\x12\0\x03\0\0\0\x01\0\x06\0\0" + b"\x88\x25\0\x04\0\0\0\x01\0\0\0\x26"
    directory = b"\0\x02" + entries + bytes(4)
    gps = b"\0\x01" + b"\0\0\0\x02\0\0\0\x042.0\0" + bytes(4)
    original = _photo(exif=b"Exif\0\0MM\0\x2a\0\0\0\x08" + directory + gps)

    # WHEN/THEN
    script._verify(original, normalise_image(original, "image/jpeg"), "image/jpeg")


def test_a_photo_with_a_second_picture_passes_the_check():
    """Phones store a JPEG with a second picture in it, which is not a frame."""
    output = BytesIO()
    first, second = (Image.new("RGB", (16, 8), (grey, grey, grey)) for grey in (90, 200))
    first.save(output, "MPO", save_all=True, append_images=[second])

    script._verify(
        output.getvalue(), normalise_image(output.getvalue(), "image/jpeg"), "image/jpeg"
    )


def test_a_missing_storage_is_reported(run, monkeypatch):
    monkeypatch.setattr(script, "get_storage_service", lambda: None)

    assert run() == (1, "storage is not configured\n")

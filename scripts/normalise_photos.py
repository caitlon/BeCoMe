"""Normalise the profile photos that are already in the storage.

Every stored photo is read and normalised as an upload is (``api.services.storage.normalisation``).
When that changes its bytes, the result is checked against the stored picture, stored under a new
key that the account then points at, and the old object is deleted. A second run changes nothing.

It works on the database and the bucket that the settings of its environment name. Without
``--apply`` it is a dry run that writes nothing, so run it that way first::

    python scripts/normalise_photos.py
    python scripts/normalise_photos.py --apply

The API image holds ``api/`` and not ``scripts/``. For a deployed service, pipe this file over
``railway ssh`` into the running container, with ``/app`` as the working directory::

    /app/.venv/bin/python - < scripts/normalise_photos.py
    /app/.venv/bin/python - --apply < scripts/normalise_photos.py

The output is a count for each outcome and the type names of the failures, never an id, a key,
an address or anything read from a file. ``object_left`` counts photos after which the bucket
kept an object that no account points at, the old one or the new one. A second run does not see
it: list the bucket under ``profiles/`` and remove what no ``users.photo_url`` of the same
environment names, except objects of the last minutes, which an upload may still be recording.
The exit code is 1 when a photo is unreadable, failed or left an object.
"""

import argparse
import logging
import warnings
from collections import Counter
from hashlib import sha256
from io import BytesIO
from uuid import UUID

from PIL import ExifTags, Image, ImageChops, ImageOps
from sqlalchemy import Engine
from sqlmodel import Session, col, select

from api.db.engine import get_engine
from api.db.models import User
from api.dependencies import get_storage_service
from api.services.storage.base import StorageService
from api.services.storage.exceptions import StorageDeleteError
from api.services.storage.normalisation import (
    UnreadableImageError,
    normalise_image,
    orientation_to_apply,
)
from api.services.user_cache import get_user_cache
from api.services.user_service import PhotoKeyUnconfirmedError, UserService

_PROBLEMS = ("missing", "unreadable", "failed", "object_left")
# The largest difference of a colour channel between a photo and its turned copy, scaled down.
_TURNED_TOLERANCE = 16


class VerificationError(Exception):
    """Raised when a normalised file does not show the picture of the stored one."""


def _frames(content: bytes) -> list[tuple[tuple[int, int], bytes]]:
    """Return the size and a digest of the pixels of every frame."""
    with Image.open(BytesIO(content)) as image:
        # The second picture of an MPO file is no frame of an animation, and is not kept.
        count = 1 if image.format == "MPO" else getattr(image, "n_frames", 1)
        frames = []
        for number in range(count):
            image.seek(number)
            image.load()
            shown = (image.mode, image.getpalette(), image.info.get("transparency"))
            frames.append((image.size, sha256(repr(shown).encode() + image.tobytes()).digest()))
    return frames


def _shows_the_turned_picture(original: bytes, normalised: bytes, orientation: int) -> bool:
    """Compare a photo that was turned and encoded again: its size, and its pixels scaled down."""
    with Image.open(BytesIO(original)) as source, Image.open(BytesIO(normalised)) as image:
        # Only the orientation is taken over: other tags can be too damaged to write again.
        bare = source.convert("RGB")
        bare.info.clear()
        bare.getexif()[ExifTags.Base.Orientation] = orientation
        expected = ImageOps.exif_transpose(bare)
        if image.size != expected.size:
            return False
        # At least 8 pixels a cell, the block of a JPEG, evens out what encoding again changes.
        side = max(1, min(32, min(expected.size) // 8))
        small, small_expected = (
            picture.convert("RGB").resize((side, side), Image.Resampling.BOX)
            for picture in (image, expected)
        )
    return max(ImageChops.difference(small, small_expected).tobytes()) <= _TURNED_TOLERANCE


def _verify(original: bytes, normalised: bytes, content_type: str) -> None:
    """Check that both files decode to the same picture.

    :raises VerificationError: If they differ.
    """
    orientation = orientation_to_apply(original, content_type)
    if orientation == 1:
        same = _frames(original) == _frames(normalised)
    else:
        same = _shows_the_turned_picture(original, normalised, orientation)
    if not same:
        raise VerificationError


def _discard(storage: StorageService, key: str) -> bool:
    """Delete an object that no account points at, and say whether that worked."""
    try:
        storage.delete(key)
    except StorageDeleteError:
        return False
    return True


def _normalise_one(
    user_id: UUID, key: str, engine: Engine, storage: StorageService, *, apply: bool
) -> str:
    """Normalise one stored photo and return the outcome. No session is open for the bucket."""
    stored = storage.open(key)
    if stored is None:
        return "missing"
    content = b"".join(stored.chunks())
    normalised = normalise_image(content, stored.content_type)
    if normalised == content:
        return "already_normal"
    _verify(content, normalised, stored.content_type)
    if not apply:
        return "to_normalise"
    new_key = storage.upload(normalised, stored.content_type, str(user_id))
    try:
        with Session(engine) as session:
            service = UserService(session, get_user_cache())
            replaced = service.replace_photo_key(user_id, new_key, expected_key=key)
    except PhotoKeyUnconfirmedError:
        # The row may hold either key, so neither object is deleted.
        raise
    except Exception:
        if not _discard(storage, new_key):
            return "object_left"
        raise
    if replaced is None:
        return "changed_meanwhile" if _discard(storage, new_key) else "object_left"
    return "normalised" if _discard(storage, key) else "object_left"


def normalise_photos(
    engine: Engine, storage: StorageService, *, apply: bool
) -> tuple[Counter[str], set[str]]:
    """Go through every account with a photo, one at a time.

    :param engine: Database engine.
    :param storage: Storage that holds the photos.
    :param apply: False for a dry run, which writes nothing.
    :return: A count for each outcome, and the type names of the exceptions behind the failures.
    """
    with Session(engine) as session:
        statement = select(User.id, User.photo_url).where(col(User.photo_url).is_not(None))
        statement = statement.order_by(col(User.id))
        accounts = [(user_id, key) for user_id, key in session.exec(statement).all() if key]

    outcomes: Counter[str] = Counter()
    failures: set[str] = set()
    for user_id, key in accounts:
        try:
            outcome = _normalise_one(user_id, key, engine, storage, apply=apply)
        except UnreadableImageError:
            outcome = "unreadable"
        except Exception as error:
            outcome = "failed"
            failures.add(type(error).__name__)
        outcomes[outcome] += 1
    return outcomes, failures


def main(argv: list[str] | None = None) -> int:
    """Run the script.

    :param argv: Command line arguments, ``sys.argv`` when None.
    :return: Exit code.
    """
    parser = argparse.ArgumentParser(description="Normalise the stored profile photos.")
    parser.add_argument("--apply", action="store_true", help="write; without it nothing changes")
    apply = parser.parse_args(argv).apply

    # Log records and library warnings can name accounts, keys and the contents of a file.
    logging.disable(logging.CRITICAL)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            storage = get_storage_service()
            if storage is None:
                print("storage is not configured")
                return 1
            outcomes, failures = normalise_photos(get_engine(), storage, apply=apply)
        except Exception as error:
            print(f"failed: {type(error).__name__}")
            return 1

    if not apply:
        print("dry run, nothing written")
    written = "normalised" if apply else "to_normalise"
    for outcome in (written, "already_normal", "changed_meanwhile", *_PROBLEMS):
        print(f"{outcome}: {outcomes[outcome]}")
    if failures:
        print(f"failure types: {', '.join(sorted(failures))}")
    return int(any(outcomes[problem] for problem in _PROBLEMS if problem != "missing"))


if __name__ == "__main__":
    raise SystemExit(main())

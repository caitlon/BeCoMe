"""Remove the stored photos that no account points at.

Every object under ``profiles/`` is listed first, and then every ``users.photo_url`` is read, so
an object recorded in between is seen as used. A listed object is one of:

- ``in_use``: an account names it;
- ``recent``: no account names it, but it is younger than the age limit, so an upload may still
  be recording it;
- ``unused`` in a dry run, ``removed`` with ``--apply``: no account names it and it is older.

``missing`` counts accounts whose object is not stored. The bucket and the accounts are asked again
about such a photo, so one that was uploaded or replaced while the script runs is not among them.
The accounts are read again before each batch of deletions, and what became used is left out. ``failed`` counts the objects of a batch that did not go through, some of which may be
gone. A second run is safe.

It works on the database and the bucket that the settings of its environment name. When more
objects are unused than used, or an object is missing, the two may not belong together, or the
database may be an old copy: ``--apply`` then removes nothing, unless ``--force`` says that the
counts of the dry run are right. Without ``--apply`` it is a dry run, so run it that way first::

    python scripts/remove_unused_photos.py
    python scripts/remove_unused_photos.py --apply
    python scripts/remove_unused_photos.py --apply --older-than-hours 48

The API image holds ``api/`` and not ``scripts/``. For a deployed service, pipe this file over
``railway ssh`` into the running container, with ``/app`` as the working directory::

    /app/.venv/bin/python - < scripts/remove_unused_photos.py
    /app/.venv/bin/python - --apply < scripts/remove_unused_photos.py

The output is a count for each outcome and the type names of the failures, never an id, a key or
an address. The exit code is 1 when the run was refused or something failed.
"""

import argparse
import logging
import warnings
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from itertools import batched

from sqlalchemy import Engine
from sqlmodel import Session, col, select

from api.db.engine import get_engine
from api.db.models import User
from api.dependencies import get_storage_service
from api.services.storage.base import PHOTO_ROOT, ListedObject, StorageService

_BATCH_SIZE = 1000


class DoubtfulCountsError(Exception):
    """Raised when the counts do not look like those of a bucket and its own database."""


def _hours(text: str) -> int:
    """Read the age limit, which is at least one hour."""
    hours = int(text)
    if hours < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return hours


def _used_keys(engine: Engine) -> set[str]:
    """Read the photo keys that the accounts name. The session is closed before the bucket."""
    with Session(engine) as session:
        statement = select(User.photo_url).where(col(User.photo_url).is_not(None))
        return {key for key in session.exec(statement).all() if key}


def _unused_and_old(
    objects: Sequence[ListedObject], used: set[str], older_than: timedelta
) -> tuple[list[str], Counter[str]]:
    """Return the keys that can go, and the counts of the objects that stay."""
    cutoff = datetime.now(UTC) - older_than
    counts: Counter[str] = Counter()
    unused = []
    for item in objects:
        if item.key in used:
            counts["in_use"] += 1
        elif item.last_modified > cutoff:
            counts["recent"] += 1
        else:
            unused.append(item.key)
    return unused, counts


def _still_missing(engine: Engine, storage: StorageService, absent: set[str]) -> set[str]:
    """Return the keys that are not stored now either, and that an account still names."""
    gone = {key for key in absent if all(item.key != key for item in storage.list_objects(key))}
    return gone & _used_keys(engine) if gone else gone


def _doubts(counts: Counter[str]) -> str:
    """Say what speaks against a removal, or nothing."""
    doubts = []
    if counts["unused"] > counts["in_use"]:
        doubts.append("more objects are unused than in use")
    if counts["missing"]:
        doubts.append("accounts name photos that are not stored")
    return " and ".join(doubts)


def _remove(
    engine: Engine, storage: StorageService, keys: list[str]
) -> tuple[Counter[str], set[str]]:
    """Delete in batches, leaving out what an account has started to name."""
    counts: Counter[str] = Counter()
    failures: set[str] = set()
    for batch in batched(keys, _BATCH_SIZE, strict=False):
        try:
            used = _used_keys(engine)
            doomed = [key for key in batch if key not in used]
            storage.delete_many(doomed)
        except Exception as error:
            counts["failed"] += len(batch)
            failures.add(type(error).__name__)
        else:
            counts["removed"] += len(doomed)
            counts["in_use"] += len(batch) - len(doomed)
    return counts, failures


def remove_unused_photos(
    engine: Engine, storage: StorageService, *, apply: bool, older_than: timedelta, force: bool
) -> tuple[Counter[str], set[str]]:
    """Compare the bucket with the accounts, and remove what no account names.

    :param engine: Database engine.
    :param storage: Storage that holds the photos.
    :param apply: False for a dry run, which removes nothing.
    :param older_than: Age from which an unused object is removed.
    :param force: True to remove whatever the counts say.
    :return: A count for each outcome, and the type names of the exceptions behind the failures.
    :raises DoubtfulCountsError: If ``force`` is False and more objects would go than are in use,
        or an object is missing.
    """
    # The bucket before the database: see the module docstring.
    objects = list(storage.list_objects(PHOTO_ROOT))
    used = _used_keys(engine)
    unused, counts = _unused_and_old(objects, used, older_than)
    absent = used - {item.key for item in objects}
    counts["missing"] = len(_still_missing(engine, storage, absent))
    counts["unused"] = len(unused)
    if not apply:
        return counts, set()
    if (doubts := _doubts(counts)) and not force:
        raise DoubtfulCountsError(doubts)
    removal, failures = _remove(engine, storage, unused)
    return counts + removal, failures


def _report(counts: Counter[str], failures: set[str], *, apply: bool) -> None:
    """Print the counts."""
    if not apply:
        print("dry run, nothing removed")
    for outcome in ("in_use", "recent", "removed" if apply else "unused", "missing", "failed"):
        print(f"{outcome}: {counts[outcome]}")
    if not apply and (doubts := _doubts(counts)):
        print(f"{doubts}: check the database and the bucket; --apply needs --force")
    if failures:
        print(f"failure types: {', '.join(sorted(failures))}")


def main(argv: list[str] | None = None) -> int:
    """Run the script.

    :param argv: Command line arguments, ``sys.argv`` when None.
    :return: Exit code.
    """
    parser = argparse.ArgumentParser(description="Remove the stored photos that no account uses.")
    parser.add_argument("--apply", action="store_true", help="remove; without it nothing changes")
    parser.add_argument(
        "--older-than-hours",
        type=_hours,
        default=24,
        help="keep unused objects younger than this (default 24, at least 1)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="remove although the dry run says that the counts are odd",
    )
    arguments = parser.parse_args(argv)

    # Log records and library warnings can name accounts and keys.
    logging.disable(logging.CRITICAL)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            storage = get_storage_service()
            if storage is None:
                print("storage is not configured")
                return 1
            counts, failures = remove_unused_photos(
                get_engine(),
                storage,
                apply=arguments.apply,
                older_than=timedelta(hours=arguments.older_than_hours),
                force=arguments.force,
            )
        except DoubtfulCountsError as doubts:
            print(
                f"refused: {doubts}, so the database and the bucket may not belong together, or "
                "the database is an old copy; run without --apply, then with --force if it is right"
            )
            return 1
        except Exception as error:
            print(f"failed: {type(error).__name__}")
            return 1

    _report(counts, failures, apply=arguments.apply)
    return int(counts["failed"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())

"""Abstract storage interface for profile photo files."""

from abc import ABC, abstractmethod
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from api.utils.stored_object import StoredObject

PHOTO_ROOT = "profiles/"


def account_prefix(user_id: UUID | str) -> str:
    """Return the key prefix under which everything of one account is stored.

    :param user_id: Owner user id.
    :return: ``profiles/<user_id>/``, with the trailing slash, so that the prefix does not
        match a longer id.
    :raises ValueError: If the id is empty, which would reach wider than one account.
    """
    owner = str(user_id)
    if not owner:
        raise ValueError("an account prefix needs a user id")
    return f"{PHOTO_ROOT}{owner}/"


@dataclass(frozen=True, slots=True)
class ListedObject:
    """One object of a listing.

    :ivar key: Object key.
    :ivar last_modified: When the object was stored, timezone-aware.
    """

    key: str
    last_modified: datetime


class StorageService(ABC):
    """File storage backend for profile photos, addressed by object key.

    Implementations store and retrieve objects by an opaque key. The key is
    persisted on the user record; presentation URLs are built separately so the
    stored value stays independent of any public host.
    """

    @abstractmethod
    def upload(self, content: bytes, content_type: str, user_id: str) -> str:
        """Store file bytes and return the generated object key.

        :param content: Raw file bytes (already validated).
        :param content_type: Validated MIME type.
        :param user_id: Owner user id, used to namespace the key.
        :return: Object key under which the file was stored.
        :raises StorageUploadError: If the upload fails.
        """

    @abstractmethod
    def open(self, key: str) -> StoredObject | None:
        """Open a stored object for reading, without downloading it.

        The returned handle owns a live connection to the backend, so the caller
        must either read it to the end or close it.

        :param key: Object key.
        :return: An open :class:`StoredObject`, or None when the object is absent.
        :raises StorageError: If the fetch fails for a reason other than absence.
        """

    @abstractmethod
    def delete(self, key: str) -> bool:
        """Delete a stored object by key.

        :param key: Object key.
        :return: True when a delete request was issued.
        :raises StorageDeleteError: If deletion fails.
        """

    @abstractmethod
    def list_objects(self, prefix: str) -> Iterator[ListedObject]:
        """List the objects whose key starts with a prefix.

        :param prefix: Start of the keys.
        :return: The objects, read from the backend as the iterator is consumed.
        :raises StorageError: If the listing fails.
        """

    @abstractmethod
    def delete_many(self, keys: Sequence[str]) -> None:
        """Delete several objects by key.

        :param keys: Object keys; none of them means no call to the backend.
        :raises StorageDeleteError: If a call fails or the backend reports an error for a
            key. The keys after the failing call are not tried.
        """

    def delete_account(self, user_id: UUID) -> list[str]:
        """Delete everything stored under an account.

        :param user_id: Owner user id.
        :return: Keys of the deleted objects.
        :raises StorageDeleteError: If the deletion fails.
        :raises StorageError: If the listing fails.
        """
        keys = [item.key for item in self.list_objects(account_prefix(user_id))]
        self.delete_many(keys)
        return keys

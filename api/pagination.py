"""Shared, bounded pagination for list endpoints.

List endpoints accept an optional ``limit``/``offset`` and always cap ``limit`` at
``MAX_PAGE_SIZE`` so a single request can never pull an unbounded result set. The
parameters are additive and default to the first full page, so existing clients that
send neither keep working. A list ordered by creation time can also be paged by cursor,
which names the last row received, so rows added or removed between two pages move no
other row.
"""

from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Self
from uuid import UUID

from fastapi import Depends, Query

from api.exceptions import CursorWithOffsetError, InvalidCursorError

# Hard ceiling on how many rows one list request may return, so an endpoint can never
# be driven to materialize an unbounded result set.
MAX_PAGE_SIZE = 100

# Largest accepted offset: far beyond any real page, and small enough to stay inside
# the database's integer range.
MAX_OFFSET = 2**31 - 1

# Longer than any cursor the API writes, and short enough to bound the decoding.
MAX_CURSOR_LENGTH = 128


class PaginationParams:
    """Bounded ``limit``/``offset`` query parameters shared by list endpoints.

    ``limit`` is clamped to ``MAX_PAGE_SIZE`` rather than rejected, so an oversized
    request still succeeds with a capped page instead of a 422. ``offset`` is bounded
    by ``MAX_OFFSET`` and a larger value is rejected with a 422. Both parameters are
    optional and default to the first full page.
    """

    def __init__(
        self,
        limit: Annotated[int, Query(ge=1, description="Maximum items to return")] = MAX_PAGE_SIZE,
        offset: Annotated[
            int, Query(ge=0, le=MAX_OFFSET, description="Number of items to skip")
        ] = 0,
    ) -> None:
        self.limit = min(limit, MAX_PAGE_SIZE)
        self.offset = offset


@dataclass(frozen=True)
class ListCursor:
    """The place of one row in a list ordered by creation time, then id."""

    created_at: datetime
    id: UUID

    def encode(self) -> str:
        """Write the position as an opaque URL-safe value.

        :return: Unpadded base64url of the UTC time, to the microsecond, and the id
        """
        created_at = self.created_at.astimezone(UTC).isoformat(timespec="microseconds")
        return urlsafe_b64encode(f"{created_at}|{self.id}".encode()).decode().rstrip("=")

    @classmethod
    def decode(cls, value: str) -> Self:
        """Read a position back from the value :meth:`encode` wrote.

        :param value: Cursor as the client sent it
        :return: The position
        :raises InvalidCursorError: If the value is anything :meth:`encode` would not write
        """
        try:
            text = urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode("ascii")
            created_at, _, row_id = text.partition("|")
            position = cls(datetime.fromisoformat(created_at), UUID(row_id))
        except ValueError as exc:
            raise InvalidCursorError("The cursor cannot be decoded") from exc
        # The offset is checked first: converting a time at either end of the range to UTC
        # overflows. The round trip refuses every other spelling of the same position.
        if position.created_at.utcoffset() != timedelta(0) or position.encode() != value:
            raise InvalidCursorError("The cursor is not written as the API writes one")
        return position


def list_cursor(
    pagination: Annotated[PaginationParams, Depends()],
    cursor: Annotated[
        str | None,
        Query(
            max_length=MAX_CURSOR_LENGTH,
            description="The `cursor` of the last row received; the answer holds the rows "
            "after it. Cannot be combined with an offset.",
        ),
    ] = None,
) -> ListCursor | None:
    """Read the ``cursor`` query parameter of a list request.

    :param pagination: The request's limit and offset
    :param cursor: Raw query value, if sent
    :return: The position to page after, or ``None`` for a request without a cursor
    :raises CursorWithOffsetError: If the request carries a cursor and a non-zero offset
    :raises InvalidCursorError: If the cursor cannot be read
    """
    if cursor is None:
        return None
    if pagination.offset:
        raise CursorWithOffsetError("A cursor came with an offset")
    return ListCursor.decode(cursor)

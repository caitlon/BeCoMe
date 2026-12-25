"""An S3 client in memory, with the calls the bucket storage makes."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from io import BytesIO
from typing import Any
from unittest.mock import MagicMock

from botocore.exceptions import ClientError

from api.services.storage.railway_bucket_storage_service import RailwayBucketStorageService


class FakeS3Client:
    """Keeps objects in a dict and lists them by prefix, a page at a time.

    :param page_size: Keys on one page of a listing.
    :ivar objects: Body and time of the last change, by key.
    :ivar broken: Names of the client methods that fail.
    :ivar refused: Keys that ``delete_objects`` answers with an error and keeps.
    :ivar batches: The keys of every ``delete_objects`` call.
    :ivar after_list: Called once a listing has returned its last page.
    :ivar after_delete: Called after every ``delete_objects`` call.
    """

    def __init__(self, *, page_size: int = 1000) -> None:
        self.page_size = page_size
        self.objects: dict[str, tuple[bytes, datetime]] = {}
        self.broken: set[str] = set()
        self.refused: set[str] = set()
        self.batches: list[list[str]] = []
        self.after_list = lambda: None
        self.after_delete = lambda: None

    def store(self, key: str, body: bytes = b"photo", *, age: timedelta = timedelta()) -> None:
        """Put an object in the bucket as one stored ``age`` ago."""
        self.objects[key] = (body, datetime.now(UTC) - age)

    def _check(self, method: str) -> None:
        if method in self.broken:
            raise ClientError({"Error": {"Code": "InternalError"}}, method)

    def put_object(self, **request: Any) -> None:
        self._check("put_object")
        self.store(request["Key"], request["Body"])

    def get_object(self, **request: Any) -> dict[str, Any]:
        if request["Key"] not in self.objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "get_object")
        body = self.objects[request["Key"]][0]
        return {"Body": BytesIO(body), "ContentType": "image/jpeg", "ContentLength": len(body)}

    def delete_object(self, **request: Any) -> None:
        self._check("delete_object")
        self.objects.pop(request["Key"], None)

    def delete_objects(self, **request: Any) -> dict[str, Any]:
        self._check("delete_objects")
        keys = [item["Key"] for item in request["Delete"]["Objects"]]
        assert 0 < len(keys) <= 1000, "S3 takes 1 to 1000 keys a call"
        self.batches.append(keys)
        for key in keys:
            if key not in self.refused:
                self.objects.pop(key, None)
        errors = [{"Key": key, "Code": "AccessDenied"} for key in keys if key in self.refused]
        self.after_delete()
        return {"Errors": errors} if errors else {}

    def get_paginator(self, operation: str) -> "FakeS3Client":
        assert operation == "list_objects_v2"
        return self

    def paginate(self, **request: Any) -> Iterator[dict[str, Any]]:
        prefix, last = request["Prefix"], ""
        while True:
            self._check("list_objects_v2")
            # A page starts after the last key, so deleting listed keys does not shift it.
            keys = sorted(key for key in self.objects if key.startswith(prefix) and key > last)
            page = keys[: self.page_size]
            contents = [{"Key": key, "LastModified": self.objects[key][1]} for key in page]
            yield {"Contents": contents} if contents else {}
            if len(keys) <= self.page_size:
                break
            last = page[-1]
        self.after_list()


def fake_bucket_storage(client: FakeS3Client) -> RailwayBucketStorageService:
    """The bucket storage service over a fake client."""
    settings = MagicMock(storage_enabled=True, bucket_name="test-bucket")
    return RailwayBucketStorageService(settings, client=client)

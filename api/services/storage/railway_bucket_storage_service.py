"""Railway Storage Bucket (S3-compatible) implementation of StorageService."""

from __future__ import annotations

import logging
from collections.abc import Iterator, Sequence
from itertools import batched
from time import perf_counter
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from api.services.storage.base import ListedObject, StorageService, account_prefix
from api.services.storage.exceptions import (
    StorageConfigurationError,
    StorageDeleteError,
    StorageError,
    StorageUploadError,
)
from api.services.storage.validation import extension_for
from api.utils.stored_object import StoredObject

if TYPE_CHECKING:
    from api.config import Settings

logger = logging.getLogger("api.service.storage")

_NOT_FOUND_CODES = frozenset({"NoSuchKey", "NoSuchBucket", "404", "NotFound"})

# Measured on dev (2026-12-24): a 5 MB photo stores in 0.2-0.4 s, the slowest of 24 bucket
# calls took 1.1 s. An attempt on a silent bucket ends after 9 s at most, since botocore also
# waits 1 s before it sends a body. A photo replacement makes two calls, so it ends within about
# 36 s, under the 60 s after which the edge proxy has been seen to drop a request.
_CONNECT_TIMEOUT_SECONDS = 3
_READ_TIMEOUT_SECONDS = 5
_TOTAL_ATTEMPTS = 2

# The most keys one DeleteObjects call takes.
_DELETE_BATCH_SIZE = 1000


def _elapsed_ms(start: float) -> float:
    """Return milliseconds elapsed since ``start``, rounded to one decimal.

    :param start: ``perf_counter`` reading taken before the operation.
    :return: Elapsed time in milliseconds.
    """
    return round((perf_counter() - start) * 1000.0, 1)


def _gateway_code(exc: Exception) -> str | None:
    """Return the error code the S3 gateway answered with, when it gave one.

    :param exc: Exception raised by the S3 client.
    :return: The code of a ``ClientError`` as a non-empty string, else None. An
        empty ``<Code/>`` element parses to None and is reported as None too.
    """
    from botocore.exceptions import ClientError

    if not isinstance(exc, ClientError):
        return None
    code = exc.response.get("Error", {}).get("Code")
    return code if isinstance(code, str) and code else None


def _gateway_error_fields(exc: Exception) -> dict[str, str | int]:
    """Build the log fields that describe a failure of the S3 gateway.

    Only the gateway's error code and the HTTP status are read. Its message is
    never read: it can quote the bucket host or the object key. A field the
    gateway did not give is left out, so the record never carries a null.

    :param exc: Exception raised by the S3 client.
    :return: ``s3_error_code`` and ``s3_http_status`` where present, and an
        empty dict for any exception that is not a ``ClientError``.
    """
    from botocore.exceptions import ClientError

    fields: dict[str, str | int] = {}
    code = _gateway_code(exc)
    if code is not None:
        fields["s3_error_code"] = code
    if isinstance(exc, ClientError):
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if isinstance(status, int) and not isinstance(status, bool):
            fields["s3_http_status"] = status
    return fields


class RailwayBucketStorageService(StorageService):
    """Store profile photos in a Railway Storage Bucket over the S3 API.

    Railway buckets are private, so files are served by the application rather
    than from a public bucket URL. Virtual-host addressing is used to match the
    Railway S3 gateway (``urlStyle: virtual-host``).

    :param settings: Application settings carrying the bucket credentials.
    :param client: Preconfigured S3 client; built from settings when omitted
        (injected directly in tests).
    :raises StorageConfigurationError: If the bucket settings are incomplete.
    """

    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        """Validate configuration and build (or accept) an S3 client."""
        if not settings.storage_enabled or settings.bucket_name is None:
            raise StorageConfigurationError("Railway bucket credentials not configured")
        self._bucket: str = settings.bucket_name
        self._client: Any = client if client is not None else self._build_client(settings)

    @staticmethod
    def _build_client(settings: Settings) -> Any:
        """Create a virtual-host S3 client for the Railway bucket gateway.

        :param settings: Application settings with bucket credentials.
        :return: Configured boto3 S3 client.
        """
        import boto3
        from botocore.config import Config

        return boto3.client(
            "s3",
            endpoint_url=settings.bucket_endpoint,
            aws_access_key_id=settings.bucket_access_key_id,
            aws_secret_access_key=settings.bucket_secret_access_key,
            region_name=settings.bucket_region,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "virtual"},
                connect_timeout=_CONNECT_TIMEOUT_SECONDS,
                read_timeout=_READ_TIMEOUT_SECONDS,
                retries={"mode": "standard", "total_max_attempts": _TOTAL_ATTEMPTS},
            ),
        )

    @staticmethod
    def build_key(user_id: str, content_type: str) -> str:
        """Build a unique object key namespaced by user.

        The extension comes from the validated content type, not the client
        filename, to prevent spoofing.

        :param user_id: Owner user id.
        :param content_type: Validated MIME type.
        :return: Key like ``profiles/<user_id>/<random>.<ext>``.
        """
        return f"{account_prefix(user_id)}{uuid4().hex[:12]}.{extension_for(content_type)}"

    def upload(self, content: bytes, content_type: str, user_id: str) -> str:
        """Store file bytes under a generated key.

        :param content: Raw file bytes (already validated).
        :param content_type: Validated MIME type.
        :param user_id: Owner user id.
        :return: Object key under which the file was stored.
        :raises StorageUploadError: If the upload fails.
        """
        key = self.build_key(user_id, content_type)
        start = perf_counter()
        try:
            self._client.put_object(
                Bucket=self._bucket, Key=key, Body=content, ContentType=content_type
            )
        except Exception as exc:
            logger.error(
                "S3 upload failed",
                exc_info=exc,
                extra={
                    "event": "s3_upload_failed",
                    "user_id": user_id,
                    "key": key,
                    "duration_ms": _elapsed_ms(start),
                    **_gateway_error_fields(exc),
                },
            )
            raise StorageUploadError("Failed to upload file") from exc
        logger.info(
            "S3 upload",
            extra={
                "event": "s3_upload",
                "user_id": user_id,
                "key": key,
                "size_bytes": len(content),
                "duration_ms": _elapsed_ms(start),
            },
        )
        return key

    def open(self, key: str) -> StoredObject | None:
        """Open a stored object for reading, leaving its body on the wire.

        ``get_object`` returns once the bucket has answered with headers; the
        body is pulled later, chunk by chunk, by whoever consumes the handle.

        :param key: Object key.
        :return: An open :class:`StoredObject`, or None when the object is absent.
        :raises StorageError: If the fetch fails for a reason other than absence.
        """
        start = perf_counter()
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=key)
        except Exception as exc:
            if self._is_not_found(exc):
                logger.info(
                    "S3 object missing",
                    extra={
                        "event": "s3_open_miss",
                        "key": key,
                        "duration_ms": _elapsed_ms(start),
                        **_gateway_error_fields(exc),
                    },
                )
                return None
            logger.error(
                "S3 read failed",
                exc_info=exc,
                extra={
                    "event": "s3_open_failed",
                    "key": key,
                    "duration_ms": _elapsed_ms(start),
                    **_gateway_error_fields(exc),
                },
            )
            raise StorageError("Failed to read file") from exc
        content_type: str = response.get("ContentType") or "application/octet-stream"
        content_length: int | None = response.get("ContentLength")
        # duration_ms is the time to the bucket's response headers, not to the last
        # byte: the body has not been read yet. That is the number the client waits
        # on before the image starts arriving, so it is the one worth watching.
        logger.info(
            "S3 open",
            extra={
                "event": "s3_open",
                "key": key,
                "size_bytes": content_length,
                "duration_ms": _elapsed_ms(start),
            },
        )
        return StoredObject(response["Body"], content_type, content_length)

    def delete(self, key: str) -> bool:
        """Delete a stored object by key.

        :param key: Object key.
        :return: True when the delete request was issued.
        :raises StorageDeleteError: If deletion fails.
        """
        start = perf_counter()
        try:
            self._client.delete_object(Bucket=self._bucket, Key=key)
        except Exception as exc:
            logger.error(
                "S3 delete failed",
                exc_info=exc,
                extra={
                    "event": "s3_delete_failed",
                    "key": key,
                    "duration_ms": _elapsed_ms(start),
                    **_gateway_error_fields(exc),
                },
            )
            raise StorageDeleteError("Failed to delete file") from exc
        logger.info(
            "S3 delete",
            extra={"event": "s3_delete", "key": key, "duration_ms": _elapsed_ms(start)},
        )
        return True

    def list_objects(self, prefix: str) -> Iterator[ListedObject]:
        """List the objects under a prefix, one page of the bucket at a time.

        :param prefix: Start of the keys.
        :return: The objects, read from the bucket as the iterator is consumed.
        :raises StorageError: If a page cannot be read.
        """
        start = perf_counter()
        try:
            paginator = self._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self._bucket, Prefix=prefix):
                for item in page.get("Contents", []):
                    yield ListedObject(item["Key"], item["LastModified"])
        except Exception as exc:
            logger.error(
                "S3 list failed",
                exc_info=exc,
                extra={
                    "event": "s3_list_failed",
                    "prefix": prefix,
                    "duration_ms": _elapsed_ms(start),
                    **_gateway_error_fields(exc),
                },
            )
            raise StorageError("Failed to list files") from exc

    def delete_many(self, keys: Sequence[str]) -> None:
        """Delete several objects, at most 1000 in one call.

        :param keys: Object keys; none of them means no call to the bucket.
        :raises StorageDeleteError: If a call fails or its answer lists a key with an error.
            The keys after the failing call are not tried.
        """
        for batch in batched(keys, _DELETE_BATCH_SIZE, strict=False):
            self._delete_batch(batch)

    def _delete_batch(self, keys: tuple[str, ...]) -> None:
        """Delete the objects of one ``delete_objects`` call.

        :param keys: One to 1000 object keys.
        :raises StorageDeleteError: If the call fails or its answer lists errors.
        """
        start = perf_counter()
        try:
            response = self._client.delete_objects(
                Bucket=self._bucket,
                Delete={"Objects": [{"Key": key} for key in keys], "Quiet": True},
            )
        except Exception as exc:
            logger.error(
                "S3 delete failed",
                exc_info=exc,
                extra={
                    "event": "s3_delete_failed",
                    "count": len(keys),
                    "duration_ms": _elapsed_ms(start),
                    **_gateway_error_fields(exc),
                },
            )
            raise StorageDeleteError("Failed to delete files") from exc
        # The call succeeds as a whole even when single keys were not deleted.
        errors = response.get("Errors")
        if errors:
            # Only the code of the first entry is read, never its message or key.
            fields: dict[str, str] = {}
            if code := errors[0].get("Code"):
                fields["s3_error_code"] = code
            logger.error(
                "S3 delete failed",
                extra={
                    "event": "s3_delete_failed",
                    "count": len(keys),
                    "failed_count": len(errors),
                    "duration_ms": _elapsed_ms(start),
                    **fields,
                },
            )
            raise StorageDeleteError("Failed to delete files")
        logger.info(
            "S3 delete",
            extra={
                "event": "s3_delete_many",
                "count": len(keys),
                "duration_ms": _elapsed_ms(start),
            },
        )

    @staticmethod
    def _is_not_found(exc: Exception) -> bool:
        """Report whether an S3 error means the object is absent.

        :param exc: Exception raised by the S3 client.
        :return: True for a missing-object / missing-bucket error.
        """
        return _gateway_code(exc) in _NOT_FOUND_CODES

"""Unit tests for RailwayBucketStorageService."""

import json
import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from io import BytesIO, StringIO
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError, ParamValidationError

from api.observability.logging_config import JsonLogFormatter, SafeTextFormatter
from api.services.storage.base import account_prefix
from api.services.storage.exceptions import (
    StorageConfigurationError,
    StorageDeleteError,
    StorageError,
    StorageUploadError,
)
from api.services.storage.railway_bucket_storage_service import RailwayBucketStorageService
from tests.shared.fake_s3 import FakeS3Client, fake_bucket_storage


def _settings(**overrides: object) -> MagicMock:
    """Build a settings stub with valid bucket configuration."""
    settings = MagicMock()
    settings.storage_enabled = True
    settings.bucket_name = "test-bucket"
    settings.bucket_endpoint = "https://storage.railway.app"
    settings.bucket_access_key_id = "key"
    settings.bucket_secret_access_key = "secret"
    settings.bucket_region = "auto"
    for key, value in overrides.items():
        setattr(settings, key, value)
    return settings


def _client_error(
    code: str | None,
    *,
    status: object | None = None,
    message: str | None = None,
) -> ClientError:
    """Build a botocore ClientError the way the S3 response parser would.

    :param code: Error code; None mimics an empty ``<Code/>`` element.
    :param status: HTTP status for ``ResponseMetadata``, of any type so a malformed one can be
        built; the block is left out when None.
    :param message: Gateway message; defaults to the code.
    """
    response: dict[str, object] = {
        "Error": {"Code": code, "Message": (code or "") if message is None else message}
    }
    if status is not None:
        response["ResponseMetadata"] = {"HTTPStatusCode": status, "HTTPHeaders": {}}
    # The botocore stub types Code as str and the status as int; the tests build both malformed.
    return ClientError(response, "GetObject")  # type: ignore[arg-type]


class TestInit:
    """Tests for service construction and configuration validation."""

    def test_raises_when_storage_disabled(self):
        """Raises StorageConfigurationError when storage is not enabled."""
        # GIVEN
        settings = _settings(storage_enabled=False)

        # WHEN/THEN
        with pytest.raises(StorageConfigurationError, match="not configured"):
            RailwayBucketStorageService(settings, client=MagicMock())

    def test_raises_when_bucket_name_missing(self):
        """Raises StorageConfigurationError when the bucket name is None."""
        # GIVEN
        settings = _settings(bucket_name=None)

        # WHEN/THEN
        with pytest.raises(StorageConfigurationError, match="not configured"):
            RailwayBucketStorageService(settings, client=MagicMock())

    def test_builds_client_from_settings_when_not_injected(self):
        """Builds a boto3 S3 client from settings when no client is injected."""
        # GIVEN
        settings = _settings()

        # WHEN
        with patch("boto3.client") as mock_boto_client:
            RailwayBucketStorageService(settings)

        # THEN
        mock_boto_client.assert_called_once()
        assert mock_boto_client.call_args.args[0] == "s3"
        assert mock_boto_client.call_args.kwargs["endpoint_url"] == settings.bucket_endpoint

    def test_built_client_gives_up_on_a_bucket_that_does_not_answer(self):
        """The built client carries its own timeouts and makes two attempts."""
        # GIVEN building a client makes no network call
        service = RailwayBucketStorageService(_settings())

        # WHEN
        config = service._client.meta.config

        # THEN
        assert config.connect_timeout == 3
        assert config.read_timeout == 5
        assert config.retries == {"mode": "standard", "total_max_attempts": 2}


class TestBuildKey:
    """Tests for object key generation."""

    def test_namespaces_by_user_with_jpeg_extension(self):
        """Key is namespaced by user and carries the JPEG extension."""
        # WHEN
        key = RailwayBucketStorageService.build_key("user-123", "image/jpeg")

        # THEN
        assert key.startswith("profiles/user-123/")
        assert key.endswith(".jpg")

    def test_uses_png_extension(self):
        """Key uses the PNG extension for a PNG content type."""
        # WHEN
        key = RailwayBucketStorageService.build_key("user-456", "image/png")

        # THEN
        assert key.endswith(".png")


class TestUpload:
    """Tests for uploading a file."""

    def test_stores_object_and_returns_key(self):
        """Uploads to the bucket and returns the generated key."""
        # GIVEN
        client = MagicMock()
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        key = service.upload(b"image data", "image/jpeg", "user-123")

        # THEN
        assert key.startswith("profiles/user-123/")
        client.put_object.assert_called_once()
        call = client.put_object.call_args.kwargs
        assert call["Bucket"] == "test-bucket"
        assert call["Key"] == key
        assert call["Body"] == b"image data"
        assert call["ContentType"] == "image/jpeg"

    def test_raises_upload_error_on_failure(self):
        """Wraps a client failure in StorageUploadError."""
        # GIVEN
        client = MagicMock()
        client.put_object.side_effect = Exception("boom")
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN/THEN
        with pytest.raises(StorageUploadError, match="Failed to upload") as raised:
            service.upload(b"image data", "image/jpeg", "user-123")
        assert str(raised.value) == "Failed to upload file"

    def test_logs_success_with_size_and_duration(self):
        """A successful upload logs an s3_upload event with size and timing."""
        # GIVEN
        client = MagicMock()
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        with patch("api.services.storage.railway_bucket_storage_service.logger") as mock_logger:
            service.upload(b"image data", "image/jpeg", "user-123")

        # THEN
        extra = mock_logger.info.call_args[1]["extra"]
        assert extra["event"] == "s3_upload"
        assert extra["size_bytes"] == len(b"image data")
        assert "duration_ms" in extra

    def test_logs_failure_with_exc_info(self):
        """A failed upload logs an error carrying exc_info before raising."""
        # GIVEN
        client = MagicMock()
        client.put_object.side_effect = Exception("boom")
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        with (
            patch("api.services.storage.railway_bucket_storage_service.logger") as mock_logger,
            pytest.raises(StorageUploadError),
        ):
            service.upload(b"image data", "image/jpeg", "user-123")

        # THEN
        assert mock_logger.error.call_args[1]["extra"]["event"] == "s3_upload_failed"
        assert mock_logger.error.call_args[1]["exc_info"] is not None


class TestOpen:
    """Tests for fetching an object."""

    def test_returns_an_open_handle_with_metadata(self):
        """Returns a handle carrying the content type and the reported size."""
        # GIVEN
        body = MagicMock(wraps=BytesIO(b"image bytes"))
        client = MagicMock()
        client.get_object.return_value = {
            "Body": body,
            "ContentType": "image/png",
            "ContentLength": 11,
        }
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        result = service.open("profiles/user/abc.png")

        # THEN
        assert result is not None
        assert result.content_type == "image/png"
        assert result.content_length == 11
        assert b"".join(result.chunks()) == b"image bytes"
        client.get_object.assert_called_once_with(Bucket="test-bucket", Key="profiles/user/abc.png")

    def test_does_not_read_the_body_while_opening(self):
        """Opening only fetches headers, and the body stays on the wire.

        This is the whole point of the change: time to first byte must not include
        the full object download.
        """
        # GIVEN
        body = MagicMock(wraps=BytesIO(b"image bytes"))
        client = MagicMock()
        client.get_object.return_value = {"Body": body, "ContentLength": 11}
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        service.open("profiles/user/abc.png")

        # THEN
        body.read.assert_not_called()

    def test_falls_back_to_octet_stream_without_a_content_type(self):
        """A bucket response with no ContentType yields a generic media type."""
        # GIVEN
        client = MagicMock()
        client.get_object.return_value = {"Body": MagicMock(wraps=BytesIO(b"x"))}
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        result = service.open("profiles/user/abc.png")

        # THEN
        assert result is not None
        assert result.content_type == "application/octet-stream"
        assert result.content_length is None

    def test_returns_none_when_object_absent(self):
        """Returns None when the object does not exist."""
        # GIVEN
        client = MagicMock()
        client.get_object.side_effect = _client_error("NoSuchKey")
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        result = service.open("profiles/user/missing.jpg")

        # THEN
        assert result is None

    def test_raises_storage_error_on_other_failure(self):
        """Raises StorageError for failures other than a missing object."""
        # GIVEN
        client = MagicMock()
        client.get_object.side_effect = _client_error("AccessDenied")
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN/THEN
        with pytest.raises(StorageError, match="Failed to read") as raised:
            service.open("profiles/user/denied.jpg")
        assert str(raised.value) == "Failed to read file"

    def test_raises_storage_error_on_non_client_error(self):
        """A non-ClientError failure is treated as a real error, not absence."""
        # GIVEN
        client = MagicMock()
        client.get_object.side_effect = RuntimeError("connection reset")
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN/THEN
        with pytest.raises(StorageError, match="Failed to read"):
            service.open("profiles/user/x.jpg")

    def test_logs_miss_event_when_absent(self):
        """A missing object logs an s3_open_miss event, not an error."""
        # GIVEN
        client = MagicMock()
        client.get_object.side_effect = _client_error("NoSuchKey")
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        with patch("api.services.storage.railway_bucket_storage_service.logger") as mock_logger:
            service.open("profiles/user/missing.jpg")

        # THEN
        assert mock_logger.info.call_args[1]["extra"]["event"] == "s3_open_miss"
        mock_logger.error.assert_not_called()

    @pytest.mark.parametrize("code", ["NoSuchKey", "NoSuchBucket"])
    def test_miss_event_names_the_gateway_code_and_status(self, code):
        """The miss record tells a missing key from a missing bucket."""
        # GIVEN
        client = MagicMock()
        client.get_object.side_effect = _client_error(code, status=404)
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        with patch("api.services.storage.railway_bucket_storage_service.logger") as mock_logger:
            service.open("profiles/user/missing.jpg")

        # THEN
        extra = mock_logger.info.call_args[1]["extra"]
        assert extra["event"] == "s3_open_miss"
        assert extra["s3_error_code"] == code
        assert extra["s3_http_status"] == 404

    def test_miss_event_leaves_out_the_status_the_gateway_did_not_give(self):
        """A miss without response metadata carries the code and no status key."""
        # GIVEN
        client = MagicMock()
        client.get_object.side_effect = _client_error("NoSuchKey")
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        with patch("api.services.storage.railway_bucket_storage_service.logger") as mock_logger:
            service.open("profiles/user/missing.jpg")

        # THEN
        extra = mock_logger.info.call_args[1]["extra"]
        assert extra["s3_error_code"] == "NoSuchKey"
        assert "s3_http_status" not in extra

    def test_miss_event_does_not_carry_the_gateway_message(self):
        """The gateway message of a miss reaches neither the message nor any field."""
        # GIVEN
        sentinel = f"sentinel-{uuid4().hex}"
        client = MagicMock()
        client.get_object.side_effect = _client_error("NoSuchKey", status=404, message=sentinel)
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        with patch("api.services.storage.railway_bucket_storage_service.logger") as mock_logger:
            service.open("profiles/user/missing.jpg")

        # THEN
        call = mock_logger.info.call_args
        assert sentinel not in repr(call.args)
        assert all(sentinel not in repr(value) for value in call[1]["extra"].values())

    def test_logs_the_reported_size_and_the_time_to_headers(self):
        """The open event reports ContentLength and how long the headers took.

        duration_ms no longer covers the download, because the body has not been
        read at that point. It measures what the client waits for before the
        first byte arrives.
        """
        # GIVEN
        body = MagicMock(wraps=BytesIO(b"image bytes"))
        client = MagicMock()
        client.get_object.return_value = {
            "Body": body,
            "ContentType": "image/png",
            "ContentLength": 11,
        }
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        with patch("api.services.storage.railway_bucket_storage_service.logger") as mock_logger:
            service.open("profiles/user/abc.png")

        # THEN
        extra = mock_logger.info.call_args[1]["extra"]
        assert extra["event"] == "s3_open"
        assert extra["size_bytes"] == 11
        assert "duration_ms" in extra
        body.read.assert_not_called()

    def test_logs_failure_with_exc_info(self):
        """A non-absence failure logs an error carrying exc_info."""
        # GIVEN
        client = MagicMock()
        client.get_object.side_effect = _client_error("AccessDenied")
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        with (
            patch("api.services.storage.railway_bucket_storage_service.logger") as mock_logger,
            pytest.raises(StorageError),
        ):
            service.open("profiles/user/denied.jpg")

        # THEN
        assert mock_logger.error.call_args[1]["extra"]["event"] == "s3_open_failed"
        assert mock_logger.error.call_args[1]["exc_info"] is not None


class TestDelete:
    """Tests for deleting an object."""

    def test_deletes_object_and_returns_true(self):
        """Deletes the object and reports success."""
        # GIVEN
        client = MagicMock()
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        result = service.delete("profiles/user/abc.jpg")

        # THEN
        assert result is True
        client.delete_object.assert_called_once_with(
            Bucket="test-bucket", Key="profiles/user/abc.jpg"
        )

    def test_raises_delete_error_on_failure(self):
        """Wraps a client failure in StorageDeleteError."""
        # GIVEN
        client = MagicMock()
        client.delete_object.side_effect = Exception("boom")
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN/THEN
        with pytest.raises(StorageDeleteError, match="Failed to delete") as raised:
            service.delete("profiles/user/abc.jpg")
        assert str(raised.value) == "Failed to delete file"

    def test_logs_success_event(self):
        """A successful delete logs an s3_delete event."""
        # GIVEN
        client = MagicMock()
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        with patch("api.services.storage.railway_bucket_storage_service.logger") as mock_logger:
            service.delete("profiles/user/abc.jpg")

        # THEN
        assert mock_logger.info.call_args[1]["extra"]["event"] == "s3_delete"

    def test_logs_failure_with_exc_info(self):
        """A failed delete logs an error carrying exc_info before raising."""
        # GIVEN
        client = MagicMock()
        client.delete_object.side_effect = Exception("boom")
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        with (
            patch("api.services.storage.railway_bucket_storage_service.logger") as mock_logger,
            pytest.raises(StorageDeleteError),
        ):
            service.delete("profiles/user/abc.jpg")

        # THEN
        assert mock_logger.error.call_args[1]["extra"]["event"] == "s3_delete_failed"
        assert mock_logger.error.call_args[1]["exc_info"] is not None


class TestAccountPrefix:
    """Tests for the prefix that holds everything of one account."""

    def test_ends_with_a_slash(self):
        """The slash keeps the prefix from matching a longer id."""
        # WHEN/THEN
        assert account_prefix("user-1") == "profiles/user-1/"

    def test_refuses_an_empty_id(self):
        """An empty id would reach wider than one account."""
        # WHEN/THEN
        with pytest.raises(ValueError, match="id"):
            account_prefix("")


class TestListObjects:
    """Tests for listing the objects under a prefix."""

    def test_returns_every_page(self):
        """Two pages of a listing come back as one sequence, with the time of each object."""
        # GIVEN
        client = FakeS3Client(page_size=2)
        keys = [f"profiles/user-1/{number}.jpg" for number in range(3)]
        for key in keys:
            client.store(key, age=timedelta(hours=2))

        # WHEN
        listed = list(fake_bucket_storage(client).list_objects("profiles/user-1/"))

        # THEN
        assert [item.key for item in listed] == keys
        assert [item.last_modified for item in listed] == [client.objects[key][1] for key in keys]

    def test_leaves_out_an_id_that_begins_with_this_one(self):
        """The prefix of one account does not match an id that only starts with its id."""
        # GIVEN
        client = FakeS3Client()
        client.store("profiles/user-1/own.jpg")
        client.store("profiles/user-12/neighbour.jpg")

        # WHEN
        listed = list(fake_bucket_storage(client).list_objects(account_prefix("user-1")))

        # THEN
        assert [item.key for item in listed] == ["profiles/user-1/own.jpg"]


class TestDeleteMany:
    """Tests for deleting several objects."""

    def test_deletes_in_batches_of_a_thousand(self):
        """S3 takes at most 1000 keys a call."""
        # GIVEN
        client = FakeS3Client()
        keys = [f"profiles/user-1/{number:04d}.jpg" for number in range(2001)]
        for key in keys:
            client.store(key)

        # WHEN
        fake_bucket_storage(client).delete_many(keys)

        # THEN
        assert [len(batch) for batch in client.batches] == [1000, 1000, 1]
        assert client.objects == {}

    def test_asks_quietly_and_logs_the_count(self):
        """The answer lists only the failed keys, and a batch that went through is logged."""
        # GIVEN
        client = MagicMock()
        client.delete_objects.return_value = {}
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        with patch("api.services.storage.railway_bucket_storage_service.logger") as mock_logger:
            service.delete_many(["a", "b"])

        # THEN
        client.delete_objects.assert_called_once_with(
            Bucket="test-bucket",
            Delete={"Objects": [{"Key": "a"}, {"Key": "b"}], "Quiet": True},
        )
        extra = mock_logger.info.call_args[1]["extra"]
        assert (extra["event"], extra["count"]) == ("s3_delete_many", 2)
        assert "duration_ms" in extra

    def test_makes_no_call_for_no_keys(self):
        """There is nothing to ask the bucket."""
        # GIVEN
        client = MagicMock()

        # WHEN
        RailwayBucketStorageService(_settings(), client=client).delete_many([])

        # THEN
        client.delete_objects.assert_not_called()

    def test_an_error_for_one_key_raises_and_stops(self):
        """A 200 answer with Errors is a failure, and the next batch is not tried."""
        # GIVEN
        client = FakeS3Client()
        keys = [f"profiles/user-1/{number:04d}.jpg" for number in range(1001)]
        for key in keys:
            client.store(key)
        client.refused.add(keys[0])

        # WHEN
        with (
            patch("api.services.storage.railway_bucket_storage_service.logger") as mock_logger,
            pytest.raises(StorageDeleteError),
        ):
            fake_bucket_storage(client).delete_many(keys)

        # THEN
        assert len(client.batches) == 1
        extra = mock_logger.error.call_args[1]["extra"]
        assert extra["event"] == "s3_delete_failed"
        assert extra["s3_error_code"] == "AccessDenied"
        assert extra["count"] == 1000
        assert extra["failed_count"] == 1
        assert "duration_ms" in extra
        mock_logger.info.assert_not_called()


class TestDeleteAccount:
    """Tests for deleting everything an account holds."""

    def test_deletes_only_the_accounts_own_objects(self):
        """A neighbour whose id shares the first characters keeps its objects."""
        # GIVEN
        user_id = UUID("11111111-1111-1111-1111-111111111111")
        neighbour = UUID("11111111-1111-1111-1111-111111111112")
        client = FakeS3Client(page_size=2)
        for number in range(3):
            client.store(f"profiles/{user_id}/{number}.jpg")
        client.store(f"profiles/{neighbour}/0.jpg")

        # WHEN
        keys = fake_bucket_storage(client).delete_account(user_id)

        # THEN
        assert keys == [f"profiles/{user_id}/{number}.jpg" for number in range(3)]
        assert list(client.objects) == [f"profiles/{neighbour}/0.jpg"]

    def test_an_account_without_objects_costs_one_listing(self):
        """Nothing is listed, so nothing is deleted."""
        # GIVEN
        client = FakeS3Client()

        # WHEN
        keys = fake_bucket_storage(client).delete_account(uuid4())

        # THEN
        assert keys == []
        assert client.batches == []

    def test_a_listing_that_fails_deletes_nothing(self):
        """The failure reaches the caller as a storage error."""
        # GIVEN
        user_id = uuid4()
        client = FakeS3Client()
        client.store(f"profiles/{user_id}/0.jpg")
        client.broken.add("list_objects_v2")

        # WHEN/THEN
        with pytest.raises(StorageError):
            fake_bucket_storage(client).delete_account(user_id)
        assert client.batches == []


class TestIsNotFound:
    """Tests for reading an S3 error as an absent object."""

    @pytest.mark.parametrize("code", ["NoSuchKey", "NoSuchBucket", "404", "NotFound"])
    def test_true_for_a_missing_object_code(self, code):
        """A missing-object or missing-bucket code counts as absence."""
        # WHEN/THEN
        assert RailwayBucketStorageService._is_not_found(_client_error(code)) is True

    @pytest.mark.parametrize("code", [None, "", "AccessDenied"])
    def test_false_for_an_absent_or_other_code(self, code):
        """An empty, missing or unrelated code is not absence; None is not read as "None"."""
        # WHEN/THEN
        assert RailwayBucketStorageService._is_not_found(_client_error(code)) is False

    def test_false_for_a_non_client_error(self):
        """An error that is not a ClientError is never absence."""
        # WHEN/THEN
        assert RailwayBucketStorageService._is_not_found(RuntimeError("NoSuchKey")) is False


@dataclass(frozen=True)
class _FailingOperation:
    """One storage operation, how to call it and what its failure looks like."""

    client_method: str
    call: Callable[[RailwayBucketStorageService], object]
    error_type: type[Exception]
    message: str
    event: str


_FAILING_OPERATIONS = [
    pytest.param(
        _FailingOperation(
            "put_object",
            lambda service: service.upload(b"image data", "image/jpeg", "user-123"),
            StorageUploadError,
            "Failed to upload file",
            "s3_upload_failed",
        ),
        id="upload",
    ),
    pytest.param(
        _FailingOperation(
            "get_object",
            lambda service: service.open("profiles/user/abc.jpg"),
            StorageError,
            "Failed to read file",
            "s3_open_failed",
        ),
        id="open",
    ),
    pytest.param(
        _FailingOperation(
            "delete_object",
            lambda service: service.delete("profiles/user/abc.jpg"),
            StorageDeleteError,
            "Failed to delete file",
            "s3_delete_failed",
        ),
        id="delete",
    ),
    pytest.param(
        _FailingOperation(
            "get_paginator",
            lambda service: list(service.list_objects("profiles/user/")),
            StorageError,
            "Failed to list files",
            "s3_list_failed",
        ),
        id="list",
    ),
    pytest.param(
        _FailingOperation(
            "delete_objects",
            lambda service: service.delete_many(["profiles/user/abc.jpg"]),
            StorageDeleteError,
            "Failed to delete files",
            "s3_delete_failed",
        ),
        id="delete-many",
    ),
]


@pytest.fixture(params=_FAILING_OPERATIONS)
def operation(request: pytest.FixtureRequest) -> _FailingOperation:
    """Each storage operation that logs an ERROR record on failure."""
    param: _FailingOperation = request.param
    return param


def _fail(operation: _FailingOperation, error: Exception) -> tuple[Any, Exception]:
    """Run an operation whose client raises ``error``.

    :return: The ERROR log call and the storage exception that was raised.
    """
    client = MagicMock()
    getattr(client, operation.client_method).side_effect = error
    service = RailwayBucketStorageService(_settings(), client=client)
    with (
        patch("api.services.storage.railway_bucket_storage_service.logger") as mock_logger,
        pytest.raises(operation.error_type) as raised,
    ):
        operation.call(service)
    return mock_logger.error.call_args, raised.value


class TestGatewayErrorFields:
    """The failure records carry the gateway's code and status, never its message."""

    def test_carries_the_code_and_the_http_status(self, operation):
        """A ClientError with a code and a status puts both on the record."""
        # GIVEN
        error = _client_error("AccessDenied", status=403)

        # WHEN
        call, _ = _fail(operation, error)

        # THEN
        extra = call[1]["extra"]
        assert extra["event"] == operation.event
        assert extra["s3_error_code"] == "AccessDenied"
        assert extra["s3_http_status"] == 403

    def test_leaves_out_the_status_when_response_metadata_is_missing(self, operation):
        """Without ResponseMetadata the record has the code and no status key."""
        # GIVEN
        error = _client_error("AccessDenied")

        # WHEN
        call, _ = _fail(operation, error)

        # THEN
        extra = call[1]["extra"]
        assert extra["s3_error_code"] == "AccessDenied"
        assert "s3_http_status" not in extra

    @pytest.mark.parametrize("status", ["403", True], ids=["string", "bool"])
    def test_leaves_out_a_status_that_is_not_an_integer(self, operation, status):
        """A string or a bool is no HTTP status, so the key is absent and the code stays."""
        # GIVEN
        error = _client_error("AccessDenied", status=status)

        # WHEN
        call, _ = _fail(operation, error)

        # THEN
        extra = call[1]["extra"]
        assert extra["s3_error_code"] == "AccessDenied"
        assert "s3_http_status" not in extra

    @pytest.mark.parametrize("code", ["", None], ids=["empty", "none"])
    def test_leaves_out_an_empty_code(self, operation, code):
        """An empty <Code/> element parses to no code, so the key is absent."""
        # GIVEN
        error = _client_error(code, status=500)

        # WHEN
        call, _ = _fail(operation, error)

        # THEN
        extra = call[1]["extra"]
        assert "s3_error_code" not in extra
        assert extra["s3_http_status"] == 500

    @pytest.mark.parametrize(
        "error",
        [
            ParamValidationError(report="x"),
            EndpointConnectionError(endpoint_url="https://bucket.invalid"),
            RuntimeError("boom"),
        ],
        ids=["param-validation", "endpoint-connection", "plain-exception"],
    )
    def test_adds_nothing_for_an_error_without_a_gateway_response(self, operation, error):
        """An error that never reached the gateway has neither field."""
        # WHEN
        call, _ = _fail(operation, error)

        # THEN
        extra = call[1]["extra"]
        assert "s3_error_code" not in extra
        assert "s3_http_status" not in extra

    def test_the_gateway_message_reaches_neither_the_record_nor_the_exception(self, operation):
        """A runtime sentinel in the gateway message appears nowhere we emit or raise."""
        # GIVEN
        sentinel = f"sentinel-{uuid4().hex}"
        error = _client_error("AccessDenied", status=403, message=sentinel)

        # WHEN
        call, raised = _fail(operation, error)

        # THEN
        assert sentinel not in repr(call.args)
        assert all(sentinel not in repr(value) for value in call[1]["extra"].values())
        assert sentinel not in str(raised)
        assert str(raised) == operation.message
        assert raised.__cause__ is error


@pytest.fixture
def formatted_storage_logs() -> Iterator[dict[str, StringIO]]:
    """Attach the production JSON and text formatters to the storage logger.

    The logger's handlers, level and propagation are put back afterwards.

    :return: The streams the two handlers write to, keyed ``json`` and ``text``.
    """
    logger = logging.getLogger("api.service.storage")
    saved = (logger.handlers[:], logger.level, logger.propagate)
    streams = {"json": StringIO(), "text": StringIO()}
    formatters: dict[str, logging.Formatter] = {
        "json": JsonLogFormatter(),
        "text": SafeTextFormatter(),
    }
    for name, stream in streams.items():
        handler = logging.StreamHandler(stream)
        handler.setFormatter(formatters[name])
        logger.addHandler(handler)
    logger.setLevel(logging.ERROR)
    logger.propagate = False
    try:
        yield streams
    finally:
        logger.handlers[:] = saved[0]
        logger.setLevel(saved[1])
        logger.propagate = saved[2]


class TestFormattedFailureRecords:
    """A failure record, run through the real formatters, keeps the fields and drops the message."""

    def test_the_gateway_message_survives_neither_formatter(
        self, operation, formatted_storage_logs
    ):
        """The JSON line has the code and status; no output holds the message, traceback included."""
        # GIVEN
        sentinel = f"sentinel-{uuid4().hex}"
        error = _client_error("AccessDenied", status=403, message=sentinel)
        client = MagicMock()
        getattr(client, operation.client_method).side_effect = error
        service = RailwayBucketStorageService(_settings(), client=client)

        # WHEN
        with pytest.raises(operation.error_type):
            operation.call(service)

        # THEN
        json_output = formatted_storage_logs["json"].getvalue()
        text_output = formatted_storage_logs["text"].getvalue()
        record = json.loads(json_output)
        assert record["event"] == operation.event
        assert record["s3_error_code"] == "AccessDenied"
        assert record["s3_http_status"] == 403
        assert "ClientError" in record["exception"]
        assert "ClientError" in text_output
        assert sentinel not in json_output
        assert sentinel not in text_output

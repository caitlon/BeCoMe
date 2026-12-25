"""Tests for photo upload, delete, and proxy endpoints."""

import itertools
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import QueuePool
from sqlmodel import Session, select

from api.auth.revocation_store import InMemoryRevocationStore
from api.db.models import User
from api.dependencies import get_storage_service
from api.exceptions import AccountHasOwnedProjectsError
from api.services.account_deletion_service import AccountDeletionService
from api.services.storage import validation
from api.services.storage.base import StorageService
from api.services.storage.exceptions import (
    StorageDeleteError,
    StorageError,
    StorageUploadError,
)
from api.services.user_service import UserService
from api.utils.stored_object import DEFAULT_CHUNK_SIZE, StoredObject
from tests.integration.api.conftest import (
    app_session,
    auth_header,
    build_test_app,
    create_project,
    delete_account,
    register_and_login,
)
from tests.shared.database import sqlite_engine
from tests.shared.fake_s3 import FakeS3Client, fake_bucket_storage


def _image_bytes(width: int = 8, height: int = 8, image_format: str = "JPEG") -> bytes:
    """Encode a real image, so uploads face the same decoder the endpoint uses.

    Hand-written magic bytes were enough while only the signature was checked, but the
    dimension guard actually parses the header. A fake would be rejected as corrupt
    and the test would pass for the wrong reason.
    """
    buffer = BytesIO()
    mode = "L" if image_format == "PNG" else "RGB"
    Image.new(mode, (width, height), 120).save(buffer, format=image_format)
    return buffer.getvalue()


VALID_JPEG_BYTES = _image_bytes()
NEW_JPEG_BYTES = _image_bytes(16, 16)
OTHER_JPEG_BYTES = _image_bytes(24, 24)

# Invalid file (text pretending to be JPEG)
INVALID_FILE_BYTES = b"This is not an image file"

LOST = OperationalError("COMMIT", {}, Exception("connection lost"))

# Object key the mocked storage returns for an upload.
UPLOADED_KEY = "profiles/test/deadbeef0001.jpg"

# A versioned photo URL always maps to the same bytes, so it is cacheable forever.
IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"

# The bare path has no version, so its bytes change with the photo and it gets a short TTL.
SHORT_CACHE_CONTROL = "public, max-age=300"


def _photo_stream(data: bytes = VALID_JPEG_BYTES) -> MagicMock:
    """Wrap a photo body in a mock, so its read and close calls are observable."""
    return MagicMock(wraps=BytesIO(data))


def _stored_photo(
    stream: MagicMock | None = None, chunk_size: int = DEFAULT_CHUNK_SIZE
) -> StoredObject:
    """Build an open handle over an in-memory photo body.

    ``open`` hands back a single-use handle, so every call needs a fresh one.
    A shared instance would arrive already closed on the second request.
    """
    return StoredObject(
        stream if stream is not None else _photo_stream(),
        "image/jpeg",
        len(VALID_JPEG_BYTES),
        chunk_size=chunk_size,
    )


def _keep_in_memory(storage: MagicMock) -> dict[str, bytes]:
    """Make the mocked storage keep its objects by key, and return them."""
    objects: dict[str, bytes] = {}
    numbers = itertools.count(1)

    def upload(content: bytes, _content_type: str, _user_id: str) -> str:
        key = f"profiles/test/{next(numbers):04d}.jpg"
        objects[key] = content
        return key

    def read(key: str) -> StoredObject | None:
        body = objects.get(key)
        return None if body is None else StoredObject(BytesIO(body), "image/jpeg", len(body))

    def clear(_user_id: UUID) -> list[str]:
        keys = list(objects)
        objects.clear()
        return keys

    storage.upload.side_effect = upload
    storage.delete.side_effect = lambda key: objects.pop(key, None)
    storage.delete_account.side_effect = clear
    storage.open.side_effect = read
    return objects


def _upload(client: TestClient, headers: dict[str, str], content: bytes = VALID_JPEG_BYTES):
    """Post a photo and return the raw response."""
    return client.post(
        "/api/v1/users/me/photo",
        headers=headers,
        files={"file": ("photo.jpg", content, "image/jpeg")},
    )


def _stored_key(client: TestClient, email: str) -> str | None:
    """Read the photo key that the account's row holds."""
    with app_session(client) as session:
        return session.exec(select(User.photo_url).where(User.email == email)).one()


def _paused_once(call: Callable) -> tuple[Callable, threading.Event, threading.Event]:
    """Wrap ``call`` so that its first call sets ``reached`` and waits for ``released``."""
    reached, released = threading.Event(), threading.Event()

    def paused(*args: object) -> object:
        if not reached.is_set():
            reached.set()
            assert released.wait(timeout=20), "the test never released the paused call"
        return call(*args)

    return paused, reached, released


def _while_held(
    held: Callable, reached: threading.Event, released: threading.Event, meanwhile: Callable
) -> tuple:
    """Run ``meanwhile`` while ``held`` waits at its paused call, and return both results."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            first = pool.submit(held)
            assert reached.wait(timeout=20), "the first request never reached the paused call"
            second = meanwhile()
        finally:
            released.set()
        return first.result(timeout=20), second


def _lost_commit(written: bool) -> Callable[[Session], None]:
    """Stand in for ``Session.commit`` on a connection that drops before or after the write."""
    commit = Session.commit

    def lose(session: Session) -> None:
        if written:
            commit(session)
        raise LOST

    return lose


@pytest.fixture
def client_with_mock_storage(test_engine):
    """Create a test client with a mocked storage service."""
    test_app = build_test_app(test_engine)

    mock_storage = MagicMock(spec=StorageService)
    mock_storage.upload.return_value = UPLOADED_KEY
    mock_storage.open.side_effect = lambda _key: _stored_photo()

    test_app.dependency_overrides[get_storage_service] = lambda: mock_storage

    with TestClient(test_app) as test_client:
        try:
            yield test_client, mock_storage
        finally:
            test_app.dependency_overrides.clear()


@pytest.fixture
def client_without_storage(test_engine):
    """Create a test client with the storage service disabled (None)."""
    test_app = build_test_app(test_engine)
    test_app.dependency_overrides[get_storage_service] = lambda: None

    with TestClient(test_app) as test_client:
        try:
            yield test_client
        finally:
            test_app.dependency_overrides.clear()


@pytest.fixture
def client_with_bucket(test_engine):
    """The real bucket storage over an S3 client in memory."""
    test_app = build_test_app(test_engine)
    bucket = FakeS3Client()
    storage = fake_bucket_storage(bucket)
    test_app.dependency_overrides[get_storage_service] = lambda: storage

    with TestClient(test_app) as test_client:
        yield test_client, bucket


@pytest.fixture
def client_on_file_database(tmp_path):
    """Mocked storage on a database that gives each request a connection of its own.

    For a test in which one request commits while another is still running: the in-memory
    engine of ``client_with_mock_storage`` has a single connection for all of them.
    """
    with sqlite_engine(f"sqlite:///{tmp_path / 'photo.db'}", poolclass=QueuePool) as engine:
        test_app = build_test_app(engine)
        mock_storage = MagicMock(spec=StorageService)
        mock_storage.upload.return_value = UPLOADED_KEY
        test_app.dependency_overrides[get_storage_service] = lambda: mock_storage

        with TestClient(test_app) as test_client:
            yield test_client, mock_storage


class TestPhotoUpload:
    """Tests for POST /api/v1/users/me/photo."""

    def test_upload_photo_success(self, client_with_mock_storage):
        """Successful upload returns the user with a photo proxy URL."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "photo@example.com")

        # WHEN
        response = client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("photo.jpg", VALID_JPEG_BYTES, "image/jpeg")},
        )

        # THEN
        assert response.status_code == 200
        url = response.json()["photo_url"]
        assert "/api/v1/users/" in url
        assert url.endswith("/photo?v=deadbeef0001")
        mock_storage.upload.assert_called_once()

    def test_upload_photo_invalid_content_type(self, client_with_mock_storage):
        """Upload with an invalid content type returns 400."""
        # GIVEN
        client, _ = client_with_mock_storage
        token = register_and_login(client, "photo@example.com")

        # WHEN
        response = client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("doc.pdf", b"PDF content", "application/pdf")},
        )

        # THEN
        assert response.status_code == 400
        assert "Invalid file type" in response.json()["detail"]

    def test_upload_rejects_a_decompression_bomb(self, client_with_mock_storage):
        """A small file declaring a huge canvas is rejected before it reaches storage.

        The 5 MB byte cap passes this file easily. The danger is the 25-megapixel
        canvas it declares, which costs hundreds of megabytes the moment it decodes.
        """
        # GIVEN a 5000x5000 PNG that weighs well under the size limit
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "bomb@example.com")
        bomb = _image_bytes(5000, 5000, "PNG")
        assert len(bomb) < 5 * 1024 * 1024

        # WHEN
        response = client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("huge.png", bomb, "image/png")},
        )

        # THEN
        assert response.status_code == 400
        assert "dimensions" in response.json()["detail"].lower()
        mock_storage.upload.assert_not_called()

    def test_upload_photo_content_mismatch(self, client_with_mock_storage):
        """Upload where content does not match the claimed type returns 400."""
        # GIVEN
        client, _ = client_with_mock_storage
        token = register_and_login(client, "photo@example.com")

        # WHEN: claim JPEG but send text
        response = client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("fake.jpg", INVALID_FILE_BYTES, "image/jpeg")},
        )

        # THEN
        assert response.status_code == 400
        assert "does not match" in response.json()["detail"]

    def test_upload_photo_too_large(self, client_with_mock_storage):
        """Upload exceeding 5MB returns 400."""
        # GIVEN
        client, _ = client_with_mock_storage
        token = register_and_login(client, "photo@example.com")
        large_file = VALID_JPEG_BYTES[:11] + b"\x00" * (6 * 1024 * 1024)  # >5MB

        # WHEN
        response = client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("large.jpg", large_file, "image/jpeg")},
        )

        # THEN
        assert response.status_code == 400
        assert "too large" in response.json()["detail"]

    def test_a_refused_type_has_a_code_and_is_logged(self, client_with_mock_storage):
        """A content type outside the allowed set answers with its own code."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "photo@example.com")

        # WHEN
        with patch("api.routes.users.logger") as mock_logger:
            response = client.post(
                "/api/v1/users/me/photo",
                headers=auth_header(token),
                files={"file": ("doc.pdf", b"PDF content", "application/pdf")},
            )

        # THEN
        assert response.status_code == 400
        assert response.json() == {
            "detail": "Invalid file type. Allowed: JPEG, PNG, GIF, WebP",
            "code": "photo_type_not_allowed",
        }
        assert mock_logger.warning.call_args.kwargs["extra"]["reason"] == "content_type"
        mock_storage.upload.assert_not_called()

    def test_an_oversized_file_has_a_code_and_is_logged(self, client_with_mock_storage):
        """A file over the byte cap answers with its own code."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "photo@example.com")
        large_file = VALID_JPEG_BYTES[:11] + b"\x00" * (6 * 1024 * 1024)

        # WHEN
        with patch("api.routes.users.logger") as mock_logger:
            response = client.post(
                "/api/v1/users/me/photo",
                headers=auth_header(token),
                files={"file": ("large.jpg", large_file, "image/jpeg")},
            )

        # THEN
        assert response.status_code == 400
        assert response.json() == {
            "detail": "File too large. Maximum size is 5 MB",
            "code": "photo_too_large",
        }
        assert mock_logger.warning.call_args.kwargs["extra"]["reason"] == "too_large"
        mock_storage.upload.assert_not_called()

    def test_a_content_mismatch_has_a_code_and_is_logged(self, client_with_mock_storage):
        """Bytes that are not the declared type answer with their own code."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "photo@example.com")

        # WHEN
        with patch("api.routes.users.logger") as mock_logger:
            response = client.post(
                "/api/v1/users/me/photo",
                headers=auth_header(token),
                files={"file": ("fake.jpg", INVALID_FILE_BYTES, "image/jpeg")},
            )

        # THEN
        assert response.status_code == 400
        assert response.json() == {
            "detail": "File content does not match declared type",
            "code": "photo_content_mismatch",
        }
        assert mock_logger.warning.call_args.kwargs["extra"]["reason"] == "content_mismatch"
        mock_storage.upload.assert_not_called()

    def test_a_corrupt_image_has_its_own_code_and_is_logged(self, client_with_mock_storage):
        """A file with a PNG signature that no decoder can read is not a size problem."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "photo@example.com")
        corrupt = b"\x89PNG\r\n\x1a\n" + b"garbage" * 10

        # WHEN
        with patch("api.routes.users.logger") as mock_logger:
            response = client.post(
                "/api/v1/users/me/photo",
                headers=auth_header(token),
                files={"file": ("broken.png", corrupt, "image/png")},
            )

        # THEN
        assert response.status_code == 400
        assert response.json() == {
            "detail": "The image could not be read. Try saving it again as JPEG or PNG.",
            "code": "photo_unreadable",
        }
        assert mock_logger.warning.call_args.kwargs["extra"]["reason"] == "unreadable"
        mock_storage.upload.assert_not_called()

    def test_the_stored_photo_is_turned_and_holds_no_metadata(self, client_with_mock_storage):
        """What reaches the storage is the picture, turned as its orientation tag says."""
        # GIVEN a 16x8 JPEG that its EXIF block turns by a quarter
        client, mock_storage = client_with_mock_storage
        objects = _keep_in_memory(mock_storage)
        token = register_and_login(client, "turned@example.com")
        exif = Image.Exif()
        exif[0x0112] = 6
        exif[0x010E] = "zz-description-zz"
        buffer = BytesIO()
        Image.new("RGB", (16, 8), 120).save(buffer, format="JPEG", exif=exif)

        # WHEN
        response = _upload(client, auth_header(token), buffer.getvalue())

        # THEN
        assert response.status_code == 200
        (stored,) = objects.values()
        assert b"zz-description-zz" not in stored
        with Image.open(BytesIO(stored)) as image:
            assert (image.size, dict(image.getexif())) == ((8, 16), {})

    def test_an_image_cut_after_its_header_is_unreadable(self, client_with_mock_storage):
        """A header that parses is not enough when the rest of the file is not there."""
        # GIVEN a PNG that ends in the middle of its pixel chunk
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "cut@example.com")
        cut = _image_bytes(image_format="PNG")[:-16]
        assert validation.validate_image_readable(cut)

        # WHEN
        with patch("api.routes.users.logger") as mock_logger:
            response = client.post(
                "/api/v1/users/me/photo",
                headers=auth_header(token),
                files={"file": ("cut.png", cut, "image/png")},
            )

        # THEN
        assert response.status_code == 400
        assert response.json()["code"] == "photo_unreadable"
        extra = mock_logger.warning.call_args.kwargs["extra"]
        assert (extra["reason"], extra["error_type"]) == ("unreadable", "UnreadableImageError")
        mock_storage.upload.assert_not_called()

    def test_an_oversized_canvas_has_a_code(self, client_with_mock_storage):
        """A small file declaring a huge canvas answers with its own code."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "bomb@example.com")

        # WHEN
        response = client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("huge.png", _image_bytes(5000, 5000, "PNG"), "image/png")},
        )

        # THEN
        assert response.status_code == 400
        assert response.json() == {
            "detail": (
                "Image dimensions are too large. Maximum is 8192 pixels per side "
                "and about 16.8 megapixels in total"
            ),
            "code": "photo_dimensions_too_large",
        }
        mock_storage.upload.assert_not_called()

    def test_upload_photo_storage_unavailable(self, client_without_storage):
        """Upload when storage is not configured returns 503."""
        # GIVEN
        client = client_without_storage
        token = register_and_login(client, "photo@example.com")

        # WHEN
        response = client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("photo.jpg", VALID_JPEG_BYTES, "image/jpeg")},
        )

        # THEN
        assert response.status_code == 503
        assert "not available" in response.json()["detail"]

    def test_upload_photo_storage_error(self, client_with_mock_storage):
        """An upload failure from storage returns 503."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        mock_storage.upload.side_effect = StorageUploadError("bucket error")
        token = register_and_login(client, "photo@example.com")

        # WHEN
        response = client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("photo.jpg", VALID_JPEG_BYTES, "image/jpeg")},
        )

        # THEN
        assert response.status_code == 503
        assert "Failed to upload" in response.json()["detail"]

    def test_upload_photo_replaces_old_photo(self, client_with_mock_storage):
        """Uploading a new photo deletes the previous object."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "photo@example.com")

        # Upload first photo
        client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("photo1.jpg", VALID_JPEG_BYTES, "image/jpeg")},
        )

        # WHEN: upload a second photo
        response = client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("photo2.jpg", VALID_JPEG_BYTES, "image/jpeg")},
        )

        # THEN
        assert response.status_code == 200
        mock_storage.delete.assert_called_once()  # Old object deleted

    @pytest.mark.parametrize("slow_step", ["check", "delete", "upload"])
    def test_a_slow_upload_does_not_stop_other_requests(self, client_with_mock_storage, slow_step):
        """A replacement upload that stops at one step leaves the worker answering.

        ``check`` is Pillow reading the image header, ``delete`` and ``upload`` are the two
        bucket calls. Each stops until a second request is answered.
        """
        # GIVEN an account that has a photo, so that the next upload replaces it
        client, mock_storage = client_with_mock_storage
        headers = auth_header(register_and_login(client, "slow-upload@example.com"))
        files = {"file": ("photo.jpg", VALID_JPEG_BYTES, "image/jpeg")}
        client.post("/api/v1/users/me/photo", headers=headers, files=files)

        reached, released = threading.Event(), threading.Event()
        readable = validation.validate_image_readable

        def stop(step: str) -> None:
            if step == slow_step:
                reached.set()
                assert released.wait(timeout=20), "the test never let the upload go on"

        def slow_check(content: bytes) -> bool:
            stop("check")
            return readable(content)

        def slow_upload(*_args: object) -> str:
            stop("upload")
            return UPLOADED_KEY

        mock_storage.delete.side_effect = lambda _key: stop("delete")
        mock_storage.upload.side_effect = slow_upload

        # WHEN the upload is in the slow step and another request comes
        with (
            patch.object(validation, "validate_image_readable", side_effect=slow_check),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            try:
                upload = pool.submit(
                    client.post, "/api/v1/users/me/photo", headers=headers, files=files
                )
                assert reached.wait(timeout=20), "the upload never reached the slow step"
                other = pool.submit(client.get, "/api/v1/health").result(timeout=5)
            finally:
                released.set()
            response = upload.result(timeout=20)

        # THEN
        assert other.status_code == 200
        assert response.status_code == 200

    def test_an_upload_that_outlives_its_account_removes_its_object(self, client_on_file_database):
        """An account deleted while the bucket answers leaves no object behind."""
        # GIVEN an upload that waits for the bucket
        client, mock_storage = client_on_file_database
        token = register_and_login(client, "gone-mid-upload@example.com")
        new_key = "profiles/test/deadbeef0002.jpg"
        reached, released = threading.Event(), threading.Event()

        def slow_upload(*_args: object) -> str:
            reached.set()
            assert released.wait(timeout=20), "the test never let the upload go on"
            return new_key

        mock_storage.upload.side_effect = slow_upload

        # WHEN the account is deleted before the bucket answers
        with (
            patch("api.routes.users.logger") as mock_logger,
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            try:
                upload = pool.submit(
                    client.post,
                    "/api/v1/users/me/photo",
                    headers=auth_header(token),
                    files={"file": ("photo.jpg", VALID_JPEG_BYTES, "image/jpeg")},
                )
                assert reached.wait(timeout=20), "the upload never reached storage"
                deletion = delete_account(client, token)
            finally:
                released.set()
            response = upload.result(timeout=20)

        # THEN
        assert deletion.status_code == 204
        assert response.status_code == 401
        assert response.json() == {"detail": "Could not validate credentials"}
        mock_storage.delete.assert_called_once_with(new_key)
        assert mock_logger.warning.call_args.kwargs["extra"]["event"] == "photo_upload_account_gone"

    @pytest.mark.parametrize(
        ("broken_call", "error", "status_code", "served"),
        [
            ("upload", StorageUploadError("bucket error"), 503, VALID_JPEG_BYTES),
            ("delete", StorageDeleteError("bucket error"), 200, NEW_JPEG_BYTES),
        ],
    )
    def test_a_bucket_fault_during_a_replacement_leaves_a_photo_served(
        self, client_with_mock_storage, broken_call, error, status_code, served
    ):
        """A refused upload keeps the old photo; an old object that stays fails nothing."""
        # GIVEN an account with a photo
        client, mock_storage = client_with_mock_storage
        _keep_in_memory(mock_storage)
        headers = auth_header(register_and_login(client, "bucket-fault@example.com"))
        user_id = client.get("/api/v1/users/me", headers=headers).json()["id"]
        _upload(client, headers)
        getattr(mock_storage, broken_call).side_effect = error

        # WHEN
        response = _upload(client, headers, NEW_JPEG_BYTES)

        # THEN
        assert response.status_code == status_code
        assert client.get(f"/api/v1/users/{user_id}/photo").content == served

    @pytest.mark.parametrize(
        ("written", "readable", "status_code", "left"),
        [
            (True, True, 200, [NEW_JPEG_BYTES]),
            (False, True, 500, [VALID_JPEG_BYTES]),
            (True, False, 500, [VALID_JPEG_BYTES, NEW_JPEG_BYTES]),
        ],
    )
    def test_a_commit_that_raises_is_settled_by_the_row(
        self, client_with_mock_storage, written, readable, status_code, left
    ):
        """The row decides what is deleted; a row that cannot be read keeps both objects."""
        # GIVEN an account with a photo, and a commit that loses the connection
        client, mock_storage = client_with_mock_storage
        objects = _keep_in_memory(mock_storage)
        email = "commit-raises@example.com"
        headers = auth_header(register_and_login(client, email))
        _upload(client, headers)
        read_row, reads = UserService._lock_user, []

        def read_or_lose(*args: object, **kwargs: bool) -> object:
            reads.append(args)
            if len(reads) > 1 and not readable:
                raise LOST
            return read_row(*args, **kwargs)

        # WHEN
        with (
            patch.object(Session, "commit", _lost_commit(written)),
            patch.object(UserService, "_lock_user", read_or_lose),
        ):
            quiet = TestClient(client.app, raise_server_exceptions=False)
            response = _upload(quiet, headers, NEW_JPEG_BYTES)

        # THEN
        assert response.status_code == status_code
        assert list(objects.values()) == left
        assert _stored_key(client, email) in objects

    @pytest.mark.parametrize(
        ("held", "meanwhile"),
        [("upload", "other upload"), ("upload", "removal"), ("removal", "upload")],
    )
    def test_overlapping_changes_leave_only_the_rows_object(
        self, client_on_file_database, held, meanwhile
    ):
        """Whichever request ends last, no object is left that the row does not point at."""
        # GIVEN an account with a photo
        client, mock_storage = client_on_file_database
        objects = _keep_in_memory(mock_storage)
        email = "overlap@example.com"
        headers = auth_header(register_and_login(client, email))
        _upload(client, headers)
        requests = {
            "upload": lambda: _upload(client, headers, NEW_JPEG_BYTES),
            "other upload": lambda: _upload(client, headers, OTHER_JPEG_BYTES),
            "removal": lambda: client.delete("/api/v1/users/me/photo", headers=headers),
        }
        bucket_call = mock_storage.upload if held == "upload" else mock_storage.delete
        bucket_call.side_effect, reached, released = _paused_once(bucket_call.side_effect)

        # WHEN one request waits for the bucket while the other one runs from start to end
        responses = _while_held(requests[held], reached, released, requests[meanwhile])

        # THEN
        assert [response.is_success for response in responses] == [True, True]
        assert list(objects.values()) == [NEW_JPEG_BYTES]
        assert list(objects) == [_stored_key(client, email)]

    def test_upload_photo_unauthorized(self, client_with_mock_storage):
        """Upload without an auth token returns 401."""
        # GIVEN
        client, _ = client_with_mock_storage

        # WHEN
        response = client.post(
            "/api/v1/users/me/photo",
            files={"file": ("photo.jpg", VALID_JPEG_BYTES, "image/jpeg")},
        )

        # THEN
        assert response.status_code == 401


class TestPhotoDelete:
    """Tests for DELETE /api/v1/users/me/photo."""

    def test_delete_photo_success(self, client_with_mock_storage):
        """Deleting a photo removes it from storage and clears the DB."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "photo@example.com")
        client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("photo.jpg", VALID_JPEG_BYTES, "image/jpeg")},
        )

        # WHEN
        response = client.delete("/api/v1/users/me/photo", headers=auth_header(token))

        # THEN
        assert response.status_code == 204
        mock_storage.delete.assert_called()
        profile = client.get("/api/v1/users/me", headers=auth_header(token))
        assert profile.json()["photo_url"] is None

    def test_delete_photo_no_photo(self, client_with_mock_storage):
        """Deleting when no photo exists is a no-op returning 204."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "photo@example.com")

        # WHEN
        response = client.delete("/api/v1/users/me/photo", headers=auth_header(token))

        # THEN
        assert response.status_code == 204
        mock_storage.delete.assert_not_called()

    def test_delete_photo_storage_error_still_clears_db(self, client_with_mock_storage):
        """Deletion continues even when storage removal fails."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "photo@example.com")
        client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("photo.jpg", VALID_JPEG_BYTES, "image/jpeg")},
        )
        mock_storage.delete.side_effect = StorageDeleteError("bucket error")

        # WHEN
        response = client.delete("/api/v1/users/me/photo", headers=auth_header(token))

        # THEN
        assert response.status_code == 204
        profile = client.get("/api/v1/users/me", headers=auth_header(token))
        assert profile.json()["photo_url"] is None

    def test_delete_photo_of_an_account_deleted_meanwhile(self, client_on_file_database):
        """An account deleted while the removal runs is still a 204, with no deletion record."""
        # GIVEN a photo removal that waits before it writes the row
        client, _ = client_on_file_database
        token = register_and_login(client, "gone-mid-delete@example.com")
        _upload(client, auth_header(token))
        paused, reached, released = _paused_once(UserService.replace_photo_key)

        # WHEN the account is deleted before the row is written
        with (
            patch("api.routes.users.logger") as mock_logger,
            patch.object(UserService, "replace_photo_key", paused),
        ):
            response, deletion = _while_held(
                lambda: client.delete("/api/v1/users/me/photo", headers=auth_header(token)),
                reached,
                released,
                lambda: delete_account(client, token),
            )

        # THEN
        assert deletion.status_code == 204
        assert response.status_code == 204
        mock_logger.info.assert_not_called()

    def test_a_removal_that_was_written_but_raised_deletes_the_object(
        self, client_with_mock_storage
    ):
        """The row no longer points at the photo, so the removal goes on to the bucket."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        objects = _keep_in_memory(mock_storage)
        headers = auth_header(register_and_login(client, "removal-raises@example.com"))
        _upload(client, headers)

        # WHEN
        with (
            patch("api.services.user_service.logger") as mock_logger,
            patch.object(Session, "commit", _lost_commit(written=True)),
        ):
            response = client.delete("/api/v1/users/me/photo", headers=headers)

        # THEN
        assert response.status_code == 204
        assert objects == {}
        assert mock_logger.warning.call_args.kwargs["extra"]["event"] == "photo_key_commit_doubtful"

    def test_delete_photo_unauthorized(self, client_with_mock_storage):
        """Delete without an auth token returns 401."""
        # GIVEN
        client, _ = client_with_mock_storage

        # WHEN
        response = client.delete("/api/v1/users/me/photo")

        # THEN
        assert response.status_code == 401


class TestPhotoProxy:
    """Tests for GET /api/v1/users/{user_id}/photo."""

    @staticmethod
    def _user_with_photo(client, email: str) -> str:
        """Register a user, upload a photo, and return the user id."""
        token = register_and_login(client, email)
        user_id = client.get("/api/v1/users/me", headers=auth_header(token)).json()["id"]
        client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("photo.jpg", VALID_JPEG_BYTES, "image/jpeg")},
        )
        return str(user_id)

    def test_streams_photo_bytes(self, client_with_mock_storage):
        """The proxy streams the stored object with its content type and size."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        user_id = self._user_with_photo(client, "proxy@example.com")

        # WHEN: public endpoint, no auth header
        response = client.get(f"/api/v1/users/{user_id}/photo")

        # THEN
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("image/jpeg")
        assert response.headers["content-length"] == str(len(VALID_JPEG_BYTES))
        assert response.content == VALID_JPEG_BYTES
        mock_storage.open.assert_called_with(UPLOADED_KEY)

    def test_pulls_the_body_in_chunks_instead_of_buffering_it(self, client_with_mock_storage):
        """The route hands the open stream to the response, chunk by chunk.

        With a chunk size below the payload, a buffering route would show a single
        read; a streaming one shows one read per chunk plus the closing empty read.
        """
        # GIVEN a handle that yields the photo four bytes at a time
        client, mock_storage = client_with_mock_storage
        user_id = self._user_with_photo(client, "chunked@example.com")
        stream = _photo_stream()
        mock_storage.open.side_effect = None
        mock_storage.open.return_value = _stored_photo(stream, chunk_size=4)

        # WHEN
        response = client.get(f"/api/v1/users/{user_id}/photo")

        # THEN one read per chunk, plus the empty read that ends the stream
        assert response.content == VALID_JPEG_BYTES
        expected_reads = -(-len(VALID_JPEG_BYTES) // 4) + 1
        assert stream.read.call_count == expected_reads

    def test_sets_an_immutable_year_long_cache_header(self, client_with_mock_storage):
        """A versioned photo URL is cacheable indefinitely."""
        # GIVEN
        client, _ = client_with_mock_storage
        user_id = self._user_with_photo(client, "cached@example.com")

        # WHEN
        response = client.get(f"/api/v1/users/{user_id}/photo?v=deadbeef0001")

        # THEN
        assert response.headers["cache-control"] == IMMUTABLE_CACHE_CONTROL

    def test_an_unversioned_url_is_not_pinned_for_a_year(self, client_with_mock_storage):
        """
        GIVEN a photo requested through the bare path, with no version parameter
        WHEN the response is served
        THEN it carries the short cache header instead of the immutable one

        The bare path is a stable URL whose bytes change when the photo does. Nothing
        the API emits looks like that, but pinning it in a shared cache would serve one
        person's replaced avatar to everyone who asked for a year.
        """
        # GIVEN
        client, _ = client_with_mock_storage
        user_id = self._user_with_photo(client, "unversioned@example.com")

        # WHEN
        response = client.get(f"/api/v1/users/{user_id}/photo")

        # THEN
        assert response.headers["cache-control"] == SHORT_CACHE_CONTROL
        assert response.headers["cache-control"] != IMMUTABLE_CACHE_CONTROL

    def test_a_version_that_is_not_the_current_one_is_not_pinned(self, client_with_mock_storage):
        """
        GIVEN a photo requested with a version token that is stale or invented
        WHEN the response is served
        THEN it carries the short cache header, not the immutable one

        The route always serves whatever photo the account holds now, so a `v` that
        names some other key describes bytes that already changed once and can change
        again. Treating presence alone as proof of immutability would let anyone pin a
        replaceable avatar in a shared cache for a year under a URL of their choosing.
        """
        # GIVEN
        client, _ = client_with_mock_storage
        user_id = self._user_with_photo(client, "stale-version@example.com")

        # WHEN
        response = client.get(f"/api/v1/users/{user_id}/photo?v=notthecurrentkey")

        # THEN
        assert response.headers["cache-control"] == SHORT_CACHE_CONTROL

    def test_closes_the_stream_once_the_response_is_written(self, client_with_mock_storage):
        """The bucket connection is released, not left in the pool."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        user_id = self._user_with_photo(client, "closed@example.com")
        stream = _photo_stream()
        stored = _stored_photo(stream)
        mock_storage.open.side_effect = None
        mock_storage.open.return_value = stored

        # WHEN
        response = client.get(f"/api/v1/users/{user_id}/photo")

        # THEN the handle is released once, though two paths try to release it
        assert response.status_code == 200
        assert stored.closed is True
        stream.close.assert_called_once()

    def test_returns_404_when_the_user_does_not_exist(self, client_with_mock_storage):
        """An unknown user id returns 404 without reaching storage."""
        # GIVEN
        client, mock_storage = client_with_mock_storage

        # WHEN
        response = client.get(f"/api/v1/users/{uuid.uuid4()}/photo")

        # THEN
        assert response.status_code == 404
        mock_storage.open.assert_not_called()

    def test_returns_404_when_user_has_no_photo(self, client_with_mock_storage):
        """The proxy returns 404 when the user has no photo set."""
        # GIVEN
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "nophoto@example.com")
        user_id = client.get("/api/v1/users/me", headers=auth_header(token)).json()["id"]

        # WHEN
        response = client.get(f"/api/v1/users/{user_id}/photo")

        # THEN
        assert response.status_code == 404
        mock_storage.open.assert_not_called()

    def test_returns_404_when_storage_unavailable(self, client_without_storage):
        """The proxy returns 404 when storage is not configured."""
        # GIVEN
        client = client_without_storage

        # WHEN
        response = client.get(f"/api/v1/users/{uuid.uuid4()}/photo")

        # THEN
        assert response.status_code == 404

    def test_returns_404_when_stored_object_missing(self, client_with_mock_storage):
        """The proxy returns 404 when the key is set but the object is gone from storage."""
        # GIVEN: a user with a photo whose backing object has since disappeared
        client, mock_storage = client_with_mock_storage
        user_id = self._user_with_photo(client, "gone@example.com")
        mock_storage.open.side_effect = None
        mock_storage.open.return_value = None

        # WHEN
        response = client.get(f"/api/v1/users/{user_id}/photo")

        # THEN
        assert response.status_code == 404

    def test_storage_fault_does_not_leak_the_bucket_details(self, client_with_mock_storage):
        """A storage read fault answers 404 without echoing the underlying error.

        This endpoint is public (image tags cannot send auth headers). The test builds a
        storage exception whose message names the bucket host and object key on purpose,
        and checks that the answer stays the fixed one whatever the message holds.
        """
        # GIVEN: a user with a photo, and storage that fails on read
        client, mock_storage = client_with_mock_storage
        user_id = self._user_with_photo(client, "fault@example.com")
        mock_storage.open.side_effect = StorageError(
            "Failed to read file: Could not connect to the endpoint URL: "
            f"https://private-bucket.example/{UPLOADED_KEY}"
        )

        # WHEN
        response = client.get(f"/api/v1/users/{user_id}/photo")

        # THEN
        assert response.status_code == 404
        assert response.json() == {"detail": "Photo not found"}
        assert "private-bucket" not in response.text

    @pytest.mark.parametrize("slow_step", ["open", "read"])
    def test_holds_no_database_connection_while_the_bucket_is_slow(self, tmp_path, slow_step):
        """A slow photo leaves the pool's only connection to the other requests.

        ``open`` is the wait for the bucket's first answer, ``read`` the body on its way to
        the client. Each stops until a second request that needs the database is answered.
        """
        # GIVEN a pool of one connection, and storage that stops at the slow step
        reached, released = threading.Event(), threading.Event()

        def stop() -> None:
            reached.set()
            assert released.wait(timeout=20), "the test never let the storage go on"

        body = BytesIO(VALID_JPEG_BYTES)

        def slow_read(size: int) -> bytes:
            stop()
            return body.read(size)

        def slow_open(_key: str) -> StoredObject:
            stream = _photo_stream()
            if slow_step == "open":
                stop()
            else:
                stream.read.side_effect = slow_read
            return _stored_photo(stream)

        storage = MagicMock(spec=StorageService)
        storage.upload.return_value = UPLOADED_KEY
        storage.open.side_effect = slow_open

        with sqlite_engine(
            f"sqlite:///{tmp_path / 'pool.db'}",
            poolclass=QueuePool,
            pool_size=1,
            max_overflow=0,
            pool_timeout=1,
        ) as engine:
            app = build_test_app(engine)
            app.dependency_overrides[get_storage_service] = lambda: storage
            with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
                user_id = self._user_with_photo(client, "slow@example.com")

                # WHEN one request is in the slow step and another one comes
                try:
                    photo = pool.submit(client.get, f"/api/v1/users/{user_id}/photo")
                    assert reached.wait(timeout=20), "the photo request never got to storage"
                    held = engine.pool.checkedout()
                    other = client.get(f"/api/v1/users/{uuid.uuid4()}/photo")
                finally:
                    released.set()
                response = photo.result(timeout=20)

        # THEN
        assert held == 0
        assert other.status_code == 404
        assert response.content == VALID_JPEG_BYTES


class TestAccountDeletionRemovesPhoto:
    """Deleting an account must also remove its photo blob (GDPR Art. 17)."""

    def test_delete_account_removes_photo_from_storage(self, client_with_mock_storage):
        """Deleting the account asks storage to delete what the account holds."""
        # GIVEN a user with an uploaded photo
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "erase@example.com")
        client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("photo.jpg", VALID_JPEG_BYTES, "image/jpeg")},
        )

        user_id = client.get("/api/v1/users/me", headers=auth_header(token)).json()["id"]

        # WHEN the account is deleted
        response = delete_account(client, token)

        # THEN
        assert response.status_code == 204
        mock_storage.delete_account.assert_called_once_with(UUID(user_id))

    @pytest.mark.parametrize("had_photo", [False, True])
    def test_an_upload_that_commits_during_the_deletion_leaves_no_object(
        self, client_on_file_database, had_photo
    ):
        """A photo that reaches the row while the account is being erased is erased too."""
        # GIVEN a deletion that waits between clearing the bucket and its database work
        client, mock_storage = client_on_file_database
        objects = _keep_in_memory(mock_storage)
        token = register_and_login(client, "upload-during-erasure@example.com")
        if had_photo:
            _upload(client, auth_header(token))
        paused, reached, released = _paused_once(AccountDeletionService.delete)

        # WHEN an upload commits meanwhile
        with patch.object(AccountDeletionService, "delete", paused):
            deletion, upload = _while_held(
                lambda: delete_account(client, token),
                reached,
                released,
                lambda: _upload(client, auth_header(token), NEW_JPEG_BYTES),
            )

        # THEN
        assert upload.status_code == 200
        assert deletion.status_code == 204
        assert objects == {}

    def test_a_refused_deletion_leaves_the_photo_in_the_bucket(self, client_with_bucket):
        """A request the check before the bucket refuses removes nothing from storage."""
        # GIVEN an account with a photo and a project that needs a disposition
        client, bucket = client_with_bucket
        token = register_and_login(client, "refused-erasure@example.com")
        url = _upload(client, auth_header(token)).json()["photo_url"]
        create_project(client, token, "Owned")
        objects = dict(bucket.objects)

        # WHEN
        response = delete_account(client, token)

        # THEN
        assert response.status_code == 409
        assert bucket.objects == objects
        assert client.get(urlsplit(url).path).status_code == 200

    @pytest.mark.parametrize("uploads_meanwhile", [False, True])
    def test_a_late_refusal_leaves_the_profile_without_the_removed_photo(
        self, client_on_file_database, uploads_meanwhile
    ):
        """Only the removed photo leaves the account: one uploaded after the clean-up stays."""
        # GIVEN an account whose profile, with a photo, is cached
        client, mock_storage = client_on_file_database
        objects = _keep_in_memory(mock_storage)
        token = register_and_login(client, "late-refusal@example.com")
        _upload(client, auth_header(token))
        assert client.get("/api/v1/users/me", headers=auth_header(token)).json()["photo_url"]
        paused, reached, released = _paused_once(AccountDeletionService.delete)

        def meanwhile():
            # A project the dispositions do not name: the transaction refuses.
            create_project(client, token, "Late")
            if uploads_meanwhile:
                return _upload(client, auth_header(token), NEW_JPEG_BYTES)
            return None

        # WHEN the refusal comes after the bucket was cleared
        with patch.object(AccountDeletionService, "delete", paused):
            deletion, upload = _while_held(
                lambda: delete_account(client, token), reached, released, meanwhile
            )

        # THEN
        assert deletion.status_code == 409
        profile = client.get("/api/v1/users/me", headers=auth_header(token)).json()
        if upload is None:
            assert (profile["photo_url"], objects) == (None, {})
        else:
            assert profile["photo_url"] == upload.json()["photo_url"]
            assert list(objects.values()) != []
            assert client.get(urlsplit(profile["photo_url"]).path).status_code == 200

    @pytest.mark.parametrize("had_photo", [False, True])
    def test_a_photo_uploaded_before_the_clean_up_leaves_a_refused_account_too(
        self, client_on_file_database, had_photo
    ):
        """The bucket gives up a photo the request did not know of, and so does the account."""
        # GIVEN a deletion that waits before its first check, and is refused in the end
        client, mock_storage = client_on_file_database
        objects = _keep_in_memory(mock_storage)
        token = register_and_login(client, "early-upload@example.com")
        if had_photo:
            _upload(client, auth_header(token))
        paused, reached, released = _paused_once(AccountDeletionService.check_dispositions)
        refusal = AccountHasOwnedProjectsError("late")

        # WHEN an upload commits while it waits
        with (
            patch.object(AccountDeletionService, "check_dispositions", paused),
            patch.object(AccountDeletionService, "delete", side_effect=refusal),
        ):
            deletion, upload = _while_held(
                lambda: delete_account(client, token),
                reached,
                released,
                lambda: _upload(client, auth_header(token), NEW_JPEG_BYTES),
            )

        # THEN
        assert (deletion.status_code, upload.status_code) == (409, 200)
        profile = client.get("/api/v1/users/me", headers=auth_header(token)).json()
        assert (profile["photo_url"], objects) == (None, {})

    @pytest.mark.parametrize(("written", "status_code"), [(True, 204), (False, 500)])
    def test_a_deletion_whose_commit_raises_is_settled_by_the_row(
        self, client_with_mock_storage, written, status_code
    ):
        """An account that is gone has its tokens revoked, one that is there keeps them."""
        # GIVEN an account, and a commit that loses the connection
        client, mock_storage = client_with_mock_storage
        _keep_in_memory(mock_storage)
        email = "deletion-commit-raises@example.com"
        token = register_and_login(client, email)

        # WHEN
        with (
            patch.object(Session, "commit", _lost_commit(written)),
            patch.object(InMemoryRevocationStore, "set_user_valid_after") as revoke,
        ):
            quiet = TestClient(client.app, raise_server_exceptions=False)
            response = delete_account(quiet, token)

        # THEN
        assert response.status_code == status_code
        assert revoke.called == written
        profile = client.get("/api/v1/users/me", headers=auth_header(token))
        assert profile.status_code == (401 if written else 200)

    def test_delete_account_without_photo_still_asks_storage(self, client_with_mock_storage):
        """A row without a photo does not say that storage holds nothing for the account."""
        # GIVEN a user with no uploaded photo
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "nophoto-erase@example.com")

        # WHEN the account is deleted
        response = delete_account(client, token)

        # THEN
        assert response.status_code == 204
        mock_storage.delete_account.assert_called_once()
        mock_storage.delete.assert_not_called()

    def test_delete_account_succeeds_when_storage_delete_fails(self, client_with_mock_storage):
        """Account deletion completes even when the photo blob removal fails."""
        # GIVEN a user with a photo whose storage removal will error
        client, mock_storage = client_with_mock_storage
        token = register_and_login(client, "brokenstorage@example.com")
        client.post(
            "/api/v1/users/me/photo",
            headers=auth_header(token),
            files={"file": ("photo.jpg", VALID_JPEG_BYTES, "image/jpeg")},
        )
        mock_storage.delete_account.side_effect = StorageDeleteError("bucket error")

        # WHEN the account is deleted
        response = delete_account(client, token)

        # THEN the account is still removed (the storage failure is suppressed)
        assert response.status_code == 204
        mock_storage.delete_account.assert_called_once()
        profile = client.get("/api/v1/users/me", headers=auth_header(token))
        assert profile.status_code == 401

    @pytest.mark.parametrize("had_photo", [False, True])
    def test_delete_account_leaves_nothing_under_its_prefix(self, client_with_bucket, had_photo):
        """Objects that the row does not name go with the account; another account's stay."""
        # GIVEN two accounts with a photo or not, and two more objects of the one to delete
        client, bucket = client_with_bucket
        other = register_and_login(client, "keeps-photo@example.com")
        other_url = _upload(client, auth_header(other)).json()["photo_url"]
        other_objects = dict(bucket.objects)
        token = register_and_login(client, "erase-all@example.com")
        if had_photo:
            _upload(client, auth_header(token))
        user_id = client.get("/api/v1/users/me", headers=auth_header(token)).json()["id"]
        bucket.store(f"profiles/{user_id}/first.jpg")
        bucket.store(f"profiles/{user_id}/second.png")

        # WHEN
        response = delete_account(client, token)

        # THEN
        assert response.status_code == 204
        assert bucket.objects == other_objects
        photo = client.get(urlsplit(other_url).path)
        assert photo.status_code == 200
        assert photo.content == next(iter(other_objects.values()))[0]

    @pytest.mark.parametrize("broken", ["list_objects_v2", "delete_objects"])
    def test_a_storage_failure_does_not_stop_the_deletion(self, client_with_bucket, broken):
        """The account and its photo go even when the bucket cannot be listed or emptied."""
        # GIVEN
        client, bucket = client_with_bucket
        token = register_and_login(client, "bucket-down@example.com")
        _upload(client, auth_header(token))
        bucket.broken.add(broken)

        # WHEN
        response = delete_account(client, token)

        # THEN
        assert response.status_code == 204
        assert bucket.objects == {}
        profile = client.get("/api/v1/users/me", headers=auth_header(token))
        assert profile.status_code == 401

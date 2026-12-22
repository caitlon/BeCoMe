"""Tests that refusals, external calls, and reads emit the log records they promise.

Grouped by the layer that emits them rather than by module, because the point of each
record is the question it answers for whoever reads the drain, "was the request
refused, and why", not which file happens to raise it.

Several of these assert on what is *absent*: a CSRF record must not carry the token it
just compared, a throttle record must not carry the account it throttled. Those are the
assertions worth keeping when the code around them changes.
"""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta
from time import perf_counter
from unittest.mock import MagicMock, call, patch
from uuid import uuid4

import httpx
import jwt
import pytest
import redis
from fastapi import FastAPI, HTTPException, Response
from fastapi import Request as FastAPIRequest
from fastapi.testclient import TestClient
from starlette.requests import Request

from api import dependencies as api_dependencies
from api.auth import cookies, email_throttle, login_throttle, revocation_store
from api.auth import dependencies as auth_dependencies
from api.auth import jwt as jwt_module
from api.config import get_settings
from api.middleware.body_size import BodySizeLimitMiddleware
from api.middleware.csrf import CSRFMiddleware
from api.routes import auth as auth_route
from api.routes import invitations as invitations_route
from api.routes import users as users_route
from api.services import project_query_service, registration_service
from api.services.email import resend_email_sender
from api.services.user_cache import InMemoryUserCache
from tests.shared.helpers import captured_log_records


def _token(*, key: str | None = None, algorithm: str = "HS256", **changes: object) -> str:
    """Sign an access token with the application's key, or with another key or algorithm.

    :param key: Key to sign with, the application's own when None.
    :param algorithm: Signing algorithm.
    :param changes: Claims to set over the valid ones; None leaves the claim out.
    :return: The encoded token.
    """
    now = datetime.now(UTC)
    claims = {
        "sub": str(uuid4()),
        "jti": "jti-1",
        "type": "access",
        "iat": now - timedelta(minutes=30),
        "exp": now + timedelta(minutes=15),
        **changes,
    }
    kept = {name: value for name, value in claims.items() if value is not None}
    return jwt.encode(kept, get_settings().secret_key if key is None else key, algorithm)


def _past() -> datetime:
    """Return a moment before now."""
    return datetime.now(UTC) - timedelta(minutes=1)


# Tokens that do not decode, each with the reason and the level of its record. Built when the
# test runs: an expiry computed at import could be stale by then.
_REFUSED_TOKENS = {
    "expired": (lambda: _token(exp=_past()), "expired", logging.DEBUG),
    "another-key": (lambda: _token(key="k" * 32), "bad_signature", logging.WARNING),
    "another-key-and-expired": (
        lambda: _token(key="k" * 32, exp=_past()),
        "bad_signature",
        logging.WARNING,
    ),
    "unsigned": (lambda: _token(key="", algorithm="none"), "bad_signature", logging.WARNING),
    "another-algorithm": (lambda: _token(algorithm="HS512"), "bad_signature", logging.WARNING),
    "no-token": (lambda: "not-a-jwt", "malformed", logging.DEBUG),
    "three-parts-of-junk": (lambda: "junk1.junk2.junk3", "malformed", logging.DEBUG),
    "no-expiry": (lambda: _token(exp=None), "malformed", logging.DEBUG),
}


def _request(method: str = "POST", path: str = "/api/v1/projects") -> Request:
    """Build a minimal request the middleware helpers can read."""
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": method,
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "root_path": "",
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("203.0.113.5", 51234),
            "headers": [],
        }
    )


def _extras(mock_call) -> dict:
    """Return the ``extra`` dict of a mocked logger call."""
    return mock_call[1]["extra"]


class TestCsrfRejectionLogging:
    """A refused CSRF check is logged, without the token it compared."""

    @pytest.mark.parametrize("reason", ["missing_header", "token_mismatch"])
    def test_rejection_logs_event_and_reason(self, reason):
        """
        GIVEN a request the CSRF check refuses
        WHEN the refusal is built
        THEN a csrf_rejected warning names the reason, method, and path
        """
        # GIVEN
        request = _request(method="DELETE", path="/api/v1/projects/abc")

        # WHEN
        with patch("api.middleware.csrf.logger") as mock_logger:
            response = CSRFMiddleware._reject(reason, request)

        # THEN
        extra = _extras(mock_logger.warning.call_args)
        assert extra["event"] == "csrf_rejected"
        assert extra["reason"] == reason
        assert extra["method"] == "DELETE"
        assert extra["path"] == "/api/v1/projects/abc"
        assert response.status_code == 403
        assert json.loads(response.body) == {
            "detail": "CSRF token missing or invalid",
            "code": "csrf_invalid",
        }

    def test_rejection_does_not_log_the_token(self):
        """
        GIVEN a CSRF refusal
        WHEN the record is built
        THEN no field carries a token value

        The cookie and header are the secret being compared: a record carrying either
        hands a log reader what they need to forge the request that was just blocked.
        """
        # GIVEN/WHEN
        with patch("api.middleware.csrf.logger") as mock_logger:
            CSRFMiddleware._reject("token_mismatch", _request())

        # THEN
        assert set(_extras(mock_logger.warning.call_args)) == {
            "event",
            "reason",
            "method",
            "path",
            "ip",
        }


class TestBodySizeRejectionLogging:
    """An over-large body is logged whichever way it was caught."""

    def test_streamed_overflow_logs_event(self):
        """
        GIVEN a chunked body that streams past the cap
        WHEN the middleware answers 413
        THEN a request_body_rejected warning names the streamed_overflow reason
        """
        # GIVEN
        app = FastAPI()
        app.add_middleware(BodySizeLimitMiddleware, max_body_bytes=100)

        @app.post("/api/v1/calculate")
        async def calculate(request: FastAPIRequest) -> dict[str, int]:
            return {"length": len(await request.body())}

        def chunks():
            yield b"x" * 80
            yield b"x" * 80

        # WHEN
        with patch("api.middleware.body_size.logger") as mock_logger:
            response = TestClient(app).post("/api/v1/calculate", content=chunks())

        # THEN
        mock_logger.warning.assert_called_once()
        extra = _extras(mock_logger.warning.call_args)
        assert extra["event"] == "request_body_rejected"
        assert extra["reason"] == "streamed_overflow"
        assert extra["path"] == "/api/v1/calculate"
        assert extra["limit_bytes"] == 100
        assert response.status_code == 413


class TestTokenRejectionLogging:
    """Token refusals split by level: routine traffic at DEBUG, signal at WARNING."""

    @pytest.mark.parametrize("reason", ["expired", "malformed", "invalid_user_id"])
    def test_routine_refusals_are_debug(self, reason):
        """
        GIVEN an expired or malformed token
        WHEN it is refused
        THEN the record is DEBUG

        Every active session hits this every 15 minutes and every stale browser tab
        hits it too; at WARNING it would bury the refusals that mean something.
        """
        # GIVEN/WHEN
        with patch("api.auth.jwt.logger") as mock_logger:
            error = jwt_module._reject(reason, "nope", expected_type="access")

        # THEN
        assert mock_logger.log.call_args[0][0] == logging.DEBUG
        assert isinstance(error, jwt_module.TokenError)

    @pytest.mark.parametrize(
        "reason",
        [
            "bad_signature",
            "jti_revoked",
            "session_revoked",
            "store_unavailable",
            "issued_before_valid_after",
        ],
    )
    def test_meaningful_refusals_are_warning(self, reason):
        """
        GIVEN a wrongly signed or revoked token, or an unreachable store
        WHEN it is refused
        THEN the record is WARNING
        """
        # GIVEN/WHEN
        with patch("api.auth.jwt.logger") as mock_logger:
            jwt_module._reject(reason, "nope", jti="abc123")

        # THEN
        assert mock_logger.log.call_args[0][0] == logging.WARNING
        assert _extras(mock_logger.log.call_args)["event"] == "token_rejected"

    @pytest.mark.parametrize(
        ("token", "reason", "level"), _REFUSED_TOKENS.values(), ids=_REFUSED_TOKENS
    )
    def test_each_undecodable_token_has_its_reason_and_one_answer(self, token, reason, level):
        """
        GIVEN a token that is expired, signed with another key or algorithm, or no valid token
        WHEN the current user is resolved from it
        THEN one record names the reason at its level and carries no part of the token, and the
            caller gets the same 401 whatever the reason
        """
        # GIVEN
        value = token()

        # WHEN
        with (
            captured_log_records("api.security") as records,
            pytest.raises(HTTPException) as refused,
        ):
            asyncio.run(
                auth_dependencies.get_current_user(
                    value,
                    MagicMock(),
                    revocation_store.InMemoryRevocationStore(),
                    InMemoryUserCache(),
                )
            )

        # THEN
        assert [(r.levelno, r.event, r.reason) for r in records] == [
            (level, "token_rejected", reason)
        ]
        assert not any(part and part in repr(vars(records[0])) for part in value.split("."))
        assert refused.value.status_code == 401
        assert refused.value.detail == "Could not validate credentials"
        assert refused.value.headers == {"WWW-Authenticate": "Bearer"}

    def test_an_undecodable_refresh_token_gets_the_same_reasons(self):
        """
        GIVEN a refresh token signed with another key
        WHEN it is decoded
        THEN the record names bad_signature at WARNING, as for an access token
        """
        # GIVEN
        token = _token(key="k" * 32, type="refresh")

        # WHEN
        with (
            captured_log_records("api.security") as records,
            pytest.raises(jwt_module.TokenError, match="Invalid or expired token"),
        ):
            jwt_module.decode_refresh_token(token, revocation_store.InMemoryRevocationStore())

        # THEN
        assert [(r.levelno, r.reason, r.expected_type) for r in records] == [
            (logging.WARNING, "bad_signature", "refresh")
        ]

    def test_refusal_carries_no_token_string(self):
        """
        GIVEN a refused token
        WHEN the record is built
        THEN only the reason and opaque identifiers are logged
        """
        # GIVEN/WHEN
        with patch("api.auth.jwt.logger") as mock_logger:
            jwt_module._reject("jti_revoked", "nope", jti="abc123")

        # THEN
        assert set(_extras(mock_logger.log.call_args)) == {"event", "reason", "jti"}


class TestCsrfHeaderLogging:
    """Sending the CSRF header is unremarkable and says nothing."""

    def test_sending_the_token_logs_nothing(self):
        """
        GIVEN a session-derived CSRF token
        WHEN set_csrf_header runs
        THEN the header is set and nothing is logged

        There used to be a warning here, for the case where the helper refused to echo a
        client-chosen value that would have split the response. The token is now derived
        server-side, so no client value reaches this function and there is no refusal
        left to record. Logging the token itself is not an option either: it would hand
        a log reader the value needed to forge that session's mutations.
        """
        # GIVEN
        response = MagicMock()
        response.headers = {}

        # WHEN
        with patch("api.auth.cookies.logger") as mock_logger:
            cookies.set_csrf_header(response, "a" * 64)

        # THEN
        assert response.headers[cookies.CSRF_HEADER] == "a" * 64
        mock_logger.warning.assert_not_called()
        mock_logger.info.assert_not_called()


class TestRevocationStoreLogging:
    """A fail-closed store that cannot be reached says so."""

    def test_store_error_logs_the_operation(self):
        """
        GIVEN Redis raising on a revocation lookup
        WHEN the error is built
        THEN a revocation_store_unavailable warning names the operation

        Callers turn this into a plain 401, so without the record a Redis outage is
        indistinguishable from a wave of bad tokens.
        """
        # GIVEN
        exc = redis.RedisError("connection refused")

        # WHEN
        with patch("api.auth.revocation_store.logger") as mock_logger:
            error = revocation_store._store_error("is_jti_revoked", exc)

        # THEN
        extra = _extras(mock_logger.warning.call_args)
        assert extra == {"event": "revocation_store_unavailable", "op": "is_jti_revoked"}
        assert mock_logger.warning.call_args[1]["exc_info"] is exc
        assert isinstance(error, revocation_store.RevocationStoreError)

    def test_backend_selection_is_logged_once(self):
        """
        GIVEN no Redis configured
        WHEN the store is selected
        THEN a revocation_store_selected record names the memory backend
        """
        # GIVEN
        revocation_store.get_revocation_store.cache_clear()

        # WHEN
        with patch("api.auth.revocation_store.logger") as mock_logger:
            store = revocation_store.get_revocation_store()

        # THEN
        extra = _extras(mock_logger.info.call_args)
        assert extra == {"event": "revocation_store_selected", "backend": "memory"}
        assert isinstance(store, revocation_store.InMemoryRevocationStore)
        revocation_store.get_revocation_store.cache_clear()

    def test_call_trace_carries_timing(self):
        """
        GIVEN a completed store round trip
        WHEN it is traced
        THEN the DEBUG record carries the operation and its duration
        """
        # GIVEN/WHEN
        with patch("api.auth.revocation_store.logger") as mock_logger:
            revocation_store._log_call("revoke_session", perf_counter(), sid="s1")

        # THEN
        extra = _extras(mock_logger.debug.call_args)
        assert extra["event"] == "revocation_store_call"
        assert extra["op"] == "revoke_session"
        assert extra["duration_ms"] >= 0


class TestThrottleLogging:
    """Both throttles fail open, so an outage has to be visible."""

    def test_login_throttle_outage_is_logged_without_the_account(self):
        """
        GIVEN Redis raising while the lockout counter is read
        WHEN the failure is recorded
        THEN a throttle_store_unavailable error names the flow, not the account

        _digest() is an unkeyed SHA-256: logging it would let anyone holding the logs
        confirm an address by hashing a guess.
        """
        # GIVEN
        exc = redis.RedisError("down")

        # WHEN
        with patch("api.auth.login_throttle.logger") as mock_logger:
            login_throttle._log_store_unavailable("is_locked", exc, "login")

        # THEN
        extra = _extras(mock_logger.error.call_args)
        assert extra == {
            "event": "throttle_store_unavailable",
            "op": "is_locked",
            "key_prefix": "login",
        }

    def test_login_throttle_outage_is_logged_at_error_level(self):
        """
        GIVEN Redis raising while the lockout counter is read
        WHEN the failure is recorded
        THEN it is logged at ERROR, not WARNING

        ERROR is what Sentry turns into an issue, and an issue is the only alert this
        outage produces: the request it happened during succeeds, so at WARNING the
        brute-force lockout could stay off for the whole outage with nothing raised.
        """
        # GIVEN
        exc = redis.RedisError("down")

        # WHEN
        with patch("api.auth.login_throttle.logger") as mock_logger:
            login_throttle._log_store_unavailable("is_locked", exc, "login")

        # THEN
        mock_logger.error.assert_called_once()
        mock_logger.warning.assert_not_called()

    def test_email_throttle_outage_is_logged_without_the_address(self):
        """
        GIVEN Redis raising while the per-address cap is checked
        WHEN the failure is recorded
        THEN the record names the flow only
        """
        # GIVEN
        exc = redis.RedisError("down")

        # WHEN
        with patch("api.auth.email_throttle.logger") as mock_logger:
            email_throttle._log_store_unavailable("allow", exc, "reset")

        # THEN
        extra = _extras(mock_logger.error.call_args)
        assert extra == {
            "event": "throttle_store_unavailable",
            "op": "allow",
            "key_prefix": "reset",
        }

    def test_email_throttle_outage_is_logged_at_error_level(self):
        """
        GIVEN Redis raising while the per-address cap is checked
        WHEN the failure is recorded
        THEN it is logged at ERROR, so the lifted cap raises a Sentry issue
        """
        # GIVEN
        exc = redis.RedisError("down")

        # WHEN
        with patch("api.auth.email_throttle.logger") as mock_logger:
            email_throttle._log_store_unavailable("allow", exc, "reset")

        # THEN
        mock_logger.error.assert_called_once()
        mock_logger.warning.assert_not_called()

    def test_in_memory_denial_logs_without_an_identifier(self):
        """
        GIVEN an address inside its cooldown
        WHEN the in-memory throttle refuses a second send
        THEN an email_throttle_denied record names the reason, not the address
        """
        # GIVEN
        throttle = email_throttle.InMemoryEmailSendThrottle()
        address = "victim@example.com"
        assert throttle.allow(address) is True

        # WHEN
        with patch("api.auth.email_throttle.logger") as mock_logger:
            allowed = throttle.allow(address)

        # THEN
        assert allowed is False
        extra = _extras(mock_logger.debug.call_args)
        assert extra["event"] == "email_throttle_denied"
        assert extra["reason"] == "cooldown"
        assert address not in str(mock_logger.debug.call_args)
        assert email_throttle._digest(address) not in str(mock_logger.debug.call_args)


class TestEmailSenderLogging:
    """The provider call is traced, and its failure stays below ERROR."""

    def test_success_logs_status_and_timing(self):
        """
        GIVEN a provider call that returned 200
        WHEN the outcome is recorded
        THEN an email_sent record carries the status, timing, and keyed address tag
        """
        # GIVEN/WHEN
        with patch("api.services.email.resend_email_sender.logger") as mock_logger:
            resend_email_sender._log_send_result(
                "password_reset", "abcdef0123456789", start=perf_counter(), status_code=200
            )

        # THEN
        extra = _extras(mock_logger.info.call_args)
        assert extra["event"] == "email_sent"
        assert extra["kind"] == "password_reset"
        assert extra["status_code"] == 200
        assert extra["email_hash"] == "abcdef0123456789"

    def test_failure_is_warning_not_error(self):
        """
        GIVEN a provider call that failed
        WHEN the outcome is recorded
        THEN it is a WARNING and never an ERROR

        api/routes/auth.py already logs the swallowed EmailSendError at ERROR so Sentry
        raises exactly one issue per outage; a second ERROR here would double them.
        """
        # GIVEN
        exc = httpx.ConnectError("no route to host")

        # WHEN
        with patch("api.services.email.resend_email_sender.logger") as mock_logger:
            resend_email_sender._log_send_result(
                "verification", "abcdef0123456789", start=perf_counter(), exc=exc
            )

        # THEN
        assert _extras(mock_logger.warning.call_args)["event"] == "email_send_failed"
        mock_logger.error.assert_not_called()

    def test_failure_records_the_provider_status_when_there_is_one(self):
        """
        GIVEN a provider that answered 422
        WHEN the failure is recorded
        THEN the status reaches the record
        """
        # GIVEN
        response = httpx.Response(422, request=httpx.Request("POST", "https://api.resend.com"))
        exc = httpx.HTTPStatusError("rejected", request=response.request, response=response)

        # WHEN
        with patch("api.services.email.resend_email_sender.logger") as mock_logger:
            resend_email_sender._log_send_result(
                "registration_notice", "abcdef0123456789", start=perf_counter(), exc=exc
            )

        # THEN
        assert _extras(mock_logger.warning.call_args)["status_code"] == 422


class TestRegistrationLogging:
    """The registration branch is traced without making it joinable to an address."""

    @pytest.mark.parametrize("branch", ["created", "pending_unverified", "already_verified"])
    def test_branch_is_debug_and_anonymous(self, branch):
        """
        GIVEN a registration submission
        WHEN its branch is traced
        THEN the DEBUG record names the branch and nothing about the address
        """
        # GIVEN/WHEN
        with patch("api.services.registration_service.logger") as mock_logger:
            registration_service._log_branch(branch)

        # THEN
        assert _extras(mock_logger.debug.call_args) == {
            "event": "registration_branch",
            "branch": branch,
        }


class TestProjectQueryLogging:
    """Reads are traced by shape and timing, never by statement."""

    def test_query_trace_carries_shape_and_timing(self):
        """
        GIVEN a completed project query
        WHEN it is traced
        THEN the DEBUG record carries the variant, row count, and duration
        """
        # GIVEN
        user_id = uuid4()

        # WHEN
        with patch("api.services.project_query_service.logger") as mock_logger:
            project_query_service._log_query(
                "with_roles", user_id, 7, perf_counter(), limit=20, offset=0
            )

        # THEN
        extra = _extras(mock_logger.debug.call_args)
        assert extra["event"] == "user_projects_queried"
        assert extra["variant"] == "with_roles"
        assert extra["row_count"] == 7
        assert extra["user_id"] == str(user_id)
        assert extra["duration_ms"] >= 0


class TestRouteRefusalLogging:
    """Route-level refusals are logged by the route, since the handler records only the type."""

    def test_invitation_rejection_tags_the_address(self):
        """
        GIVEN an invitation for an address with no account
        WHEN the refusal is logged
        THEN the address is a keyed tag, never the address itself

        This endpoint is the application's email-enumeration surface, so a log of the
        addresses people probed for would be the registry the rate limit denies them.
        """
        # GIVEN
        project_id, inviter_id = uuid4(), uuid4()
        address = "stranger@example.com"

        # WHEN
        with patch("api.routes.invitations.logger") as mock_logger:
            invitations_route._log_invitation_rejected(
                "invitee_not_found", project_id, inviter_id, address
            )

        # THEN
        extra = _extras(mock_logger.warning.call_args)
        assert extra["event"] == "invitation_rejected"
        assert extra["reason"] == "invitee_not_found"
        assert extra["project_id"] == str(project_id)
        assert address not in str(mock_logger.warning.call_args)
        assert len(extra["email_hash"]) == 16

    @pytest.mark.parametrize(
        "reason", ["storage_unavailable", "content_type", "too_large", "content_mismatch"]
    )
    def test_photo_upload_rejections_are_logged(self, reason):
        """
        GIVEN a photo upload refused by one of the validation gates
        WHEN the refusal is logged
        THEN a photo_upload_rejected warning names which gate refused it
        """
        # GIVEN
        user_id = uuid4()

        # WHEN
        with patch("api.routes.users.logger") as mock_logger:
            users_route._photo_upload_rejected(reason, user_id)

        # THEN
        extra = _extras(mock_logger.warning.call_args)
        assert extra["event"] == "photo_upload_rejected"
        assert extra["reason"] == reason
        assert extra["user_id"] == str(user_id)

    def test_photo_not_found_is_debug(self):
        """
        GIVEN the public photo proxy answering 404
        WHEN the miss is logged
        THEN it is DEBUG

        The endpoint is public and fires on every avatar render, so a missing photo is
        ordinary traffic rather than a signal.
        """
        # GIVEN
        user_id = uuid4()

        # WHEN
        with patch("api.routes.users.logger") as mock_logger:
            users_route._photo_not_found("object_missing", user_id)

        # THEN
        extra = _extras(mock_logger.debug.call_args)
        assert extra["event"] == "photo_not_found"
        assert extra["reason"] == "object_missing"

    @pytest.mark.parametrize(
        ("token", "reason"), [(None, "missing_token"), ("stale", "invalid_token")]
    )
    def test_refresh_refusal_is_debug(self, token, reason):
        """
        GIVEN a refresh request with no token, or with one that fails to decode
        WHEN the route refuses it
        THEN a refresh_rejected record at DEBUG names which of the two it was

        A signed-out SPA asks before it knows it has no session, so this is routine traffic.
        """
        # GIVEN
        data = MagicMock(refresh_token=token) if token else None

        # WHEN
        with (
            patch("api.routes.auth.logger") as mock_logger,
            patch("api.routes.auth.decode_refresh_token", side_effect=auth_route.TokenError),
            pytest.raises(HTTPException) as refused,
        ):
            auth_route.refresh_token(_request(), Response(), MagicMock(), data, None)

        # THEN
        assert refused.value.status_code == 401
        mock_logger.debug.assert_called_once()
        extra = _extras(mock_logger.debug.call_args)
        assert extra == {"event": "refresh_rejected", "reason": reason}
        mock_logger.warning.assert_not_called()


class TestProjectAccessRefusalLogging:
    """A missing project leaves its own record, and answers like a refused membership."""

    def test_missing_project_is_one_info_record(self):
        """
        GIVEN a project id that matches no project
        WHEN access to it is checked
        THEN the only record is project_not_found at INFO, so access_denied is not counted
        """
        # GIVEN
        project_id, user_id = uuid4(), uuid4()
        project_service = MagicMock()
        project_service.get_project.return_value = None

        # WHEN
        with (
            patch("api.dependencies.logger") as mock_logger,
            pytest.raises(HTTPException) as refused,
        ):
            api_dependencies.require_project_member(
                project_id, MagicMock(id=user_id), project_service, MagicMock()
            )

        # THEN
        assert refused.value.status_code == 404
        assert mock_logger.method_calls == [
            call.info(
                "Project not found",
                extra={
                    "event": "project_not_found",
                    "project_id": str(project_id),
                    "user_id": str(user_id),
                    "required_level": "member",
                },
            )
        ]

    def test_the_two_responses_are_the_same(self):
        """
        GIVEN a route guarded by project membership
        WHEN a non-member asks for a missing project and for an existing one
        THEN both answers are a 404 with the same body
        """
        # GIVEN
        project_service = MagicMock()
        project_service.get_project.side_effect = [None, MagicMock()]
        membership_service = MagicMock()
        membership_service.is_member.return_value = False
        app = FastAPI()
        app.dependency_overrides = {
            auth_dependencies.get_current_user: lambda: MagicMock(id=uuid4()),
            api_dependencies.get_project_service: lambda: project_service,
            api_dependencies.get_project_membership_service: lambda: membership_service,
        }

        @app.get("/projects/{project_id}")
        def read_project(project: api_dependencies.ProjectMember) -> None:
            return None

        client = TestClient(app)
        url = f"/projects/{uuid4()}"

        # WHEN
        missing, foreign = client.get(url), client.get(url)

        # THEN
        assert missing.status_code == foreign.status_code == 404
        assert missing.content == foreign.content
        assert missing.headers == foreign.headers


class TestAuthenticationRefusalLogging:
    """A refused sign-in that no token check recorded is recorded by the dependency."""

    def test_missing_token_is_debug(self):
        """
        GIVEN a request with no session cookie and no Bearer header
        WHEN the access token is read
        THEN a token_rejected record at DEBUG names missing_token

        Every signed-out visitor causes it, so it is routine traffic.
        """
        # GIVEN/WHEN
        with (
            patch("api.auth.dependencies.logger") as mock_logger,
            pytest.raises(HTTPException) as refused,
        ):
            auth_dependencies._get_access_token(None, None)

        # THEN
        assert refused.value.status_code == 401
        assert mock_logger.method_calls == [
            call.debug(
                "Token rejected", extra={"event": "token_rejected", "reason": "missing_token"}
            )
        ]

    @pytest.mark.parametrize("fresh", [False, True], ids=["cached", "fresh"])
    def test_valid_token_of_a_missing_user_is_a_warning(self, fresh):
        """
        GIVEN a token that validates for a user who is not in the database
        WHEN the current user is resolved, through the cache or fresh
        THEN a token_rejected warning names user_not_found and carries no token
        """
        # GIVEN
        user_id = uuid4()
        token = jwt_module.create_access_token(user_id)
        store = revocation_store.InMemoryRevocationStore()
        if fresh:
            resolve = auth_dependencies.get_current_user_fresh(token, MagicMock(), store)
        else:
            resolve = auth_dependencies.get_current_user(
                token, MagicMock(), store, InMemoryUserCache()
            )

        # WHEN
        with (
            patch("api.auth.dependencies.UserService") as mock_service_class,
            patch("api.auth.dependencies.logger") as mock_logger,
            pytest.raises(HTTPException) as refused,
        ):
            mock_service_class.return_value.get_by_id.return_value = None
            asyncio.run(resolve)

        # THEN
        assert refused.value.status_code == 401
        assert mock_logger.method_calls == [
            call.warning(
                "Token rejected",
                extra={
                    "event": "token_rejected",
                    "reason": "user_not_found",
                    "user_id": str(user_id),
                },
            )
        ]
        assert token not in str(mock_logger.method_calls)

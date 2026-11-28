"""A store that refuses a write leaves no key in what the auth stores log or send to the tracker.

redis-py puts the text of a failed pipeline command, key included, into the message of the
error it raises. The login and email throttles log that error with its traceback, the
revocation store copies its message into the error it raises, and the error tracker turns every
ERROR record into an event. These tests run the real stores against a loopback stub that
answers like a read-only replica, so the error is the one redis-py really raises, and read
everything a record and an event say.
"""

import logging
import traceback
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
import redis
import sentry_sdk

from api.auth import login_throttle
from api.auth.email_throttle import RESET_KEY_PREFIX, RedisEmailSendThrottle
from api.auth.login_throttle import LOGIN_KEY_PREFIX, RedisLoginThrottle
from api.auth.revocation_store import RedisRevocationStore, RevocationStoreError
from api.config import get_settings
from api.main import _init_sentry
from api.middleware.exception_handlers import revocation_store_unavailable_handler
from tests.shared.emitted_records import (
    Emitted,
    assert_no_record_holds,
    emitted_records,
    the_record,
)
from tests.shared.resp_stub import RespStub, resp_stub
from tests.shared.sentry_capture import KeepEnvelopes, capturing_transport

_FAKE_DSN = "https://public@o0.ingest.sentry.io/0"
_LOGGERS = ("api.security", "api.exception")
_READ_ONLY = "read only replica"
_READONLY_REPLY = b"-READONLY You can't write against a read only replica.\r\n"
_EXECABORT_REPLY = b"-EXECABORT Transaction discarded because of previous errors.\r\n"
_OK_REPLY = b"+OK\r\n"
_QUEUED = b"+QUEUED\r\n"
# A transaction that ran: the counter reached 1 and the key has 60 seconds left.
_COUNTED = b"*2\r\n:1\r\n:60\r\n"
# A transaction of two reads: no value, no expiry set.
_TWO_READS = b"*2\r\n_\r\n:-2\r\n"
_ERR_BOOM = b"-ERR boom\r\n"
_IDENTIFIER = "sentinel.person@example.com"
_SESSION_ID = "sentinel-session-id-5c1f"
_NEW_JTI = "sentinel-new-jti-8b2e"
_OLD_JTI = "sentinel-old-jti-3d9a"
_FAKE_REQUEST = SimpleNamespace(
    state=SimpleNamespace(request_id="request-1"),
    url=SimpleNamespace(path="/api/v1/auth/logout"),
)


@pytest.fixture
def stub() -> Iterator[RespStub]:
    """A loopback server that answers like a read-only replica."""
    with resp_stub() as running:
        yield running


@pytest.fixture
def client(stub: RespStub) -> Iterator[redis.Redis]:
    """A client built the way the application builds it, pointed at the stub."""
    built = redis.from_url(stub.url, socket_connect_timeout=2, socket_timeout=2)
    try:
        yield built
    finally:
        built.close()


@pytest.fixture
def records() -> Iterator[Callable[[], list[Emitted]]]:
    """Collect, with their text at emit time, the records of the loggers the stores write to."""
    with emitted_records(_LOGGERS) as read:
        yield read


def _login_needles() -> list[str]:
    """Return what a login throttle record must not say: the digest and the key's prefix."""
    return [login_throttle._digest(_IDENTIFIER), f"{LOGIN_KEY_PREFIX}:fail:"]


def _email_needles() -> list[str]:
    """Return what an email throttle record must not say: the digest and the keys' prefixes."""
    return [
        login_throttle._digest(_IDENTIFIER),
        f"{RESET_KEY_PREFIX}:daily:",
        f"{RESET_KEY_PREFIX}:cooldown:",
    ]


class TestLoginThrottleRefusal:
    """A store that refuses the login throttle's pipelines leaves no digest in a record."""

    def test_reserve_fails_open_and_the_record_holds_no_key(self, stub, client, records):
        """
        GIVEN a store that refuses writes
        WHEN an attempt is reserved
        THEN the attempt is let through, the record names the error class and the reason, and
            no record holds the key or the digest of the identifier
        """
        # GIVEN
        throttle = RedisLoginThrottle(client, key_prefix=LOGIN_KEY_PREFIX)

        # WHEN
        allowed = throttle.reserve(_IDENTIFIER)

        # THEN
        assert allowed is True
        text = the_record(records(), "throttle_store_unavailable").text
        assert "ReadOnlyError" in text
        assert _READ_ONLY in text
        assert_no_record_holds(records(), _login_needles(), stub)

    def test_record_failure_fails_open_and_the_record_holds_no_key(self, stub, client, records):
        """
        GIVEN a store that refuses writes
        WHEN a failure is recorded
        THEN the call returns, the record names the reason, and no record holds the key or
            the digest of the identifier
        """
        # GIVEN
        throttle = RedisLoginThrottle(client, key_prefix=LOGIN_KEY_PREFIX)

        # WHEN
        throttle.record_failure(_IDENTIFIER)

        # THEN
        text = the_record(records(), "throttle_store_unavailable").text
        assert _READ_ONLY in text
        assert_no_record_holds(records(), _login_needles(), stub)

    def test_a_refused_give_back_fails_open_and_the_record_holds_no_key(
        self, stub, client, records
    ):
        """
        GIVEN a throttle with no budget, whose counting transaction runs, and a store that then
            refuses the pipeline that restores a counter gone negative
        WHEN an attempt is reserved
        THEN the attempt is let through, the pipeline that gives the attempt back was reached,
            and no record holds the key or the digest of the identifier
        """
        # GIVEN
        throttle = RedisLoginThrottle(client, key_prefix=LOGIN_KEY_PREFIX, max_failures=0)
        stub.reply_to("INCRBY", _QUEUED, _READONLY_REPLY)
        stub.reply_to("EXEC", _COUNTED, _EXECABORT_REPLY)
        stub.reply_to("DECRBY", b":-1\r\n")

        # WHEN
        allowed = throttle.reserve(_IDENTIFIER)

        # THEN
        assert allowed is True
        assert stub.received("DECRBY")
        text = the_record(records(), "throttle_store_unavailable").text
        assert _READ_ONLY in text
        assert_no_record_holds(records(), _login_needles(), stub)

    def test_a_refused_release_fails_open_and_the_record_holds_no_key(self, stub, client, records):
        """
        GIVEN a store whose counter has gone negative and that refuses the pipeline that
            restores it
        WHEN a reserved attempt is released
        THEN the call returns, the record names the error class, and no record holds the key
            or the digest of the identifier
        """
        # GIVEN
        throttle = RedisLoginThrottle(client, key_prefix=LOGIN_KEY_PREFIX)
        stub.reply_to("DECRBY", b":-1\r\n")
        stub.reply_to("INCRBY", _READONLY_REPLY)

        # WHEN
        throttle.release(_IDENTIFIER)

        # THEN
        text = the_record(records(), "throttle_store_unavailable").text
        assert "ReadOnlyError" in text
        assert_no_record_holds(records(), _login_needles(), stub)


class TestEmailThrottleRefusal:
    """A store that refuses the email throttle's pipelines leaves no digest in a record."""

    def test_allow_fails_open_when_the_count_is_refused(self, stub, client, records):
        """
        GIVEN a store that takes the cooldown key and the read of the counter but refuses the
            transaction that counts the send
        WHEN a send is asked for
        THEN the send is allowed and no record holds a key or the address digest
        """
        # GIVEN
        throttle = RedisEmailSendThrottle(client, key_prefix=RESET_KEY_PREFIX)
        stub.reply_to("SET", _OK_REPLY, _READONLY_REPLY)
        stub.reply_to("EXEC", _TWO_READS, _EXECABORT_REPLY)

        # WHEN
        allowed = throttle.allow(_IDENTIFIER)

        # THEN
        assert allowed is True
        text = the_record(records(), "throttle_store_unavailable").text
        assert "ReadOnlyError" in text
        assert _READ_ONLY in text
        assert_no_record_holds(records(), _email_needles(), stub)

    def test_allow_fails_open_when_the_read_of_the_counter_is_refused(self, stub, client, records):
        """
        GIVEN a store that takes the cooldown key but answers the read of the counter, queued
            in a transaction, with an error
        WHEN a send is asked for
        THEN the send is allowed, the record names the server's reason, and no record holds a
            key or the address digest
        """
        # GIVEN
        throttle = RedisEmailSendThrottle(client, key_prefix=RESET_KEY_PREFIX)
        stub.reply_to("SET", _OK_REPLY)
        stub.reply_to("GET", _ERR_BOOM)

        # WHEN
        allowed = throttle.allow(_IDENTIFIER)

        # THEN
        assert allowed is True
        text = the_record(records(), "throttle_store_unavailable").text
        assert "boom" in text
        assert_no_record_holds(records(), _email_needles(), stub)

    def test_record_fails_open_when_the_count_is_refused(self, stub, client, records):
        """
        GIVEN a store that takes the cooldown key but refuses the transaction that counts
        WHEN a send is recorded
        THEN the call returns, the record names the reason, and no record holds a key or the
            address digest
        """
        # GIVEN
        throttle = RedisEmailSendThrottle(client, key_prefix=RESET_KEY_PREFIX)
        stub.reply_to("SET", _OK_REPLY, _READONLY_REPLY)

        # WHEN
        throttle.record(_IDENTIFIER)

        # THEN
        text = the_record(records(), "throttle_store_unavailable").text
        assert _READ_ONLY in text
        assert_no_record_holds(records(), _email_needles(), stub)


class TestRevocationStoreRefusal:
    """A store that refuses a session write leaves no session id in a record or a message."""

    def _handler_text(self, error: Exception) -> str:
        """Run the 503 handler on an error and return what its record said."""
        with emitted_records(["api.exception"]) as written:
            response = revocation_store_unavailable_handler(_FAKE_REQUEST, error)  # type: ignore[arg-type]
        assert response.status_code == 503
        return the_record(written(), "revocation_store_request_failed").text

    def _assert_clean(
        self,
        stub: RespStub,
        records: Callable[[], list[Emitted]],
        error: Exception,
        needles: list[str],
    ) -> None:
        """Check the error, its whole chain, the store's warning and the 503 record."""
        assert isinstance(error.__cause__, redis.ReadOnlyError)
        chain = "".join(traceback.format_exception(error))
        warning = the_record(records(), "revocation_store_unavailable")
        assert warning.record.levelno == logging.WARNING
        assert "ReadOnlyError" in warning.text
        assert _READ_ONLY in warning.text
        assert_no_record_holds(records(), needles, stub)
        handler_text = self._handler_text(error)
        for needle in needles:
            assert needle not in str(error)
            assert needle not in chain
            assert needle not in handler_text

    def test_revoke_session_raises_an_error_that_holds_no_session_id(self, stub, client, records):
        """
        GIVEN a store that refuses the transaction that revokes a session
        WHEN the session is revoked
        THEN the store's error and its chain, the warning and the 503 record hold no session
            id and no key
        """
        # GIVEN
        store = RedisRevocationStore(client)

        # WHEN
        with pytest.raises(RevocationStoreError) as raised:
            store.revoke_session(_SESSION_ID, 60)

        # THEN
        self._assert_clean(
            stub, records, raised.value, [_SESSION_ID, f"session:revoked:{_SESSION_ID}"]
        )

    def test_rotate_session_raises_an_error_that_holds_no_session_id_or_token_id(
        self, stub, client, records
    ):
        """
        GIVEN a store whose session holds the expected token id and that refuses the
            transaction that replaces it
        WHEN the session is rotated
        THEN the store's error and its chain, the warning and the 503 record hold no session
            id, token id or key
        """
        # GIVEN
        store = RedisRevocationStore(client)
        stub.reply_to("GET", f"${len(_OLD_JTI)}\r\n{_OLD_JTI}\r\n".encode())

        # WHEN
        with pytest.raises(RevocationStoreError) as raised:
            store.rotate_session(_SESSION_ID, _OLD_JTI, _NEW_JTI, 60)

        # THEN
        self._assert_clean(
            stub,
            records,
            raised.value,
            [_NEW_JTI, f"session:current:{_SESSION_ID}", _SESSION_ID],
        )


@pytest.fixture
def sentry_events() -> Iterator[Callable[[], KeepEnvelopes]]:
    """Start Sentry with the app's own initialisation, sending to a transport that keeps envelopes.

    The client is left unset afterwards, as ``capturing_transport`` leaves it.
    """
    real_init = sentry_sdk.init
    settings = get_settings().model_copy(update={"sentry_dsn": _FAKE_DSN})
    with capturing_transport() as keep:

        def init_with_transport(**kwargs: Any) -> None:
            real_init(**kwargs, transport=keep)

        with patch("api.main.sentry_sdk.init", init_with_transport):
            _init_sentry(settings)
        yield lambda: keep


class TestErrorTrackerEventsOfARefusedWrite:
    """The error tracker receives a refused write without the key in it."""

    def test_the_login_throttle_event_holds_no_digest(self, stub, client, sentry_events):
        """
        GIVEN Sentry started by the app's own initialisation, and a store that refuses writes
        WHEN a login attempt is reserved
        THEN an event names the Redis error class and no item sent holds the key or the digest
        """
        # GIVEN
        throttle = RedisLoginThrottle(client, key_prefix=LOGIN_KEY_PREFIX)
        needles = _login_needles()

        # WHEN
        throttle.reserve(_IDENTIFIER)
        sentry_sdk.flush()

        # THEN
        kept = sentry_events()
        sent = kept.serialized()
        assert stub.received(needles[0])
        assert "ReadOnlyError" in sent
        assert kept.items("event")
        for needle in needles:
            assert needle not in sent

    def test_the_email_throttle_event_holds_no_key_or_digest(self, stub, client, sentry_events):
        """
        GIVEN Sentry started by the app's own initialisation, and a store that takes the
            cooldown key but refuses the transaction that counts the send
        WHEN a send is asked for
        THEN an event names the Redis error class and no item sent holds a key or the digest
        """
        # GIVEN
        throttle = RedisEmailSendThrottle(client, key_prefix=RESET_KEY_PREFIX)
        needles = _email_needles()
        stub.reply_to("SET", _OK_REPLY, _READONLY_REPLY)
        stub.reply_to("EXEC", _TWO_READS, _EXECABORT_REPLY)

        # WHEN
        allowed = throttle.allow(_IDENTIFIER)
        sentry_sdk.flush()

        # THEN
        assert allowed is True
        kept = sentry_events()
        sent = kept.serialized()
        assert stub.received(needles[0])
        assert kept.items("event")
        assert "ReadOnlyError" in sent
        for needle in needles:
            assert needle not in sent

    def test_the_revocation_store_event_holds_no_session_id(self, stub, client, sentry_events):
        """
        GIVEN Sentry started by the app's own initialisation, and a store that refuses the
            transaction that revokes a session
        WHEN the 503 handler answers the store's error
        THEN an event names the Redis error class and no item sent holds the session id value
            or its key
        """
        # GIVEN
        store = RedisRevocationStore(client)

        # WHEN
        with pytest.raises(RevocationStoreError) as raised:
            store.revoke_session(_SESSION_ID, 60)
        response = revocation_store_unavailable_handler(_FAKE_REQUEST, raised.value)  # type: ignore[arg-type]
        sentry_sdk.flush()

        # THEN
        assert response.status_code == 503
        kept = sentry_events()
        sent = kept.serialized()
        assert stub.received(_SESSION_ID)
        assert kept.items("event")
        assert "ReadOnlyError" in sent
        for needle in (_SESSION_ID, f"session:revoked:{_SESSION_ID}"):
            assert needle not in sent

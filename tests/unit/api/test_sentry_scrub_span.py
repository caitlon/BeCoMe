"""Tests of the filter that reduces the attributes of a span to what the tracker may receive."""

from typing import Any

import pytest

from api.observability.sentry_filter import ALLOWED_REQUEST_HEADERS, scrub_span

# Not a credential: user and password of a test URL whose credentials scrub_span must cut.
_CREDENTIALS = "user:pw"  # pragma: allowlist secret


def _span(attributes: Any = None, **fields: Any) -> Any:
    """Build a span in the shape the SDK hands to ``before_send_span``."""
    span: dict[str, Any] = {
        "trace_id": "0123456789abcdef0123456789abcdef",
        "span_id": "0123456789abcdef",
        "name": "/api/v1/health",
        "status": "ok",
        "is_segment": True,
        "start_timestamp": 1.0,
        **fields,
    }
    if attributes is not None:
        span["attributes"] = attributes
    return span


class TestRequestHeaders:
    """Only the headers on the allowlist stay on a span."""

    def test_keeps_the_allowed_headers_with_their_values(self):
        """
        GIVEN a span with every allowed header
        WHEN the filter runs
        THEN each stays, with its list value
        """
        attributes = {
            f"http.request.header.{name}": [f"{name}-value"]
            for name in sorted(ALLOWED_REQUEST_HEADERS)
        }

        result = scrub_span(_span(attributes), {})

        assert result["attributes"] == attributes

    @pytest.mark.parametrize(
        "name",
        [
            "x-probe",
            "cookie",
            "authorization",
            "x-forwarded-for",
            "user-agent",
            "origin",
            "sentry-trace",
            "baggage",
            "accept-encoding",
            "Host",
            "ACCEPT",
            "",
        ],
    )
    def test_drops_a_header_that_is_not_on_the_allowlist_whatever_its_case_and_prefix(self, name):
        """
        GIVEN a span with an allowed header and a header the SDK's substring match could keep
        WHEN the filter runs
        THEN the second is gone and the first stays
        """
        attributes = {
            "http.request.header.host": ["testserver"],
            f"http.request.header.{name}": ["value"],
        }

        result = scrub_span(_span(attributes), {})

        assert result["attributes"] == {"http.request.header.host": ["testserver"]}


class TestDroppedAttributes:
    """The attributes that carry the user, the client or the query never stay on a span."""

    @pytest.mark.parametrize(
        "name",
        [
            "http.request.body.data",
            "user_agent.original",
            "client.address",
            "http.query",
            "url.query",
            "url.fragment",
            "user.id",
            "user.name",
            "user.email",
            "user.ip_address",
            "user.anything_else",
        ],
    )
    def test_drops_the_attribute_and_keeps_its_neighbours(self, name):
        """
        GIVEN a span with the attribute and with attributes that stay
        WHEN the filter runs
        THEN the attribute is gone and the others are as they were
        """
        kept = {"http.route": "/api/v1/health", "http.response.status_code": 200}

        result = scrub_span(_span({**kept, name: "sentinel"}), {})

        assert result["attributes"] == kept

    def test_keeps_an_attribute_whose_name_only_starts_like_a_dropped_one(self):
        """
        GIVEN attributes named ``username``, ``users.count`` and ``user_agent.name``
        WHEN the filter runs
        THEN all three stay, because only the ``user.`` prefix and the listed names are dropped
        """
        attributes = {"username": "a", "users.count": 1, "user_agent.name": "b"}

        assert scrub_span(_span(attributes), {})["attributes"] == attributes

    def test_keeps_the_other_fields_of_the_span(self):
        """
        GIVEN a span with a name, ids, a status and a parent
        WHEN the filter runs
        THEN every field but ``attributes`` is as it was, and the same span is returned
        """
        span = _span({"user.id": "u"}, parent_span_id="fedcba9876543210")
        before = {key: value for key, value in span.items() if key != "attributes"}

        result = scrub_span(span, {})

        assert result is span
        assert {key: value for key, value in result.items() if key != "attributes"} == before


class TestFullUrl:
    """The address of a span loses its query string and fragment."""

    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("http://testserver/api/v1/health?probe=sentinel", "http://testserver/api/v1/health"),
            ("https://api.example.com/p#fragment", "https://api.example.com/p"),
            ("https://api.example.com/p?a=1#fragment", "https://api.example.com/p"),
            ("https://api.example.com/p?", "https://api.example.com/p"),
            ("https://api.example.com:8443/p", "https://api.example.com:8443/p"),
            ("/relative/path?a=1", "/relative/path"),
            (f"https://{_CREDENTIALS}@h.example:8443/p?a=1#f", "https://h.example:8443/p"),
            ("https://user@h.example/p", "https://h.example/p"),
            (f"https://{_CREDENTIALS}@[2001:db8::1]:8443/p?a=1", "https://[2001:db8::1]:8443/p"),
            (f"https://{_CREDENTIALS}@[2001:db8::1]/p", "https://[2001:db8::1]/p"),
        ],
    )
    def test_cuts_the_credentials_the_query_and_the_fragment(self, url, expected):
        """
        GIVEN a span whose address has a user and password, a query string, a fragment, any mix or none
        WHEN the filter runs
        THEN the address has no user or password and ends after the path
        """
        result = scrub_span(_span({"url.full": url}), {})

        assert result["attributes"] == {"url.full": expected}

    @pytest.mark.parametrize(
        "url",
        [
            None,
            3,
            ["http://a/b"],
            b"http://a/b",
            "http://[::1/b?a=1",
            f"https://{_CREDENTIALS}@h.example:notaport/p",
        ],
    )
    def test_drops_an_address_it_cannot_read(self, url):
        """
        GIVEN a span whose address is no string, or a string that is no URL
        WHEN the filter runs
        THEN the address is gone, without an error
        """
        result = scrub_span(_span({"url.full": url, "http.route": "/r"}), {})

        assert result["attributes"] == {"http.route": "/r"}


class TestNeverRaises:
    """A raising hook makes the SDK send the original span, so the filter answers any input."""

    @pytest.mark.parametrize(
        "span",
        [
            _span(),
            {**_span(), "attributes": None},
            _span(attributes=["user.id"]),
            _span(attributes="user.id"),
            _span(attributes=3),
            {},
            None,
            "span",
            [],
        ],
        ids=[
            "no-attributes",
            "attributes-none",
            "attributes-list",
            "attributes-text",
            "attributes-number",
            "empty-dict",
            "none",
            "text",
            "list",
        ],
    )
    def test_returns_the_span_it_was_given_when_it_has_no_attribute_mapping(self, span):
        """
        GIVEN a span with no attributes, or with attributes that are no mapping, or no span at all
        WHEN the filter runs
        THEN the same object comes back, unchanged
        """
        before = repr(span)

        assert scrub_span(span, {}) is span
        assert repr(span) == before

    def test_drops_an_attribute_whose_name_is_no_string(self):
        """
        GIVEN attributes with names that are no strings, next to one that stays
        WHEN the filter runs
        THEN the first are gone and the last is kept
        """
        attributes = {1: "a", None: "b", ("http.query",): "c", "http.route": "/r"}

        result = scrub_span(_span(attributes), {})

        assert result["attributes"] == {"http.route": "/r"}

    def test_accepts_any_hint(self):
        """
        GIVEN a hint that is not a dict
        WHEN the filter runs
        THEN it still returns the span with its attributes reduced
        """
        result = scrub_span(_span({"user.id": "u", "http.route": "/r"}), None)  # type: ignore[arg-type]

        assert result["attributes"] == {"http.route": "/r"}

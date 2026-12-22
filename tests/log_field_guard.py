"""The names a log field may not have, and a check of every record a test run emits.

``docs/security.md`` lists what is never logged. This module holds that list as names of
fields. ``tests/unit/api/test_logging_pii.py`` applies it to the source of ``api/``, and
:func:`install` applies it to the records themselves. The source does not show the shape of
every value (``"context": payload``), but the record does, so a forbidden name nested in such
a value fails the test that emitted it.

The check is about *names*, not values: a field called ``password`` is wrong whatever it
holds, and a keyed tag like ``email_hash`` is fine even though it derives from an address.
"""

import functools
import logging
import re
from collections.abc import Iterator, Mapping
from typing import Any

# Names that must never appear as a log field, at any depth. A part of several words matches
# those words in a row, however the field joins them: ``api key`` covers ``api_key``,
# ``x-api-key`` and ``apiKey``. The list covers the credentials and addresses of the
# never-logged list of ``docs/security.md`` and further identifier name parts.
FORBIDDEN_KEY_PARTS = (
    "password",
    "passwd",
    "passphrase",
    "pwd",
    "token",
    "secret",
    "authorization",
    "auth header",
    "bearer",
    "api key",
    "access key",
    "private key",
    "cookie",
    "credential",
    "digest",
    "csrf",
    "jwt",
    "otp",
    "session id",
    "email",
    "e mail",
    "user name",
    "phone",
    "telephone",
    "phone number",
)

# Parts that count only as whole words, because ordinary words contain them (``footprint``,
# ``microphone``). Every other part also counts inside a word, written together: a compound such
# as ``userpassword``, ``apikey`` or ``accesstoken`` names the same thing as the part alone.
WHOLE_WORD_PARTS = frozenset({"otp", "phone"})

# Names that contain a forbidden part but are safe, with the reason they are safe.
# An entry that nothing logs any more, or that no part matches, fails a test.
ALLOWED_KEYS = frozenset(
    {
        # A keyed HMAC tag of an address (``api.auth.logging.hash_email``), set from that
        # call at every site: it correlates repeated attempts and reveals no address.
        "email_hash",
        # Integer counts of the model's tokens (text units) in one assistant turn, summed
        # from the usage the model server reports; never a credential.
        "input_tokens",
        "output_tokens",
        "total_tokens",
        # What Cloudflare's siteverify answered for a Turnstile token: the action name the
        # widget was rendered with and the hostname it ran on. Both are public page
        # identifiers; the token itself never reaches the record.
        "token_action",
        "token_hostname",
    }
)

# A run of capitals before a capitalised word is a word of its own: ``JWTValue`` is two.
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
_SEPARATORS = re.compile(r"[^a-z0-9]+")
_INSTALLED_MARK = "_become_log_field_guard"

# ``logger: path of the field`` for each forbidden field emitted and not yet reported.
violations: list[str] = []


@functools.cache
def names_forbidden_part(key: str) -> bool:
    """Tell whether a field name holds a forbidden part, the allowed names not considered.

    :param key: Name of a log field, in any spelling.
    :return: Whether one of :data:`FORBIDDEN_KEY_PARTS` matches it.
    """
    words = [word.lower() for word in _WORD.findall(key)]
    pieces = _SEPARATORS.split(key.lower())
    for part in FORBIDDEN_KEY_PARTS:
        run = part.split()
        starts = range(len(words) - len(run) + 1)
        if any(_same_words(words[start : start + len(run)], run) for start in starts):
            return True
        joined = "".join(run)
        if part not in WHOLE_WORD_PARTS and any(joined in piece for piece in pieces):
            return True
    return False


def _same_words(words: list[str], run: list[str]) -> bool:
    """Compare the words of a field with those of a part, the last one in the plural too."""
    return words == run or words == [*run[:-1], f"{run[-1]}s"]


def is_forbidden(key: str) -> bool:
    """Tell whether a log field may not have this name.

    :param key: Name of a log field.
    :return: Whether it holds a forbidden part and is not in :data:`ALLOWED_KEYS`.
    """
    return key not in ALLOWED_KEYS and names_forbidden_part(key)


def forbidden_paths(value: object, path: str = "") -> Iterator[str]:
    """Find the forbidden names in a value, at every depth.

    Read are the containers the JSON formatter writes with their keys: mappings, lists and
    tuples, and sets on the way.

    :param value: The fields of a record, or a value inside them.
    :param path: Where the value sits, such as ``context.sources[]``.
    :return: The path of each name :func:`is_forbidden` refuses.
    """
    if isinstance(value, Mapping):
        for key, inner in value.items():
            where = f"{path}.{key}" if path else str(key)
            if is_forbidden(str(key)):
                yield where
            yield from forbidden_paths(inner, where)
    elif isinstance(value, (list, tuple, set, frozenset)):
        for inner in value:
            yield from forbidden_paths(inner, f"{path}[]")


def install() -> None:
    """Check the fields of every record an ``api`` logger emits, for the rest of the process.

    The check sits in ``Logger.makeRecord``, which puts ``extra`` on the record as the caller
    passed it, so no handler, filter or propagation switch decides what is checked. A violation
    is kept in :data:`violations` and not raised, because the code under test may swallow the
    error; the root ``conftest.py`` fails the test. It also opens the ``api`` logger to DEBUG, so
    that a record no test asks for is emitted and checked too.
    """
    if hasattr(logging.Logger, _INSTALLED_MARK):
        return
    make_record = logging.Logger.makeRecord

    @functools.wraps(make_record)
    def checked(self: logging.Logger, *args: Any, **kwargs: Any) -> logging.LogRecord:
        record = make_record(self, *args, **kwargs)
        if self.name == "api" or self.name.startswith("api."):
            violations.extend(f"{self.name}: {path}" for path in forbidden_paths(vars(record)))
        return record

    logging.Logger.makeRecord = checked  # type: ignore[method-assign]
    setattr(logging.Logger, _INSTALLED_MARK, True)


def take_violations() -> list[str]:
    """Return the violations recorded since the last call, each once, and forget them."""
    found = sorted(set(violations))
    violations.clear()
    return found

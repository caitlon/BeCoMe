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
from collections.abc import Collection, Iterable, Iterator, Mapping
from typing import Any

# Names that must never appear as a log field, at any depth. A part matches anywhere in a name,
# in any case, and a part of several words matches them joined by nothing or by any separator:
# ``api key`` covers ``api_key``, ``x-api-key``, ``apiKey`` and ``openapi_key``. The list covers
# the credentials and addresses of the never-logged list of ``docs/security.md`` and further
# identifier name parts.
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
    "user name",
    "phone",
)

# Ordinary words that hold a short part (``otp``, ``phone``). They are taken out of a name before it
# is matched, so ``footprint`` passes and ``footprint_otp`` does not.
ORDINARY_WORDS = ("footprint", "footpath", "hotpath", "microphone", "headphone")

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

_SEPARATORS = re.compile(r"[^a-z0-9]+")
# ``e_mail`` at the start of a word: in ``welcome_mail`` the ``e`` belongs to the word before.
_SPLIT_EMAIL = re.compile(r"(?<![a-z0-9])e_mail")
_INSTALLED_MARK = "_become_log_field_guard"

# ``logger: path of the field`` for each forbidden field emitted and not yet reported.
violations: list[str] = []


@functools.cache
def names_forbidden_part(key: str) -> bool:
    """Tell whether a field name holds a forbidden part, the allowed names not considered.

    :param key: Name of a log field, in any spelling.
    :return: Whether one of :data:`FORBIDDEN_KEY_PARTS` matches it.
    """
    name = _SPLIT_EMAIL.sub("email", _SEPARATORS.sub("_", key.lower()))
    for word in ORDINARY_WORDS:
        name = name.replace(word, "")
    return any(
        part.replace(" ", "_") in name or part.replace(" ", "") in name
        for part in FORBIDDEN_KEY_PARTS
    )


def is_forbidden(key: str) -> bool:
    """Tell whether a log field may not have this name.

    :param key: Name of a log field.
    :return: Whether it holds a forbidden part and is not in :data:`ALLOWED_KEYS`.
    """
    return key not in ALLOWED_KEYS and names_forbidden_part(key)


def _named_fields(value: object) -> dict[str, object]:
    """Return the fields a named tuple, a dataclass or a model declares.

    A value comes from ``__dict__`` where there is one, so a lazy attribute of a database model is
    not loaded by the check.
    """
    kind = type(value)
    if isinstance(value, tuple):
        labels = getattr(kind, "_fields", None)
        return dict(zip(labels, value, strict=False)) if isinstance(labels, tuple) else {}
    names: Iterable[str] = (
        getattr(kind, "__dataclass_fields__", None) or getattr(kind, "model_fields", None) or ()
    )
    held = getattr(value, "__dict__", None)
    if held is None:
        return {name: getattr(value, name, None) for name in names}
    return {name: held.get(name) for name in names}


def forbidden_paths(
    value: object, path: str = "", around: tuple[object, ...] = ()
) -> Iterator[str]:
    """Find the forbidden names in a value, at every depth.

    Read are mappings, the items of every other collection, such as a list or ``values()``, and
    the declared fields of dataclasses, models and named tuples. The JSON formatter writes a dict
    with its keys, a named tuple as a list of its values and any object it does not know as its
    ``repr``, which names the fields.

    :param value: The fields of a record, or a value inside them.
    :param path: Where the value sits, such as ``context.sources[]``.
    :param around: The values it sits in. One that comes back inside itself is not read again.
    :return: The path of each name :func:`is_forbidden` refuses.
    """
    if any(value is outer for outer in around):
        return
    around = (*around, value)
    fields = value if isinstance(value, Mapping) else _named_fields(value)
    for key, inner in fields.items():
        where = f"{path}.{key}" if path else str(key)
        if is_forbidden(str(key)):
            yield where
        yield from forbidden_paths(inner, where, around)
    if isinstance(value, Collection) and not isinstance(value, (str, Mapping)):
        for inner in value:
            yield from forbidden_paths(inner, f"{path}[]", around)


def install() -> None:
    """Check the fields of every record an ``api`` logger emits, for the rest of the process.

    The check sits in ``Logger.makeRecord``, which puts ``extra`` on the record as the caller
    passed it, so no handler, filter or propagation switch decides what is checked. A violation
    is kept in :data:`violations` and not raised, because the code under test may swallow the
    error; the root ``conftest.py`` fails the test. The ``api`` logger is opened to DEBUG, so that
    a record no test asks for is emitted and checked too.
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
    logging.getLogger("api").setLevel(logging.DEBUG)


def take_violations() -> list[str]:
    """Return the violations recorded since the last call, each once, and forget them."""
    found = sorted(set(violations))
    violations.clear()
    return found

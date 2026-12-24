"""The store key both throttles derive from an identifier."""

import hashlib


def identifier_digest(identifier: str) -> str:
    """Return the SHA-256 hex digest of a normalized identifier, so no raw value is stored.

    Never log this value. It is an unkeyed digest, so anyone holding the logs could
    hash a guessed address and confirm it appears, which is exactly the account-existence
    oracle ``api.auth.logging.hash_email`` is keyed to prevent. Records of the throttles
    name the flow, never the account or the address. The address-scoped event belongs at
    the call site in ``api/routes/auth.py``, which has the keyed tag.

    :param identifier: Email address or other identifier a throttle counts by.
    :return: Hex digest of the identifier, stripped and lowercased.
    """
    return hashlib.sha256(identifier.strip().lower().encode()).hexdigest()

"""The stored form of the tokens that mailed links carry."""

import hashlib


def hash_token(raw_token: str) -> str:
    """Return the SHA-256 hex digest of a raw password-reset or activation token.

    The digest is what the database holds, so a link already mailed works only while
    this function gives the same digest for its token.

    :param raw_token: The raw, high-entropy token sent to the user.
    :return: 64-character hex digest stored in the database.
    """
    return hashlib.sha256(raw_token.encode()).hexdigest()

"""bcrypt at its lowest cost while the tests run (no network, no database).

One hash or one check at the cost the application uses takes a fifth of a second and more, and
almost every API test signs up and signs in. The cost is what makes a stolen hash expensive to
guess, so it matters for a stored password and not for a test account.

Only the default of ``bcrypt.gensalt`` changes: the format of the hash, the check against it and a
cost that the caller names stay the library's own. A check costs what the hash it reads was made
with, so it gets cheaper by itself. The application has no setting for the cost, so nothing here
can reach a deployed service, and ``tests/unit/api/auth/test_password.py`` pins the cost it uses.
"""

import bcrypt

# The lowest cost bcrypt accepts.
_LOWEST = 4

real_gensalt = bcrypt.gensalt


def _gensalt(rounds: int = _LOWEST, prefix: bytes = b"2b") -> bytes:
    return real_gensalt(rounds, prefix)


def install() -> None:
    """Give ``bcrypt.gensalt`` the lowest cost as its default, for the life of the process."""
    bcrypt.gensalt = _gensalt

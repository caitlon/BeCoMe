"""Clear the caches of the number check's text readers, for the tests that time them."""

from types import ModuleType

from api.assistant.agent import character_references, checks, inline_markup, list_numbering

_MODULES: tuple[ModuleType, ...] = (
    checks,
    character_references,
    inline_markup,
    list_numbering,
)


def clear_text_caches() -> None:
    """Forget every text the readers keep, so that a timed run reads its text anew.

    ``assert_linear_time`` runs the short text at least three times and keeps the shortest
    time, which would be the time of a cache. The caches of these modules are found by their
    ``cache_clear``, so a new one there is cleared too.
    """
    for module in _MODULES:
        for reader in vars(module).values():
            if hasattr(reader, "cache_clear"):
                reader.cache_clear()

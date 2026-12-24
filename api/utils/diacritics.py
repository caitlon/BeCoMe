"""Removal of diacritics, for matching and for ASCII names."""

import unicodedata


def strip_diacritics(text: str) -> str:
    """Drop the diacritics of a text, keeping the case of its letters.

    :param text: Any text.
    :return: The text decomposed (NFKD) with its combining marks removed. A letter that does
        not decompose, such as a barred l, stays as it is.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(char for char in decomposed if not unicodedata.combining(char))

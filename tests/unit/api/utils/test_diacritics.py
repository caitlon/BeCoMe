"""Tests for dropping diacritics."""

import pytest

from api.utils.diacritics import strip_diacritics


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "P\u0159\u00edli\u0161 \u017elu\u0165ou\u010dk\u00fd K\u016e\u0147",
            "Prilis zlutoucky KUN",
        ),
        ("e\u0301", "e"),
        ("\ufb01le \u2460", "file 1"),
        ("\u0141\u00f3d\u017a \u00df", "\u0141odz \u00df"),
    ],
    ids=["czech_keeps_case", "combining_mark", "compatibility_forms", "letters_without_a_base"],
)
def test_drops_the_marks_and_keeps_the_letters(text, expected):
    """
    GIVEN a text with accented or compatibility characters
    WHEN its diacritics are dropped
    THEN the base letters stay in their case and the rest is left as it is
    """
    assert strip_diacritics(text) == expected

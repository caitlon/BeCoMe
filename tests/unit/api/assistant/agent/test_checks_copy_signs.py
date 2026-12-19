"""Tests for a copy of a name that ends in a minus sign before an emphasised number."""

import pytest

from api.assistant.agent import service as service_module
from api.assistant.agent.checks import find_ungrounded_numbers
from tests.unit.api.assistant.agent.test_service import _ctx

_MINUS = "\u2212"
_ALPHA = f"Alpha {_MINUS}"
_PLAN = f"Plan 7 {_MINUS}"


def _case(name, answer, copy, expected, plain=None):
    """Build a row: the answer, the copy it is checked with, and what the scans report.

    :param expected: What the masked scan reports, and the plain scan too unless ``plain`` is given.
    :param plain: What the plain scan reports, where the copy holds a number of its own.
    """
    return pytest.param(answer, copy, expected, expected if plain is None else plain, id=name)


# fmt: off
_SIGNED = [
    # A copy that ends in U+2212 before an underscore run keeps the minus, so the number after it
    # is signed in the masked scan as it is in the plain scan.
    _case("unicode-minus-ends-the-copy", f"{_ALPHA}_5_", _ALPHA, [f"{_MINUS}5"]),
    _case("unicode-minus-ends-a-copy-with-a-number", f"{_PLAN}_5_", _PLAN, [f"{_MINUS}5"],
          plain=["7", f"{_MINUS}5"]),
    _case("unicode-minus-before-bold", f"{_ALPHA}__5__", _ALPHA, [f"{_MINUS}5"]),
    _case("unicode-minus-before-bold-italic", f"{_ALPHA}___5___", _ALPHA, [f"{_MINUS}5"]),
    _case("unicode-minus-in-a-sentence", f"So {_ALPHA}_5_ in all.", _ALPHA, [f"{_MINUS}5"]),
    _case("unicode-minus-at-both-ends", f"({_MINUS}Alpha {_MINUS}_5_)", f"{_MINUS}Alpha {_MINUS}",
          [f"{_MINUS}5"]),
    # Controls: no mark makes no copy (a digit follows the name), and ASCII ``-`` was kept already.
    _case("no-mark-is-no-copy", f"{_ALPHA}5", _ALPHA, [f"{_MINUS}5"]),
    _case("ascii-minus-ends-the-copy", "Alpha -_5_", "Alpha -", ["-5"]),
]
# Shapes whose reading may change with the star emphasis or a line break; the masked scan only has
# to read them as the plain scan does.
_AGREEING = [
    _case("unicode-minus-before-stars", f"{_ALPHA}**5**", _ALPHA, None),
    _case("unicode-minus-before-stars-in-underscores", f"{_ALPHA}_**5**_", _ALPHA, None),
    _case("unicode-minus-starts-the-copy", f"{_MINUS}Alpha _5_", f"{_MINUS}Alpha", None),
    _case("unicode-minus-before-a-line-break", f"{_ALPHA}\n5", _ALPHA, None),
    _case("unicode-minus-before-a-line-break-and-a-mark", f"{_ALPHA}\n_5_", _ALPHA, None),
    _case("unicode-minus-before-a-space-and-a-mark", f"{_ALPHA} _5_", _ALPHA, None),
    _case("two-unicode-minus-signs", f"Alpha {_MINUS}{_MINUS}_5_", f"Alpha {_MINUS}{_MINUS}", None),
    _case("signed-number-inside-the-mark", f"{_ALPHA}_{_MINUS}5_", _ALPHA, None),
]
# fmt: on


class TestASignAfterACopy:
    """A minus sign that ends a copy is read by the masked scan as the plain scan reads it."""

    @pytest.mark.parametrize(("answer", "copy", "expected", "plain"), _SIGNED)
    def test_the_number_after_the_copy_keeps_its_sign(self, answer, copy, expected, plain):
        """
        GIVEN an answer that repeats a name ending in a minus sign (U+2212, or ASCII ``-`` as a
              control) right before an underscore run around a number, grounded by the bare
              number (the table above, with two controls)
        WHEN it is checked with and without the name as a copy
        THEN both scans report the signed number, which the grounding does not support, and
             the plain scan also the name's own number
        """
        assert find_ungrounded_numbers(answer, ["5"]) == plain
        assert find_ungrounded_numbers(answer, ["5"], copies=[copy]) == expected

    @pytest.mark.parametrize(("answer", "copy", "_expected", "_plain"), _AGREEING)
    def test_the_masked_scan_reads_what_the_plain_scan_reads(self, answer, copy, _expected, _plain):
        """
        GIVEN an answer that repeats a name with a minus sign at its start or end, before stars,
              a line break, a space, a second minus or a signed number (the table above)
        WHEN it is checked with and without the name as a copy, with no grounding
        THEN both scans report the same numbers
        """
        assert find_ungrounded_numbers(answer, [], copies=[copy]) == find_ungrounded_numbers(
            answer, []
        )


class TestTheSignedNumberInTheService:
    """The three lists of a turn keep a signed number after a name ungrounded."""

    @pytest.mark.parametrize(
        ("answer", "name", "named"),
        [
            pytest.param(f"{_ALPHA}_5_", _ALPHA, [], id="name-without-a-number"),
            pytest.param(f"{_PLAN}_5_", _PLAN, ["7"], id="name-with-a-number"),
        ],
    )
    @pytest.mark.parametrize("kind", ["project", "expert"])
    def test_the_signed_number_stays_ungrounded(self, answer, name, named, kind):
        """
        GIVEN a project's or an expert's name that ends in U+2212, repeated right before an
              underscore run around 5, with 5 as the grounding
        WHEN the turn's numbers are checked
        THEN the signed number is ungrounded, and the name's own number, if it has one, is on the
             line of its kind
        """
        ctx = _ctx()
        setattr(ctx, f"{kind}_name_copies", [name])

        checked = service_module._check_numbers(answer, ["5"], ctx)

        lists = {"project": checked.project_name, "expert": checked.expert_name}
        assert checked.ungrounded == [f"{_MINUS}5"]
        assert lists[kind] == named
        assert all(not numbers for other, numbers in lists.items() if other != kind)

"""Tests for a copy of a name that ends in a minus sign before an emphasised number."""

import pytest

from api.assistant.agent import service as service_module
from api.assistant.agent.checks import find_ungrounded_numbers
from tests.unit.api.assistant.agent.test_service import _ctx

_MINUS = "\u2212"
_ALPHA = f"Alpha {_MINUS}"
_PLAN = f"Plan 7 {_MINUS}"


def _case(name, answer, copies, expected):
    """Build a row: the answer, the copies it is checked with, and what both scans report.

    :param expected: What the masked scan reports, and the plain scan too.
    """
    return pytest.param(answer, copies, expected, expected, id=name)


# fmt: off
_SIGNED = [
    # A copy that ends in U+2212 before an underscore run keeps the minus, so the number after it
    # is signed in the masked scan as it is in the plain scan.
    _case("unicode-minus-ends-the-copy", f"{_ALPHA}_5_", (_ALPHA,), [f"{_MINUS}5"]),
    # The name holds a number of its own, which only the plain scan reports.
    pytest.param(f"{_PLAN}_5_", (_PLAN,), [f"{_MINUS}5"], ["7", f"{_MINUS}5"],
                 id="unicode-minus-ends-a-copy-with-a-number"),
    _case("unicode-minus-before-bold", f"{_ALPHA}__5__", (_ALPHA,), [f"{_MINUS}5"]),
    _case("unicode-minus-before-bold-italic", f"{_ALPHA}___5___", (_ALPHA,), [f"{_MINUS}5"]),
    _case("unicode-minus-in-a-sentence", f"So {_ALPHA}_5_ in all.", (_ALPHA,), [f"{_MINUS}5"]),
    _case("unicode-minus-at-both-ends", f"({_MINUS}Alpha {_MINUS}_5_)",
          (f"{_MINUS}Alpha {_MINUS}",), [f"{_MINUS}5"]),
    _case("two-names-ending-in-a-minus", f"{_ALPHA}_5_ and Beta {_MINUS}_6_",
          (_ALPHA, f"Beta {_MINUS}"), [f"{_MINUS}5", f"{_MINUS}6"]),
    # Controls: no mark makes no copy (a digit follows the name), and ASCII ``-`` was kept already.
    _case("no-mark-is-no-copy", f"{_ALPHA}5", (_ALPHA,), [f"{_MINUS}5"]),
    _case("ascii-minus-ends-the-copy", "Alpha -_5_", ("Alpha -",), ["-5"]),
]
# Shapes whose reading may change with the star emphasis or a line break; the masked scan only has
# to read them as the plain scan does.
_AGREEING = [
    pytest.param(f"{_ALPHA}**5**", (_ALPHA,), id="unicode-minus-before-stars"),
    pytest.param(f"{_ALPHA}_**5**_", (_ALPHA,), id="unicode-minus-before-stars-in-underscores"),
    pytest.param(f"{_MINUS}Alpha _5_", (f"{_MINUS}Alpha",), id="unicode-minus-starts-the-copy"),
    pytest.param(f"{_ALPHA}\n5", (_ALPHA,), id="unicode-minus-before-a-line-break"),
    pytest.param(f"{_ALPHA}\n_5_", (_ALPHA,), id="unicode-minus-before-a-line-break-and-a-mark"),
    pytest.param(f"{_ALPHA} _5_", (_ALPHA,), id="unicode-minus-before-a-space-and-a-mark"),
    pytest.param(f"Alpha {_MINUS}{_MINUS}_5_", (f"Alpha {_MINUS}{_MINUS}",),
                 id="two-unicode-minus-signs"),
    pytest.param(f"{_ALPHA}_{_MINUS}5_", (_ALPHA,), id="signed-number-inside-the-mark"),
]
# fmt: on


class TestASignAfterACopy:
    """A minus sign that ends a copy is read by the masked scan as the plain scan reads it."""

    @pytest.mark.parametrize(("answer", "copies", "expected", "plain"), _SIGNED)
    def test_the_number_after_the_copy_keeps_its_sign(self, answer, copies, expected, plain):
        """
        GIVEN an answer that repeats one or two names ending in a minus sign (U+2212, or ASCII
              ``-`` as a control) right before an underscore run around a number, grounded by the
              bare number (the table above, with two controls)
        WHEN it is checked with and without the names as copies
        THEN both scans report the signed numbers, which the grounding does not support, and
             the plain scan also the name's own number
        """
        assert find_ungrounded_numbers(answer, ["5"]) == plain
        assert find_ungrounded_numbers(answer, ["5"], copies=list(copies)) == expected

    @pytest.mark.parametrize(("answer", "copies"), _AGREEING)
    def test_the_masked_scan_reads_what_the_plain_scan_reads(self, answer, copies):
        """
        GIVEN an answer that repeats a name with a minus sign at its start or end, before stars,
              a line break, a space, a second minus or a signed number (the table above)
        WHEN it is checked with and without the name as a copy, with no grounding
        THEN both scans report the same numbers
        """
        assert find_ungrounded_numbers(answer, [], copies=list(copies)) == find_ungrounded_numbers(
            answer, []
        )


class TestTheSignedNumberInTheService:
    """The three lists of a turn keep a signed number grounded after a name ending in a minus."""

    @pytest.mark.parametrize(
        ("answer", "name", "named"),
        [
            pytest.param(f"{_ALPHA}_5_", _ALPHA, [], id="name-without-a-number"),
            pytest.param(f"{_PLAN}_5_", _PLAN, ["7"], id="name-with-a-number"),
        ],
    )
    @pytest.mark.parametrize("kind", ["project", "expert"])
    def test_the_signed_number_stays_grounded(self, answer, name, named, kind):
        """
        GIVEN a project's or an expert's name that ends in U+2212, repeated right before an
              underscore run around 5, with the signed number as the grounding
        WHEN the turn's numbers are checked
        THEN the signed number is grounded, and the name's own number, if it has one, is on the
             line of its kind
        """
        ctx = _ctx()
        setattr(ctx, f"{kind}_name_copies", [name])

        checked = service_module._check_numbers(answer, [f"{_MINUS}5"], ctx)

        lists = {"project": checked.project_name, "expert": checked.expert_name}
        assert checked.ungrounded == []
        assert lists[kind] == named
        assert all(not numbers for other, numbers in lists.items() if other != kind)

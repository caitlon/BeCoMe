"""Tests for the shapes of numbered lines that the number check and the chat panel read alike.

The shapes are in ``tests/shared/assistant_list_shapes.json``, which the frontend test
``AssistantMarkdown.listShapes.test.tsx`` reads too. It renders each shape with the chat panel
(react-markdown, so micromark) and asserts the lists, the items and the text the panel shows. This
file asserts that the number check reads the same lists, with the parser it uses (markdown-it and
the rules of ``checks.py`` for what the two read differently), and reports the numbers listed
for it, the numbers the check reports with no grounding: a number the panel shows as text, an
opening number above 1, a later item off its place, a number on a line the list-numbering reader
leaves checked. A shape that the two tests read differently is a number the check skips and
someone reading the panel sees, so a new one goes in the file first.
"""

import json
from pathlib import Path

import pytest
from markdown_it.token import Token

from api.assistant.agent import list_numbering
from api.assistant.agent.checks import _DATE_AT_MARKER, find_ungrounded_numbers
from api.utils.invisible import strip_invisible

_FIXTURE = Path(__file__).resolve().parents[4] / "shared" / "assistant_list_shapes.json"
_SHAPES = json.loads(_FIXTURE.read_text(encoding="utf-8"))["shapes"]


def _ordered_entry(token: Token, cut: set[int], html: int) -> dict[str, int] | None:
    """Open the record of a list the check reads as an ordered list, or none for any other.

    :param token: The ``ordered_list_open`` or ``bullet_list_open`` token.
    :param cut: The lines where the reader leaves a list as text.
    :param html: The first line that may start HTML, or the line count when none does.
    :return: The empty record of the list, ``None`` for a bullet list or a list read as text.
    """
    first = token.map[0] if token.map else -1
    if token.type == "ordered_list_open" and first not in cut and first < html:
        return {"start": -1, "items": 0}
    return None


def _collect_lists(tokens: list[Token], cut: set[int], html: int) -> list[dict[str, int]]:
    """Walk the tokens and record the start and the item count of each list the check reads.

    :param tokens: The block tokens of the text.
    :param cut: The lines where the reader leaves a list as text.
    :param html: The first line that may start HTML, or the line count when none does.
    :return: The ordered lists in document order; a list nested in a bullet counts too.
    """
    lists: list[dict[str, int]] = []
    open_lists: list[dict[str, int] | None] = []
    for token in tokens:
        if token.type in ("ordered_list_open", "bullet_list_open"):
            entry = _ordered_entry(token, cut, html)
            if entry is not None:
                lists.append(entry)
            open_lists.append(entry)
        elif token.type in ("ordered_list_close", "bullet_list_close"):
            open_lists.pop()
        elif token.type == "list_item_open" and open_lists[-1] is not None:
            _count_item(open_lists[-1], token)
    return lists


def _count_item(entry: dict[str, int], token: Token) -> None:
    """Count one item in the record of its list, and take the list's start from the first.

    :param entry: The record of the list the item is in.
    :param token: The ``list_item_open`` token, whose ``info`` is the number as written.
    """
    if entry["items"] == 0:
        entry["start"] = int(token.info)
    entry["items"] += 1


def _lists_as_read(markdown: str) -> list[dict[str, int]]:
    """List the ordered lists the number check reads in a text, in document order.

    A list the check reads as text (its first item is on a line where the panel shows no list,
    see ``_ListReader``, or on or after a line that may start HTML or holds only a no-break
    space) is left out, and so is a bullet list.

    :param markdown: The answer.
    :return: The ``start`` number and the count of ``items`` of each ordered list.
    """
    neutral = list_numbering._neutralise_definitions(strip_invisible(markdown))
    lines = list_numbering._NEWLINE.split(neutral)
    tokens = list_numbering._BLOCKS.parse(neutral, {})
    _items, cut = list_numbering._ListReader(tokens, lines, _DATE_AT_MARKER).read()
    html = next(
        (n for n, line in enumerate(lines) if list_numbering._unsure_line(line)), len(lines)
    )
    return _collect_lists(tokens, cut, html)


def test_the_file_holds_the_shapes():
    """
    GIVEN the shared file of shapes
    WHEN it is loaded
    THEN it holds more than 40 shapes, each with its own id, as the frontend test asserts
         (an empty list would leave the parametrized tests below with nothing to run)
    """
    ids = [shape["id"] for shape in _SHAPES]
    assert len(ids) > 40
    assert len(set(ids)) == len(ids)


@pytest.mark.parametrize("shape", _SHAPES, ids=[shape["id"] for shape in _SHAPES])
class TestSharedShapes:
    """Each shape of the shared file, read by the number check."""

    def test_the_check_reads_the_lists_the_panel_shows(self, shape):
        """
        GIVEN a shape and the ordered lists the panel renders for it
        WHEN the number check reads its structure
        THEN it finds the same lists, each with the same start and the same number of items,
             except where the file says the check reads a line as text, which only checks more
        """
        assert _lists_as_read(shape["markdown"]) == shape.get("checkOls", shape["ols"])

    def test_the_check_reports_the_numbers_the_file_lists(self, shape):
        """
        GIVEN a shape and the numbers the check reports for it with no grounding, such as a
              number the panel shows as text, an opening number above 1, a later item off its
              place or a number on a line the reader leaves checked
        WHEN the numbers are checked against no grounding
        THEN exactly those numbers are reported
        """
        assert find_ungrounded_numbers(shape["markdown"], []) == shape["reported"]

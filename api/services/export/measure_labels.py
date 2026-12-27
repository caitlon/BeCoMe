"""Place the labels of the mean, the median and the best compromise on a chart.

The charts name each measure beside its own line, so the labels must stay apart however
close the lines are. The best compromise takes the top row, centred on its line. The mean
and the median share the row below, each on its own side of the pair, and take separate
rows only when an edge of the canvas pushes them into each other. When a name that an edge sent
to the other side would cover the line of the best compromise, the three stand as stairs on that
side if there is room, the compromise in the middle row. A lower step takes the other side of
its line, or moves back into the canvas, when its own side will not hold it, and a label centred
over its line has the line begin under it.

``frontend/src/components/visualizations/measure-labels.ts`` holds the same rule for the page.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal

Anchor = Literal["start", "middle", "end"]

# Space between a line and its label, and the least space between two labels of a row.
LABEL_GAP = 5.0


@dataclass(frozen=True, slots=True)
class Measure:
    """A measure to label.

    :ivar x: Where its line stands.
    :ivar width: How wide its label prints.
    """

    x: float
    width: float


@dataclass(frozen=True, slots=True)
class LabelPlacement:
    """Where one label is drawn.

    :ivar x: The x to draw the text at.
    :ivar anchor: Which part of the text sits at ``x``.
    :ivar row: Row of the label, counted from the top.
    """

    x: float
    anchor: Anchor
    row: int

    def left_edge(self, width: float) -> float:
        """Return where a label of this width begins.

        :param width: Printed width of the label.
        :return: The x of its left edge.
        """
        return self.x - {"start": 0.0, "middle": width / 2, "end": width}[self.anchor]


@dataclass(frozen=True, slots=True)
class MeasureLayout:
    """Placements of the three labels, and the number of rows they fill."""

    mean: LabelPlacement
    median: LabelPlacement
    best: LabelPlacement
    rows: int


def place_labels(mean: Measure, median: Measure, best: Measure, width: float) -> MeasureLayout:
    """Place the three labels so that none covers another or leaves the canvas.

    :param mean: The arithmetic mean.
    :param median: The median.
    :param best: The best compromise, which lies between the other two.
    :param width: Width of the canvas.
    :return: Where each label goes and how many rows are used.
    """
    mean_first = mean.x <= median.x
    left, right = (mean, median) if mean_first else (median, mean)
    left_x, left_anchor, left_switched = _beside(left, True, width)
    right_x, right_anchor, right_switched = _beside(right, False, width)
    left_place = LabelPlacement(left_x, left_anchor, 1)
    right_place = LabelPlacement(right_x, right_anchor, 1)
    left_start = left_place.left_edge(left.width)
    right_start = right_place.left_edge(right.width)
    best_place = centred(best, width)
    left_covers = left_switched and left_start <= best.x <= left_start + left.width
    right_covers = right_switched and right_start <= best.x <= right_start + right.width
    if left_covers and (steps := _stairs((left, best, right), False, width)):
        left_place, best_place, right_place = steps
    elif right_covers and (steps := _stairs((right, best, left), True, width)):
        right_place, best_place, left_place = steps
    elif (
        left_start < right_start + right.width + LABEL_GAP
        and right_start < left_start + left.width + LABEL_GAP
    ):
        if right_switched and not left_switched:
            left_place = replace(left_place, row=2)
        else:
            right_place = replace(right_place, row=2)
    placed = (left_place, right_place)
    mean_place, median_place = placed if mean_first else placed[::-1]
    rows = max(left_place.row, right_place.row) + 1
    return MeasureLayout(mean_place, median_place, best_place, rows)


def _stairs(lines: Sequence[Measure], on_left: bool, width: float) -> list[LabelPlacement] | None:
    """Stand the labels one under another, the top one on the given side of its line.

    Each label below tries that side, then the other, then moves back into the canvas as far as
    it needs to.

    :param lines: The measures from the top row down.
    :param on_left: Whether the stairs stand left of their lines.
    :param width: Width of the canvas.
    :return: The placements from the top down, or ``None`` if a label has no such place clear of
        the higher lines.
    """
    places: list[LabelPlacement] = []
    for row, line in enumerate(lines):
        left, right = line.x - LABEL_GAP - line.width, line.x + LABEL_GAP
        near, far = (left, right) if on_left else (right, left)
        # The top label stands on the side of the stairs or nowhere
        sides = (near, far) if row else (near,)
        tried = [start for start in sides if start >= 0 and start + line.width <= width]
        if row and line.width <= width:
            tried.append(max(0.0, min(near, width - line.width)))
        free = [start for start in tried if _is_clear(start, line.width, lines[:row])]
        if not free:
            return None
        places.append(_anchored(line, free[0], row))
    return places


def _is_clear(start: float, label: float, higher: Sequence[Measure]) -> bool:
    """Tell whether a label that begins here lies over none of the higher lines.

    :param start: Where the label begins.
    :param label: Printed width of the label.
    :param higher: The measures whose lines go higher than this label.
    :return: Whether every one of those lines passes beside it.
    """
    return not any(start <= line.x <= start + label for line in higher)


def _anchored(line: Measure, start: float, row: int) -> LabelPlacement:
    """Anchor a label to its line, or centre it when it stands over the line.

    :param line: The measure being labelled.
    :param start: Where the label begins.
    :param row: Row of the label.
    :return: The placement.
    """
    if start > line.x:
        return LabelPlacement(start, "start", row)
    if start + line.width < line.x:
        return LabelPlacement(start + line.width, "end", row)
    return LabelPlacement(start + line.width / 2, "middle", row)


def _beside(line: Measure, on_left: bool, width: float) -> tuple[float, Anchor, bool]:
    """Stand a label beside its line, on the preferred side when it fits there.

    :param line: The measure being labelled.
    :param on_left: Whether the label prefers the left side of the line.
    :param width: Width of the canvas.
    :return: The x, the anchor, and whether the label had to switch sides.
    """
    sides: list[tuple[float, Anchor, bool]] = [
        (line.x - LABEL_GAP, "end", line.x - LABEL_GAP - line.width >= 0),
        (line.x + LABEL_GAP, "start", line.x + LABEL_GAP + line.width <= width),
    ]
    preferred, other = sides if on_left else sides[::-1]
    for switched, (x, anchor, fits) in enumerate((preferred, other)):
        if fits:
            return x, anchor, bool(switched)
    return (0.0, "start", False) if on_left else (width, "end", False)


def centred(line: Measure, width: float) -> LabelPlacement:
    """Centre a label on its line in the top row, holding it inside the canvas.

    A ``Drawing`` does not clip, so near an edge the label is anchored to that edge.

    :param line: The measure being labelled.
    :param width: Width of the canvas.
    :return: The placement in the top row.
    """
    if line.x - line.width / 2 < 0:
        return LabelPlacement(0.0, "start", 0)
    if line.x + line.width / 2 > width:
        return LabelPlacement(width, "end", 0)
    return LabelPlacement(line.x, "middle", 0)

"""Place the labels of the mean, the median and the best compromise on a chart.

The charts name each measure beside its own line, so the labels must stay apart however
close the lines are. The best compromise takes the top row, centred on its line. The mean
and the median share the row below, each on its own side of the pair, and take separate
rows only when an edge of the canvas pushes them into each other.

``frontend/src/components/visualizations/measure-labels.ts`` holds the same rule for the page.
"""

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
    rows = [1, 1]
    left_place = LabelPlacement(left_x, left_anchor, 1)
    right_place = LabelPlacement(right_x, right_anchor, 1)
    left_start = left_place.left_edge(left.width)
    right_start = right_place.left_edge(right.width)
    if (
        left_start < right_start + right.width + LABEL_GAP
        and right_start < left_start + left.width + LABEL_GAP
    ):
        rows = [2, 1] if right_switched and not left_switched else [1, 2]
    placed = (replace(left_place, row=rows[0]), replace(right_place, row=rows[1]))
    mean_place, median_place = placed if mean_first else placed[::-1]
    return MeasureLayout(mean_place, median_place, centred(best, width), max(rows) + 1)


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

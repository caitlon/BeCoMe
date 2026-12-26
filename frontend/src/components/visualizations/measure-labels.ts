/**
 * Where the names of the mean, the median and the best compromise stand beside their lines.
 *
 * The best compromise lies exactly between the other two, so when the experts agree all three lines are one.
 * It has the top row to itself. Of the mean and the median, the smaller one is named on the left of its line
 * and the larger one on the right, so the two names cannot meet however close the lines are.
 * `api/services/export/measure_labels.py` holds the same rule for the exported report.
 */

export const MEASURES = ["mean", "median", "best"] as const;
export type Measure = (typeof MEASURES)[number];

/** How the three measures are drawn in every chart. The dash tells them apart where the colour cannot. */
export const MEASURE_STROKES: Record<Measure, { stroke: string; strokeWidth: number; strokeDasharray?: string }> = {
  mean: { stroke: "hsl(var(--chart-mean))", strokeWidth: 2, strokeDasharray: "7 3" },
  median: { stroke: "hsl(var(--chart-median))", strokeWidth: 2, strokeDasharray: "2 3" },
  best: { stroke: "hsl(var(--primary))", strokeWidth: 2.5 },
};

export interface MeasureMark {
  x: number;
  text: string;
}

export interface PlacedLabel {
  x: number;
  anchor: "start" | "middle" | "end";
  row: number;
}

export const LABEL_SIZE = 12;
/** More than the height of a name, so that a line behind the name below still shows on its way up to its own. */
export const LABEL_ROW = 20;
const GAP = 6;
/** A little wider than the average character of the interface font, digits included. */
const CHARACTER = 0.6 * LABEL_SIZE;

export const textWidth = (text: string) => text.length * CHARACTER;

interface Side {
  left: number;
  right: number;
  x: number;
  anchor: "start" | "end";
  switched: boolean;
}

function placeBeside({ x, text }: MeasureMark, preferred: "start" | "end", width: number): Side {
  const size = textWidth(text);
  const sides = {
    start: { left: x + GAP, right: x + GAP + size, x: x + GAP, anchor: "start" as const },
    end: { left: x - GAP - size, right: x - GAP, x: x - GAP, anchor: "end" as const },
  };
  const other = preferred === "start" ? "end" : "start";
  const fits = (side: { left: number; right: number }) => side.left >= 0 && side.right <= width;
  if (fits(sides[preferred])) return { ...sides[preferred], switched: false };
  if (fits(sides[other])) return { ...sides[other], switched: true };
  const left = Math.max(0, Math.min(sides[preferred].left, width - size));
  return { left, right: left + size, x: left, anchor: "start", switched: true };
}

/** Place the three names in a drawing of the given width. `rows` is how many rows they take. */
export function placeMeasureLabels(
  marks: Record<Measure, MeasureMark>,
  width: number,
): { labels: Record<Measure, PlacedLabel>; rows: number } {
  const half = textWidth(marks.best.text) / 2;
  const best: PlacedLabel = {
    x: Math.max(half, Math.min(marks.best.x, width - half)),
    anchor: "middle",
    row: 0,
  };

  const [low, high] = marks.mean.x <= marks.median.x ? (["mean", "median"] as const) : (["median", "mean"] as const);
  const lower = placeBeside(marks[low], "end", width);
  const upper = placeBeside(marks[high], "start", width);
  const meet = lower.right + GAP > upper.left && upper.right + GAP > lower.left;
  // The name that changed sides reaches over the other line, which then has to end below it
  const upperFirst = meet && upper.switched && !lower.switched;
  const secondRow = meet ? 2 : 1;

  const placed = {
    [low]: { x: lower.x, anchor: lower.anchor, row: upperFirst ? secondRow : 1 },
    [high]: { x: upper.x, anchor: upper.anchor, row: upperFirst ? 1 : secondRow },
  } as Record<"mean" | "median", PlacedLabel>;
  return { labels: { ...placed, best }, rows: secondRow + 1 };
}

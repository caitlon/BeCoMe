/**
 * Where the names of the mean, the median and the best compromise stand beside their lines.
 *
 * The best compromise lies exactly between the other two, so when the experts agree all three lines are one.
 * It has the top row to itself. Of the mean and the median, the smaller one is named on the left of its line
 * and the larger one on the right, so the two names cannot meet however close the lines are. When a name that an
 * edge sent to the other side would cover the line of the best compromise, the three stand as stairs on that
 * side if the drawing has room, the compromise in the middle row. A lower step takes the other side of its line,
 * or moves back into the drawing, when its own side will not hold it, and a name centred over its line has the
 * line begin under it.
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
/**
 * Widths of the characters of the names and of % in Inter, in em and rounded up, at the heavier weight of the best
 * compromise. Chromium on Linux draws each character in whole pixels, so there a name can be up to 3 px wider.
 * `e2e/chart-names.spec.ts` compares the names with what the browsers draw.
 */
const WIDTHS: Readonly<Record<string, number>> = {
  " ": 0.29, ".": 0.31, "±": 0.67, "-": 0.47, "%": 1,
  "0": 0.65, "1": 0.42, "2": 0.62, "3": 0.63, "4": 0.66, "5": 0.61, "6": 0.63, "7": 0.58, "8": 0.63, "9": 0.63,
  B: 0.66, C: 0.74, M: 0.92, N: 0.76, P: 0.65,
  a: 0.57, á: 0.57, d: 0.62, e: 0.59, ě: 0.59, i: 0.26, í: 0.26, j: 0.26, l: 0.26, m: 0.89, n: 0.61, o: 0.61, p: 0.62, r: 0.39,
  s: 0.54, š: 0.54, t: 0.34, ů: 0.61,
};
const OTHER_WIDTH = 0.7;

export const textWidth = (text: string) =>
  LABEL_SIZE * [...text].reduce((sum, character) => sum + (WIDTHS[character] ?? OTHER_WIDTH), 0);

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

/**
 * The names one under another in the given order, the first on the given side of its line. Each one below tries
 * that side, then the other, then moves back into the drawing as far as it needs to. Nothing if a name has no
 * such place clear of the lines that go higher.
 */
function stairs(
  marks: Record<Measure, MeasureMark>,
  order: readonly Measure[],
  anchor: "start" | "end",
  width: number,
): Record<Measure, PlacedLabel> | null {
  const labels = {} as Record<Measure, PlacedLabel>;
  for (const [row, measure] of order.entries()) {
    const { x, text } = marks[measure];
    const size = textWidth(text);
    const sides = anchor === "start" ? [x + GAP, x - GAP - size] : [x - GAP - size, x + GAP];
    // The first name stands on the side of the stairs or nowhere
    const lefts = sides.slice(0, row === 0 ? 1 : 2).filter((left) => left >= 0 && left + size <= width);
    if (row > 0 && size <= width) lefts.push(Math.max(0, Math.min(sides[0], width - size)));
    const left = lefts.find((start) =>
      order.slice(0, row).every((higher) => marks[higher].x < start || marks[higher].x > start + size),
    );
    if (left === undefined) return null;
    if (left > x) labels[measure] = { x: left, anchor: "start", row };
    else if (left + size < x) labels[measure] = { x: left + size, anchor: "end", row };
    else labels[measure] = { x: left + size / 2, anchor: "middle", row };
  }
  return labels;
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
  const coversBest = (side: Side) => side.switched && marks.best.x >= side.left && marks.best.x <= side.right;
  const stepped =
    (coversBest(lower) && stairs(marks, [low, "best", high], "start", width)) ||
    (coversBest(upper) && stairs(marks, [high, "best", low], "end", width));
  if (stepped) return { labels: stepped, rows: MEASURES.length };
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

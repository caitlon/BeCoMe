/**
 * Shared SVG coordinate math for rendering fuzzy triangle numbers.
 *
 * The opinion-form preview, the onboarding preview and the result charts map a
 * value on a scale to an x-coordinate inside an SVG viewBox, and most of them
 * draw a triangle polygon from a (lower, peak, upper) triple. This module
 * centralizes that math so the call sites stay in sync.
 */

export interface TriangleScale {
  scaleMin: number;
  scaleMax: number;
  x0: number;
  width: number;
}

/** The scale of a result chart drawn at the given width, with a margin of a tenth of it on each side. */
export function resultChartScale(project: { scale_min: number; scale_max: number }, width: number): TriangleScale {
  return { scaleMin: project.scale_min, scaleMax: project.scale_max, x0: width * 0.1, width: width * 0.8 };
}

/**
 * Maps a value on the project's scale to an x-coordinate within the SVG viewBox.
 *
 * :param value: The scale value to map (e.g. a lower/peak/upper bound).
 * :param scale: The scale range and target coordinate span.
 * :return: The x-coordinate, where `scaleMin` maps to `x0` and `scaleMax` maps to `x0 + width`.
 */
export function scaleToX(value: number, scale: TriangleScale): number {
  const { scaleMin, scaleMax, x0, width } = scale;
  return x0 + ((value - scaleMin) / (scaleMax - scaleMin)) * width;
}

/**
 * Builds the SVG polygon `points` string for a fuzzy triangle number.
 *
 * :param lower: The triangle's lower bound (left base vertex).
 * :param peak: The triangle's peak value (apex vertex).
 * :param upper: The triangle's upper bound (right base vertex).
 * :param baseY: The y-coordinate shared by the lower and upper vertices.
 * :param peakY: The y-coordinate of the peak vertex.
 * :param scale: The scale range and target coordinate span used to map each value to x.
 * :return: A polygon points string of the form "x1,y1 x2,y2 x3,y3".
 */
export function trianglePoints(
  lower: number,
  peak: number,
  upper: number,
  baseY: number,
  peakY: number,
  scale: TriangleScale,
): string {
  return `${scaleToX(lower, scale)},${baseY} ${scaleToX(peak, scale)},${peakY} ${scaleToX(upper, scale)},${baseY}`;
}

/** The left and the right edge a text has to stay between. */
type Bounds = readonly [number, number];

/** A little wider than the digits of a number in the interface font, bold ones included. */
export const numberWidth = (value: number, fontSize: number) => String(value).length * 0.7 * fontSize;

/** The centre of a text of the given width that is meant to stand at `x` and stay within `bounds`. */
export function centreWithin(x: number, width: number, [left, right]: Bounds): number {
  return Math.min(Math.max(x, left + width / 2), right - width / 2);
}

/**
 * Where the numbers under the two feet of a triangle are centred: each under its foot, pushed apart
 * where they would meet, and both within `bounds`. When the two and the gap are wider than the
 * bounds, the lower one leaves on the left.
 */
export function placeFootLabels(
  [lowerX, upperX]: readonly [number, number],
  [lowerWidth, upperWidth]: readonly [number, number],
  bounds: Bounds,
  gap: number,
): [number, number] {
  const lower = centreWithin(lowerX, lowerWidth, bounds);
  const upper = centreWithin(upperX, upperWidth, bounds);
  const apart = (lowerWidth + upperWidth) / 2 + gap;
  if (upper - lower >= apart) return [lower, upper];
  const [left, right] = bounds;
  const first = Math.min(
    Math.max((lower + upper - apart) / 2, left + lowerWidth / 2),
    right - upperWidth / 2 - apart,
  );
  return [first, first + apart];
}

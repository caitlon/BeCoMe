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

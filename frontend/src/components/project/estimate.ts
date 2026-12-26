export const ESTIMATE_FIELDS = ["lower", "peak", "upper"] as const;
export type EstimateField = (typeof ESTIMATE_FIELDS)[number];
export type EstimateFault = "abovePeak" | "belowPeak" | "offScale";

/**
 * What is wrong with the three numbers of an estimate, the first fault of each field. A field with
 * no number is NaN: it is then neither off the scale nor out of order.
 */
export function judgeEstimate(
  numbers: Readonly<Record<EstimateField, number>>,
  scaleMin: number,
  scaleMax: number,
): Partial<Record<EstimateField, EstimateFault>> {
  const { lower, peak, upper } = numbers;
  const isOffScale = (value: number) => value < scaleMin || value > scaleMax;
  const faults: Partial<Record<EstimateField, EstimateFault>> = {};
  for (const name of ESTIMATE_FIELDS) {
    if (isOffScale(numbers[name])) faults[name] = "offScale";
  }
  // Nothing is said of the order against a peak off the scale: no bound could be put right.
  // The order comes after the scale, so that a field shows the order first.
  if (!isOffScale(peak)) {
    if (lower > peak) faults.lower = "abovePeak";
    if (peak > upper) faults.upper = "belowPeak";
  }
  return faults;
}

import { describe, it, expect } from 'vitest';
import {
  MEASURES,
  placeMeasureLabels,
  textWidth,
  type Measure,
  type MeasureMark,
  type PlacedLabel,
} from '@/components/visualizations/measure-labels';

/** Where a name starts and ends, from its anchor. */
const extent = ({ x, anchor }: PlacedLabel, text: string) => {
  const size = textWidth(text);
  const left = x - { start: 0, middle: size / 2, end: size }[anchor];
  return [left, left + size];
};

const EN = ['Mean 30.00', 'Median 60.00', 'Best 45.00 ± 2.50'];
const CS = ['Průměr 45.00', 'Medián 46.00', 'Nejlepší 45.50 ± 0.50'];
const LONG = ['Mean 1000000.00', 'Median 1000000.00', 'Best 1000000.00'];
// Values of 11.50 and 22.45, and of 77.55 and 88.50, where a chart 294 wide puts them on a scale of 0 to 100
const NEAR_START = ['Mean 22.45', 'Median 11.50', 'Best 16.98'];
const NEAR_END = ['Mean 88.50', 'Median 77.55', 'Best 83.02'];

/** What is wrong with the names of one drawing: over a line that goes higher or runs through, meeting, or outside. */
const faults = (marks: Record<Measure, MeasureMark>, width: number) => {
  const { labels } = placeMeasureLabels(marks, width);
  const found: string[] = [];
  for (const measure of MEASURES) {
    const { row } = labels[measure];
    const [left, right] = extent(labels[measure], marks[measure].text);
    if (left < -0.01 || right > width + 0.01) found.push(`${measure} leaves the drawing`);
    // A line begins under a name that is centred, and level with the top of any other
    const own = marks[measure].x;
    if (labels[measure].anchor !== 'middle' && own >= left && own <= right) {
      found.push(`${measure} lies over its own line`);
    }
    for (const other of MEASURES.filter((name) => name !== measure)) {
      const x = marks[other].x;
      if (labels[other].row < row && x >= left && x <= right) found.push(`${measure} lies over the line of ${other}`);
      const [from, to] = extent(labels[other], marks[other].text);
      if (labels[other].row === row && left < to && from < right) found.push(`${measure} meets ${other}`);
    }
  }
  return found;
};

describe('placeMeasureLabels', () => {
  it('keeps every name clear of the lines that go higher, wherever the mean and the median stand', () => {
    const languages = [
      { mean: 'Mean', median: 'Median', best: 'Best' },
      { mean: 'Průměr', median: 'Medián', best: 'Nejlepší' },
    ];
    const found: string[] = [];

    for (const names of languages) {
      for (const hasError of [false, true]) {
        // The drawing is 222 px wide in a window of 320
        for (const width of [220, 222, ...Array.from({ length: 48 }, (_, step) => 230 + 10 * step)]) {
          // The inset of a result chart, on a scale of 0 to 100
          const toX = (value: number) => width * (0.1 + 0.008 * value);
          for (let mean = 0; mean <= 100; mean += 2) {
            for (let median = 0; median <= 100; median += 2) {
              const best = (mean + median) / 2;
              const error = hasError ? ` ± ${(Math.abs(mean - median) / 2).toFixed(2)}` : '';
              const marks = {
                mean: { x: toX(mean), text: `${names.mean} ${mean.toFixed(2)}` },
                median: { x: toX(median), text: `${names.median} ${median.toFixed(2)}` },
                best: { x: toX(best), text: `${names.best} ${best.toFixed(2)}${error}` },
              };
              for (const fault of faults(marks, width)) {
                found.push(`${width}px, ${marks.median.text}, ${marks.best.text}, ${marks.mean.text}: ${fault}`);
              }
            }
          }
        }
      }
    }

    expect(found).toEqual([]);
  });

  // [anchor, row] of the mean and of the median, and of the compromise where the names stand as stairs
  it.each([
    { name: 'far apart', at: [80, 300], width: 400, texts: EN, mean: ['end', 1], median: ['start', 1] },
    { name: 'equal', at: [200, 200], width: 400, texts: EN, mean: ['end', 1], median: ['start', 1] },
    { name: 'differing by a hair', at: [200, 200.4], width: 400, texts: EN, mean: ['end', 1], median: ['start', 1] },
    { name: 'median smaller than mean', at: [250, 150], width: 400, texts: EN, mean: ['start', 1], median: ['end', 1] },
    { name: 'both at the start', at: [10, 14], width: 400, texts: EN, mean: ['start', 1], median: ['start', 2] },
    { name: 'both at the end', at: [386, 390], width: 400, texts: EN, mean: ['end', 2], median: ['end', 1] },
    { name: 'one at each end', at: [10, 390], width: 400, texts: EN, mean: ['start', 1], median: ['end', 1] },
    { name: 'long Czech words', at: [170, 190], width: 358, texts: CS, mean: ['end', 1], median: ['start', 1] },
    { name: 'long numbers', at: [150, 200], width: 300, texts: LONG, mean: ['end', 2], median: ['end', 0], best: ['end', 1] },
    { name: 'near the start', at: [82.2, 56.4], width: 294, texts: NEAR_START, mean: ['start', 2], median: ['start', 0], best: ['start', 1] },
    { name: 'near the end', at: [237.6, 211.8], width: 294, texts: NEAR_END, mean: ['end', 0], median: ['end', 2], best: ['end', 1] },
    { name: 'a lower name on the other side of its line', at: [20, 164], width: 200, texts: ['Mean 0.00', 'Median 9.00', 'Best 4.50 ± 4.50'], mean: ['start', 2], median: ['end', 0], best: ['middle', 1] },
    { name: 'no room for a name on either side', at: [70, 70], width: 140, texts: LONG, mean: ['start', 1], median: ['start', 2] },
  ])('keeps the names inside the drawing and apart: $name', ({ at, width, texts, mean, median, best = ['middle', 0] }) => {
    const [meanText, medianText, bestText] = texts;

    const { labels, rows } = placeMeasureLabels(
      {
        mean: { x: at[0], text: meanText },
        median: { x: at[1], text: medianText },
        best: { x: (at[0] + at[1]) / 2, text: bestText },
      },
      width,
    );

    expect([labels.mean.anchor, labels.mean.row]).toEqual(mean);
    expect([labels.median.anchor, labels.median.row]).toEqual(median);
    expect([labels.best.anchor, labels.best.row]).toEqual(best);
    expect(rows).toBe(Math.max(labels.mean.row, labels.median.row) + 1);
    if (best[0] !== 'middle') {
      // Each step stands beside its own line
      const xs = [at[0], at[1], (at[0] + at[1]) / 2];
      const gap = best[0] === 'start' ? 6 : -6;
      [labels.mean, labels.median, labels.best].forEach((label, index) => expect(label.x).toBeCloseTo(xs[index] + gap));
    }
    for (const [label, text] of [[labels.mean, meanText], [labels.median, medianText], [labels.best, bestText]] as const) {
      const [left, right] = extent(label, text);
      expect(left).toBeGreaterThanOrEqual(0);
      expect(right).toBeLessThanOrEqual(width);
    }
    if (labels.mean.row === labels.median.row) {
      const [one, other] = [extent(labels.mean, meanText), extent(labels.median, medianText)].sort((a, b) => a[0] - b[0]);
      expect(one[1]).toBeLessThan(other[0]);
    }
  });
});

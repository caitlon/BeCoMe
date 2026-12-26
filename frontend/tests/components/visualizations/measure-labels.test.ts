import { describe, it, expect } from 'vitest';
import { placeMeasureLabels, textWidth, type PlacedLabel } from '@/components/visualizations/measure-labels';

/** Where a name starts and ends, from its anchor. */
const extent = ({ x, anchor }: PlacedLabel, text: string) => {
  const size = textWidth(text);
  const left = x - { start: 0, middle: size / 2, end: size }[anchor];
  return [left, left + size];
};

const EN = ['Mean 30.00', 'Median 60.00', 'Best 45.00 ± 2.50'];
const CS = ['Průměr 45.00', 'Medián 46.00', 'Nejlepší 45.50 ± 0.50'];
const LONG = ['Mean 1000000.00', 'Median 1000000.00', 'Best 1000000.00'];

describe('placeMeasureLabels', () => {
  // [anchor, row] of the mean and of the median
  it.each([
    { name: 'far apart', at: [80, 300], width: 400, texts: EN, mean: ['end', 1], median: ['start', 1] },
    { name: 'equal', at: [200, 200], width: 400, texts: EN, mean: ['end', 1], median: ['start', 1] },
    { name: 'differing by a hair', at: [200, 200.4], width: 400, texts: EN, mean: ['end', 1], median: ['start', 1] },
    { name: 'median smaller than mean', at: [250, 150], width: 400, texts: EN, mean: ['start', 1], median: ['end', 1] },
    { name: 'both at the start', at: [10, 14], width: 400, texts: EN, mean: ['start', 1], median: ['start', 2] },
    { name: 'both at the end', at: [386, 390], width: 400, texts: EN, mean: ['end', 2], median: ['end', 1] },
    { name: 'one at each end', at: [10, 390], width: 400, texts: EN, mean: ['start', 1], median: ['end', 1] },
    { name: 'long Czech words', at: [170, 190], width: 358, texts: CS, mean: ['end', 1], median: ['start', 1] },
    { name: 'long numbers', at: [150, 200], width: 300, texts: LONG, mean: ['end', 2], median: ['end', 1] },
    { name: 'no room for a name on either side', at: [70, 70], width: 140, texts: LONG, mean: ['start', 1], median: ['start', 2] },
  ])('keeps the names inside the drawing and apart: $name', ({ at, width, texts, mean, median }) => {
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
    expect([labels.best.anchor, labels.best.row]).toEqual(['middle', 0]);
    expect(rows).toBe(Math.max(labels.mean.row, labels.median.row) + 1);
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

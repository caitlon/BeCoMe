import { describe, it, expect } from 'vitest';
import { render, screen } from '@tests/utils';
import { placeMeasureLabels } from '@/components/visualizations/measure-labels';
import { MeasureLines } from '@/components/visualizations/MeasureLines';

describe('MeasureLines', () => {
  it('begins a line under the name that stands centred over it', () => {
    // A mean of 0, a median of 68 and their middle on a scale of 0 to 100, in a chart 238 wide
    const marks = {
      mean: { x: 23.8, text: 'Mean 0.00' },
      median: { x: 153.3, text: 'Median 68.00' },
      best: { x: 88.55, text: 'Best 34.00' },
    };
    const { labels } = placeMeasureLabels(marks, 238);

    render(
      <svg>
        <MeasureLines marks={marks} labels={labels} bottom={{ mean: 80, median: 80, best: 80 }} />
      </svg>,
    );

    const name = screen.getByTestId('median-label');
    expect(name).toHaveAttribute('text-anchor', 'middle');
    expect(Number(screen.getByTestId('median-line').getAttribute('y1'))).toBeGreaterThan(Number(name.getAttribute('y')));
  });
});

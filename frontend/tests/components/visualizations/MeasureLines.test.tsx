import { describe, it, expect } from 'vitest';
import { render, screen } from '@tests/utils';
import { MeasureLines } from '@/components/visualizations/MeasureLines';

describe('MeasureLines', () => {
  it('begins a line under the name that stands centred over it', () => {
    const marks = {
      mean: { x: 24, text: 'Mean 0.00' },
      median: { x: 153, text: 'Median 68.00' },
      best: { x: 88, text: 'Best 34.00' },
    };
    const labels = {
      mean: { x: 30, anchor: 'start', row: 0 },
      best: { x: 94, anchor: 'start', row: 1 },
      median: { x: 190, anchor: 'middle', row: 2 },
    } as const;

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

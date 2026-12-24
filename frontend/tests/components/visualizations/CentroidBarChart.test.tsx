import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import React from 'react';
import { screen, within } from '@testing-library/react';
import { render } from '@tests/utils';
import { CentroidBarChart } from '@/components/visualizations/CentroidBarChart';
import { createOpinion, createCalculationResult, resetProjectCounters } from '@tests/factories/project';

const tooltipFlag = vi.hoisted(() => ({
  renderContent: false,
  tooltipPayload: null as Array<{ payload: Record<string, unknown> }> | null,
}));

// Mock recharts to avoid SVG rendering in happy-dom
vi.mock('recharts', async (importOriginal) => {
  const actual = await importOriginal<typeof import('recharts')>();
  return {
    ...actual,
    ResponsiveContainer: ({ children }: { children: React.ReactNode }) => (
      <div data-testid="responsive-container">{children}</div>
    ),
    ScatterChart: ({ children, ...props }: React.PropsWithChildren<Record<string, unknown>>) => (
      <div data-testid="scatter-chart" data-accessibility-layer={props.accessibilityLayer}>
        {children}
      </div>
    ),
    Scatter: (props: Record<string, unknown>) => (
      <div data-testid="scatter" data-animation-active={String(props.isAnimationActive)} />
    ),
    XAxis: ({ domain, ticks, tick, label, height }: Record<string, unknown>) => (
      <div
        data-testid="x-axis"
        data-domain={JSON.stringify(domain)}
        data-ticks={JSON.stringify(ticks)}
        data-tick-fill={(tick as { fill: string }).fill}
        data-label={(label as { value: string } | undefined)?.value}
        data-label-offset={(label as { offset: number } | undefined)?.offset}
        data-height={String(height)}
      />
    ),
    YAxis: () => <div data-testid="y-axis" />,
    ReferenceLine: ({ x, stroke }: { x?: number; stroke?: string }) => (
      <div data-testid="reference-line" data-x={x} data-stroke={stroke} />
    ),
    Tooltip: ({ content }: { content?: React.ReactElement<Record<string, unknown>> }) => {
      if (!tooltipFlag.renderContent || !content) return null;
      return (
        <div data-testid="tooltip-wrapper">
          {React.cloneElement(content, {
            active: true,
            payload: tooltipFlag.tooltipPayload,
          })}
        </div>
      );
    },
  };
});

const opinions = [
  createOpinion({ user_first_name: 'Anna', user_last_name: 'Lee', centroid: 60, lower_bound: 40, peak: 60, upper_bound: 80 }),
  createOpinion({ user_first_name: 'Bob', user_last_name: 'Smith', centroid: 30, lower_bound: 10, peak: 30, upper_bound: 50 }),
  createOpinion({ user_first_name: 'Clara', user_last_name: null, centroid: 45, lower_bound: 25, peak: 45, upper_bound: 65 }),
];

const result = createCalculationResult();

let originalMatchMedia: typeof globalThis.matchMedia;

beforeEach(() => {
  resetProjectCounters();
  originalMatchMedia = globalThis.matchMedia;
  tooltipFlag.renderContent = false;
  tooltipFlag.tooltipPayload = null;
});

afterEach(() => {
  Object.defineProperty(globalThis, 'matchMedia', {
    writable: true,
    value: originalMatchMedia,
  });
});

describe('CentroidBarChart', () => {
  it('renders as a figure with aria-label', () => {
    render(<CentroidBarChart opinions={opinions} result={result} scaleMin={0} scaleMax={100} />);

    const figure = screen.getByRole('figure');
    expect(figure).toHaveAttribute('aria-label');
  });

  it('has sr-only summary with expert count and centroid range', () => {
    const { container } = render(<CentroidBarChart opinions={opinions} result={result} scaleMin={0} scaleMax={100} />);

    const srOnly = container.querySelector('.sr-only');
    expect(srOnly).toBeInTheDocument();
    expect(srOnly?.textContent).toContain('3');
    expect(srOnly?.textContent).toContain('30');
    expect(srOnly?.textContent).toContain('60');
  });

  it('renders three reference lines for aggregates', () => {
    render(<CentroidBarChart opinions={opinions} result={result} scaleMin={0} scaleMax={100} />);

    const referenceLines = screen.getAllByTestId('reference-line');
    expect(referenceLines).toHaveLength(3);

    referenceLines.forEach((line) => {
      expect(line).toHaveAttribute('data-x');
    });
  });

  it('renders legend with aria-hidden and aggregate values', () => {
    const { container } = render(<CentroidBarChart opinions={opinions} result={result} scaleMin={0} scaleMax={100} />);

    const figure = container.querySelector('figure');
    const legend = figure?.querySelector('[aria-hidden="true"]');
    expect(legend).toBeInTheDocument();
    expect(legend?.textContent).toContain('Mean');
    expect(legend?.textContent).toContain('Median');
    expect(legend?.textContent).toContain('Centroid');
    expect(legend?.textContent).toContain(result.arithmetic_mean.centroid.toFixed(1));
  });

  it('defines the four series colours in one style rule', () => {
    const { container } = render(<CentroidBarChart opinions={opinions} result={result} scaleMin={0} scaleMax={100} />);

    const css = container.querySelector('style')?.textContent ?? '';
    expect(css.match(/\{/g)).toHaveLength(1);
    const selector = css.slice(0, css.indexOf('{')).trim();
    expect(container.querySelector('[data-chart]')?.matches(selector)).toBe(true);
    expect(css).toContain('--color-centroid: hsl(var(--primary));');
    expect(css).toContain('--color-mean: hsl(var(--chart-mean));');
    expect(css).toContain('--color-median: hsl(var(--chart-median));');
    expect(css).toContain('--color-compromise: hsl(var(--primary));');
  });

  it('enables accessibilityLayer on ScatterChart', () => {
    render(<CentroidBarChart opinions={opinions} result={result} scaleMin={0} scaleMax={100} />);

    const scatterChart = screen.getByTestId('scatter-chart');
    expect(scatterChart).toHaveAttribute('data-accessibility-layer', 'true');
  });

  it('disables animation when prefers-reduced-motion is set', () => {
    Object.defineProperty(globalThis, 'matchMedia', {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: query === '(prefers-reduced-motion: reduce)',
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });

    render(<CentroidBarChart opinions={opinions} result={result} scaleMin={0} scaleMax={100} />);

    const scatter = screen.getByTestId('scatter');
    expect(scatter).toHaveAttribute('data-animation-active', 'false');
  });

  it('enables animation when matchMedia is not available', () => {
    Object.defineProperty(globalThis, 'matchMedia', {
      writable: true,
      value: undefined,
    });

    render(<CentroidBarChart opinions={opinions} result={result} scaleMin={0} scaleMax={100} />);

    const scatter = screen.getByTestId('scatter');
    expect(scatter).toHaveAttribute('data-animation-active', 'true');
  });
});

describe('CentroidBarChart - axis', () => {
  const axisFor = (centroids: number[], scaleMin: number, scaleMax: number, scaleUnit?: string) => {
    render(
      <CentroidBarChart
        opinions={centroids.map((centroid) => createOpinion({ centroid }))}
        result={result}
        scaleMin={scaleMin}
        scaleMax={scaleMax}
        scaleUnit={scaleUnit}
      />,
    );
    const axis = screen.getByTestId('x-axis');
    return {
      ticks: JSON.parse(axis.dataset.ticks!) as number[],
      domain: JSON.parse(axis.dataset.domain!) as number[],
      label: axis.dataset.label,
      height: Number(axis.dataset.height),
    };
  };

  it.each([
    { name: 'near the lower end', centroids: [7.33, 75.67], scale: [0, 100], ticks: [0, 25, 50, 75, 100] },
    { name: 'in the middle', centroids: [30, 45, 60], scale: [0, 100], ticks: [20, 40, 60, 80] },
    { name: 'on a scale that starts between round values', centroids: [1.2, 8], scale: [1, 9], ticks: [1, 2.5, 5, 7.5, 9] },
    { name: 'when the centroids are almost equal', centroids: [33.31, 33.34], scale: [0, 100], ticks: [33.3, 33.32, 33.34, 33.36] },
    { name: 'on a scale narrower than the padding', centroids: [0.5], scale: [0, 1], ticks: [0, 0.25, 0.5, 0.75, 1] },
    { name: 'on a scale below zero', centroids: [-48, -2], scale: [-50, 0], ticks: [-50, -40, -20, 0] },
    { name: 'at the upper end of a scale below zero', centroids: [-10, -2], scale: [-50, 0], ticks: [-15, -10, -5, 0] },
    { name: 'above the scale, from an older opinion', centroids: [120, 130], scale: [0, 100], ticks: [115, 120, 125, 130] },
  ])('has round ticks that stay on the scale: $name', ({ centroids, scale, ticks }) => {
    const axis = axisFor(centroids, scale[0], scale[1]);

    expect(axis.ticks).toEqual(ticks);
    expect(axis.domain).toEqual([ticks[0], ticks[ticks.length - 1]]);
  });

  it('takes the colour of its numbers from the theme', () => {
    axisFor([30, 60], 0, 100);

    expect(screen.getByTestId('x-axis')).toHaveAttribute('data-tick-fill', 'hsl(var(--muted-foreground))');
  });

  it('makes room for the unit under the ticks', () => {
    const { label, height } = axisFor([30, 60], 0, 100, 'CZK billion');

    expect(label).toBe('CZK billion');
    expect(height).toBe(40);
    // Below 4 the tails of letters such as "p" fall outside the drawing
    expect(Number(screen.getByTestId('x-axis').dataset.labelOffset)).toBeGreaterThanOrEqual(4);
  });

  it('keeps the plain height when the scale has no unit', () => {
    const { label, height } = axisFor([30, 60], 0, 100, '');

    expect(label).toBeUndefined();
    expect(height).toBe(30);
  });
});

describe('CentroidBarChart - edge cases', () => {
  it('handles empty opinions array', () => {
    render(<CentroidBarChart opinions={[]} result={result} scaleMin={0} scaleMax={100} />);

    const figure = screen.getByRole('figure');
    expect(figure).toBeInTheDocument();

    const srOnly = figure.querySelector('.sr-only');
    expect(srOnly?.textContent).toContain('0');
  });

  it('handles equal centroids with padding fallback', () => {
    const sameOpinions = [
      createOpinion({ centroid: 50, lower_bound: 40, peak: 50, upper_bound: 60 }),
      createOpinion({ centroid: 50, lower_bound: 45, peak: 50, upper_bound: 55 }),
    ];

    render(<CentroidBarChart opinions={sameOpinions} result={result} scaleMin={0} scaleMax={100} />);

    const figure = screen.getByRole('figure');
    expect(figure).toBeInTheDocument();
  });

  it('trims full name when last name is null', () => {
    tooltipFlag.renderContent = true;
    tooltipFlag.tooltipPayload = [{
      payload: { x: 50, y: 1, centroid: 50, lower: 40, peak: 50, upper: 60, fullName: 'Solo', position: 'Expert' },
    }];
    const opWithNullLast = [
      createOpinion({ user_first_name: 'Solo', user_last_name: null, centroid: 50 }),
    ];

    render(<CentroidBarChart opinions={opWithNullLast} result={result} scaleMin={0} scaleMax={100} />);

    const tooltip = screen.getByRole('tooltip');
    expect(tooltip.textContent).toContain('Solo');
  });
});

describe('CentroidBarChart - CustomTooltip', () => {
  beforeEach(() => {
    tooltipFlag.renderContent = true;
  });

  it('renders tooltip with expert name and fuzzy values', () => {
    tooltipFlag.tooltipPayload = [{
      payload: { x: 45, y: 1, centroid: 45, lower: 25, peak: 45, upper: 65, fullName: 'Clara', position: 'Expert' },
    }];

    render(<CentroidBarChart opinions={opinions} result={result} scaleMin={0} scaleMax={100} />);

    const tooltip = screen.getByRole('tooltip');
    expect(tooltip).toBeInTheDocument();
    expect(tooltip.textContent).toContain('Clara');
    expect(tooltip.textContent).toContain('45.00');
  });

  it('renders tooltip with position when position is present', () => {
    tooltipFlag.tooltipPayload = [{
      payload: { x: 50, y: 1, centroid: 50, lower: 40, peak: 50, upper: 60, fullName: 'Jane Doe', position: 'Senior Analyst' },
    }];

    render(<CentroidBarChart opinions={opinions} result={result} scaleMin={0} scaleMax={100} />);

    const tooltip = screen.getByRole('tooltip');
    expect(tooltip.textContent).toContain('Senior Analyst');
  });

  it('omits position when position is empty string', () => {
    tooltipFlag.tooltipPayload = [{
      payload: { x: 50, y: 1, centroid: 50, lower: 40, peak: 50, upper: 60, fullName: 'Jane', position: '' },
    }];

    render(<CentroidBarChart opinions={opinions} result={result} scaleMin={0} scaleMax={100} />);

    const tooltip = screen.getByRole('tooltip');
    expect(tooltip.textContent).toContain('Jane');
    // When position is empty, no position text is rendered between name and fuzzy values
    expect(within(tooltip).queryByText('Expert')).toBeNull();
    expect(within(tooltip).queryByText('Senior Analyst')).toBeNull();
  });

  it('returns null when payload is empty', () => {
    tooltipFlag.tooltipPayload = [];

    render(<CentroidBarChart opinions={opinions} result={result} scaleMin={0} scaleMax={100} />);

    const tooltipWrapper = screen.getByTestId('tooltip-wrapper');
    expect(tooltipWrapper.querySelector('[role="tooltip"]')).toBeNull();
  });
});

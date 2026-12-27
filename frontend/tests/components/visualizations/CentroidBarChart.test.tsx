import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '@tests/utils';
import { CentroidBarChart } from '@/components/visualizations/CentroidBarChart';
import { createOpinion, createCalculationResult, resetProjectCounters } from '@tests/factories/project';
import type { Opinion } from '@/types/api';

const opinions = [
  createOpinion({ user_first_name: 'Anna', user_last_name: 'Lee', centroid: 60, lower_bound: 40, peak: 60, upper_bound: 80 }),
  createOpinion({ user_first_name: 'Bob', user_last_name: 'Smith', position: '', centroid: 30, lower_bound: 10, peak: 30, upper_bound: 50 }),
  createOpinion({ user_first_name: 'Clara', user_last_name: null, centroid: 45, lower_bound: 25, peak: 45, upper_bound: 65 }),
];

const result = createCalculationResult();

const chart = (shown: Opinion[] = opinions, scale = [0, 100], unit?: string) => (
  <CentroidBarChart opinions={shown} result={result} scaleMin={scale[0]} scaleMax={scale[1]} scaleUnit={unit} />
);

/** The opinions in the order they are drawn: Bob, Clara, Anna. */
const dots = () => screen.getAllByRole('button', { name: /Centroid:/ });

beforeEach(() => {
  resetProjectCounters();
});

describe('CentroidBarChart', () => {
  it('is a figure whose summary tells the count, the range and the three measures', () => {
    const { container } = render(chart());

    expect(screen.getByRole('figure')).toHaveAttribute('aria-label');
    expect(container.querySelector('.sr-only')).toHaveTextContent(
      '3 experts, centroids from 30 to 60. Mean: 50.67, Median: 52.67, Best Compromise: 51.67.',
    );
  });

  it('names each measure beside its line, at its place on the axis', () => {
    render(chart());

    expect(screen.getByTestId('mean-label')).toHaveTextContent('Mean 50.67');
    expect(screen.getByTestId('median-label')).toHaveTextContent('Median 52.67');
    expect(screen.getByTestId('best-label')).toHaveTextContent('BeCoMe 51.67');
    // The axis of these opinions runs from 20 to 80 over the 360 px between its ends
    const place = (value: number) => 20 + ((value - 20) / 60) * 360;
    for (const [measure, value] of [['mean', 50.67], ['median', 52.67], ['best', 51.67]] as const) {
      expect(Number(screen.getByTestId(`${measure}-line`).getAttribute('x1'))).toBeCloseTo(place(value), 0);
    }
    expect(dots().map((dot) => Number.parseFloat(dot.closest('li')!.style.left) + 12)).toEqual([30, 45, 60].map(place));
  });

  it('says in the name of each dot who it is and the values', () => {
    render(chart());

    expect(screen.getByRole('list', { name: 'Experts' })).toBeInTheDocument();
    expect(dots().map((dot) => dot.textContent)).toEqual([
      'Bob Smith, Centroid: 30.00, Lowest: 10.00, Best guess: 30.00, Highest: 50.00',
      'Clara, Expert, Centroid: 45.00, Lowest: 25.00, Best guess: 45.00, Highest: 65.00',
      'Anna Lee, Expert, Centroid: 60.00, Lowest: 40.00, Best guess: 60.00, Highest: 80.00',
    ]);
    expect(dots()[1]).toHaveAccessibleName(/^Clara, Expert, Centroid: 45.00/);
  });

  it('puts nobody into the attributes that the error tracker copies from a clicked element', () => {
    render(chart());

    for (const dot of dots()) {
      for (const element of [dot, ...dot.querySelectorAll('*')]) {
        expect(['aria-label', 'title', 'alt', 'name'].filter((attribute) => element.hasAttribute(attribute))).toEqual([]);
      }
    }
  });
});

describe('CentroidBarChart - keyboard', () => {
  it('is one stop of the Tab key, and the arrows, Home and End move between the dots', async () => {
    const user = userEvent.setup();
    render(<><button>before</button>{chart()}<button>after</button></>);
    const [bob, clara, anna] = dots();
    const before = screen.getByRole('button', { name: 'before' });
    before.focus();

    await user.tab();
    expect(document.activeElement).toBe(bob);
    await user.tab();
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'after' }));
    await user.tab({ shift: true });

    for (const [key, dot] of [
      ['ArrowRight', clara], ['ArrowUp', anna], ['ArrowRight', anna], ['ArrowLeft', clara], ['ArrowDown', bob],
      ['ArrowLeft', bob], ['End', anna], ['Home', bob], ['a', bob], ['ArrowRight', clara],
    ] as const) {
      await user.keyboard(`{${key}}`);
      expect(document.activeElement).toBe(dot);
    }

    await user.tab({ shift: true });
    expect(document.activeElement).toBe(before);
    await user.tab();
    expect(document.activeElement).toBe(clara);
  });

  it('opens the details of the focused dot and closes them with Escape or on leaving', async () => {
    const user = userEvent.setup();
    render(<>{chart()}<button>after</button></>);

    await user.tab();
    const details = screen.getByTestId('opinion-details');
    expect(details).toHaveTextContent('Bob Smith');
    expect(details).toHaveTextContent('Lowest: 10.00 | Best guess: 30.00 | Highest: 50.00');
    expect(screen.getByText('Highest: 50.00')).toHaveClass('whitespace-nowrap');
    expect(details).toHaveTextContent('Centroid: 30.00');
    expect(details).toHaveAttribute('aria-hidden', 'true');

    await user.keyboard('{ArrowRight}');
    expect(screen.getByTestId('opinion-details')).toHaveTextContent(/Clara.*Expert/);

    await user.keyboard('{Escape}');
    expect(screen.queryByTestId('opinion-details')).not.toBeInTheDocument();
    expect(document.activeElement).toBe(dots()[1]);

    await user.click(dots()[1]);
    await user.unhover(dots()[1]);
    expect(screen.getByTestId('opinion-details')).toBeInTheDocument();

    await user.tab();
    expect(screen.queryByTestId('opinion-details')).not.toBeInTheDocument();
  });

  it('keeps a Tab stop when the opinion that held it is removed', async () => {
    const user = userEvent.setup();
    const { rerender } = render(chart());
    await user.tab();
    await user.keyboard('{End}');

    rerender(chart(opinions.slice(1)));

    expect(dots().map((dot) => dot.tabIndex)).toEqual([0, -1]);
  });

  it('goes on from the focused dot when a new answer lands before it', async () => {
    const user = userEvent.setup();
    const { rerender } = render(chart());
    await user.tab();
    await user.keyboard('{ArrowRight}');

    rerender(chart([...opinions, createOpinion({ user_first_name: 'Dora', centroid: 20 })]));
    expect(document.activeElement).toBe(dots()[2]);
    await user.keyboard('{ArrowRight}');

    expect(document.activeElement).toBe(dots()[3]);
  });

  it('leaves the shortcuts of the browser alone', async () => {
    const user = userEvent.setup();
    render(chart());
    await user.tab();

    await user.keyboard('{Alt>}{ArrowRight}{/Alt}{Meta>}{ArrowRight}{/Meta}{Control>}{End}{/Control}');

    expect(document.activeElement).toBe(dots()[0]);
  });
});

describe('CentroidBarChart - pointer', () => {
  it('shows the focused dot again when the pointer leaves another one', async () => {
    const user = userEvent.setup();
    render(chart());
    await user.tab();

    await user.hover(dots()[2]);
    expect(screen.getByTestId('opinion-details')).toHaveTextContent('Anna Lee');
    await user.unhover(dots()[2]);

    expect(screen.getByTestId('opinion-details')).toHaveTextContent('Bob Smith');
  });

  it('follows the keys while the pointer rests on a dot', async () => {
    const user = userEvent.setup();
    render(chart());
    await user.tab();
    await user.hover(dots()[0]);

    await user.keyboard('{ArrowRight}');

    expect(screen.getByTestId('opinion-details')).toHaveTextContent('Clara');
  });

  it('keeps the focus on the dot when its details are pressed, so their text can be read on', async () => {
    const user = userEvent.setup();
    render(chart());
    await user.tab();

    await user.click(screen.getByText('Centroid: 30.00'));

    expect(document.activeElement).toBe(dots()[0]);
    expect(screen.getByTestId('opinion-details')).toBeInTheDocument();
  });

  it('closes the details with an Escape that nothing else on the page receives', async () => {
    const user = userEvent.setup();
    const onEscape = vi.fn();
    document.addEventListener('keydown', onEscape);
    render(chart());
    await user.hover(dots()[0]);

    await user.keyboard('{Escape}');
    expect(screen.queryByTestId('opinion-details')).not.toBeInTheDocument();
    expect(onEscape).not.toHaveBeenCalled();
    await user.keyboard('{Escape}');
    expect(onEscape).toHaveBeenCalledOnce();
    document.removeEventListener('keydown', onEscape);
  });

  it('keeps the details open while the pointer is on them and closes them when it leaves', async () => {
    const user = userEvent.setup();
    render(chart());

    await user.hover(dots()[0]);
    const details = screen.getByTestId('opinion-details');
    // user-event leaves out relatedTarget, by which React tells a move onto a child from leaving
    fireEvent.mouseOut(dots()[0], { relatedTarget: details });
    fireEvent.mouseOver(details, { relatedTarget: dots()[0] });
    expect(screen.getByTestId('opinion-details')).toHaveTextContent('Bob Smith');

    fireEvent.mouseOut(details, { relatedTarget: document.body });
    expect(screen.queryByTestId('opinion-details')).not.toBeInTheDocument();
  });

  it.each([0, 2])('keeps the details of dot %i inside the drawing', async (index) => {
    const user = userEvent.setup();
    render(chart([0, 50, 100].map((centroid) => createOpinion({ centroid }))));

    await user.hover(dots()[index]);

    const details = screen.getByTestId('opinion-details');
    const left = parseFloat(details.closest('li')!.style.left) + parseFloat(details.style.left);
    expect(left).toBeGreaterThanOrEqual(0);
    expect(left + parseFloat(details.style.width)).toBeLessThanOrEqual(400);
  });
});

describe('CentroidBarChart - axis', () => {
  const axisFor = (centroids: number[], scale: number[], unit?: string) => {
    const { container } = render(chart(centroids.map((centroid) => createOpinion({ centroid })), scale, unit));
    return { svg: container.querySelector('svg')!, labels: screen.getAllByTestId('axis-label') };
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
    const { labels } = axisFor(centroids, scale);

    expect(labels.map((label) => label.textContent)).toEqual(ticks.map(String));
    expect(labels[0]).toHaveAttribute('x', '20');
    expect(labels[labels.length - 1]).toHaveAttribute('x', '380');
  });

  it('writes the unit under the ticks, with room for its tails, in the muted colour', () => {
    const { svg, labels } = axisFor([30, 60], [0, 100], 'CZK billion');

    const unit = screen.getByText('CZK billion');
    const height = Number(svg.getAttribute('viewBox')!.split(' ')[3]);
    expect(Number(unit.getAttribute('y'))).toBeGreaterThan(Number(labels[0].getAttribute('y')));
    // Below 4 the tails of letters such as "p" fall outside the drawing
    expect(height - Number(unit.getAttribute('y'))).toBeGreaterThanOrEqual(4);
    expect(labels[0]).toHaveClass('fill-muted-foreground');
  });

  it('keeps the plain height when the scale has no unit', () => {
    const { svg, labels } = axisFor([30, 60], [0, 100], '');

    const height = Number(svg.getAttribute('viewBox')!.split(' ')[3]);
    expect(height - Number(labels[0].getAttribute('y'))).toBe(4);
    expect(svg.querySelectorAll('text')).toHaveLength(labels.length + 3);
  });
});

describe('CentroidBarChart - edge cases', () => {
  it('draws the measures and no dots without opinions', () => {
    const { container } = render(chart([]));

    expect(screen.queryAllByRole('button')).toHaveLength(0);
    expect(container.querySelector('.sr-only')).toHaveTextContent('0 experts');
    expect(screen.getByTestId('best-line')).toBeInTheDocument();
  });

  it('gives equal centroids an axis with room around them', () => {
    render(chart([createOpinion({ centroid: 50 }), createOpinion({ centroid: 50 })]));

    const ticks = screen.getAllByTestId('axis-label').map((label) => Number(label.textContent));
    expect(dots()).toHaveLength(2);
    expect(ticks[0]).toBeLessThan(50);
    expect(ticks[ticks.length - 1]).toBeGreaterThan(50);
  });
});

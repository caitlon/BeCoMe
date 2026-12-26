import { afterEach, describe, it, expect, vi } from 'vitest';
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render, framerMotionMock } from '@tests/utils';
import { StepEnterOpinion } from '@/components/onboarding/StepEnterOpinion';

// The shared mock drops `animate`, which is where the preview gets its points from.
vi.mock('framer-motion', () => ({
  ...framerMotionMock,
  m: {
    ...framerMotionMock.m,
    polygon: ({ initial, animate }: { initial: unknown; animate: { points: string } }) => (
      <polygon points={animate.points} data-initial={JSON.stringify(initial)} />
    ),
  },
}));
const loaded = vi.hoisted(() => ({ current: true }));
vi.mock('@/components/Motion', () => ({ useMotionLoaded: () => loaded.current }));

afterEach(() => {
  loaded.current = true;
});

describe('StepEnterOpinion', () => {
  it('does not draw the preview anew when the animations come', () => {
    loaded.current = false;
    const { container, rerender } = render(<StepEnterOpinion />);
    const preview = container.querySelector('polygon');

    loaded.current = true;
    rerender(<StepEnterOpinion />);

    expect(container.querySelector('polygon')).toBe(preview);
  });

  it.each([
    [true, '{"opacity":0}'],
    [false, 'false'],
  ])('fades the preview in only when it can move: %s', (canMove, initial) => {
    loaded.current = canMove;
    const { container } = render(<StepEnterOpinion />);

    expect(container.querySelector('polygon')).toHaveAttribute('data-initial', initial);
  });

  it('renders 3 fields', () => {
    render(<StepEnterOpinion />);

    expect(screen.getByLabelText(/lower|dolní/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/peak|vrchol/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/upper|horní/i)).toBeInTheDocument();
  });

  it('displays default values (30, 50, 70)', () => {
    render(<StepEnterOpinion />);

    expect(screen.getByLabelText(/lower|dolní/i)).toHaveValue('30');
    expect(screen.getByLabelText(/peak|vrchol/i)).toHaveValue('50');
    expect(screen.getByLabelText(/upper|horní/i)).toHaveValue('70');
  });

  it('renders triangle preview SVG with aria-labelledby', () => {
    render(<StepEnterOpinion />);

    const svg = screen.getByLabelText(/triangle preview/i);
    expect(svg).toBeInTheDocument();
  });

  it('shows valid triangle when lower <= peak <= upper', () => {
    const { container } = render(<StepEnterOpinion />);

    // 30, 50 and 70 on an axis of 244 pixels that starts at 28, in the drawing of 300 by 130 that
    // stands before the card is measured, with the base at 92 and the peak at 24
    expect(container.querySelector('polygon')).toHaveAttribute('points', '101.2,92 150,24 198.79999999999998,92');
  });

  it('shows error text when triangle is invalid (lower > peak)', async () => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);

    const lowerInput = screen.getByLabelText(/lower|dolní/i);

    // Clear and type 80 (> peak=50)
    await user.clear(lowerInput);
    await user.type(lowerInput, '80');

    // The sentence stands where the triangle was
    expect(screen.getByText('Your triangle will appear here')).toBeInTheDocument();
    expect(screen.getByLabelText(/triangle preview/i).querySelector('polygon')).toBeNull();
  });

  it('updates triangle when inputs change', async () => {
    const user = userEvent.setup();
    const { container } = render(<StepEnterOpinion />);

    const peakInput = screen.getByLabelText(/peak|vrchol/i);
    await user.clear(peakInput);
    await user.type(peakInput, '60');

    // Triangle still valid (30 <= 60 <= 70), so the polygon should exist
    const polygon = container.querySelector('polygon');
    expect(polygon).toBeInTheDocument();
  });

  it('keeps a typed 0 in lower, peak and upper instead of falling back', async () => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);

    for (const label of [/lower|dolní/i, /peak|vrchol/i, /upper|horní/i]) {
      const input = screen.getByLabelText(label);
      await user.clear(input);
      await user.type(input, '0');
    }

    const svg = screen.getByLabelText(/triangle preview/i);
    const values = [...svg.querySelectorAll('text[font-weight="bold"]')].map(
      (el) => el.textContent
    );
    expect(values).toEqual(['0', '0', '0']);
  });

  it('falls back to 50 for an empty peak', async () => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);

    await user.clear(screen.getByLabelText(/peak|vrchol/i));

    const svg = screen.getByLabelText(/triangle preview/i);
    const values = [...svg.querySelectorAll('text[font-weight="bold"]')].map(
      (el) => el.textContent
    );
    expect(values).toEqual(['30', '50', '70']);
  });

  it('reads a decimal comma and leaves the field as typed', async () => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);
    const lower = screen.getByLabelText(/lower|dolní/i);

    await user.clear(lower);
    await user.type(lower, '30,5');

    const svg = screen.getByLabelText(/triangle preview/i);
    const values = [...svg.querySelectorAll('text[font-weight="bold"]')].map(
      (el) => el.textContent
    );
    expect(values).toEqual(['30.5', '50', '70']);
    expect(lower).toHaveValue('30,5');
  });

  // Each of them begins with digits or a sign that would still draw, read in part or as empty.
  it.each(['-', 'abc', '1,234', '30x'])('draws no triangle for "%s"', async (typed) => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);
    const lower = screen.getByLabelText(/lower|dolní/i);

    await user.clear(lower);
    await user.type(lower, typed);

    const svg = screen.getByLabelText(/triangle preview/i);
    expect(screen.getByText('Your triangle will appear here')).toBeInTheDocument();
    expect(svg.querySelector('polygon')).toBeNull();
    expect(svg.outerHTML).not.toContain('NaN');
  });

  it('asks for the decimal keypad, as no value here is below zero', () => {
    render(<StepEnterOpinion />);

    for (const label of [/lower|dolní/i, /peak|vrchol/i, /upper|horní/i]) {
      expect(screen.getByLabelText(label)).toHaveAttribute('inputmode', 'decimal');
    }
  });

  it('draws two decimals at most of a long number and leaves the field as typed', async () => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);

    for (const [label, typed] of [
      [/lower|dolní/i, '33.333333'],
      [/peak|vrchol/i, '50.005001'],
      [/upper|horní/i, '66.666667'],
    ] as const) {
      const input = screen.getByLabelText(label);
      await user.clear(input);
      await user.type(input, typed);
    }

    const svg = screen.getByLabelText(/triangle preview/i);
    const values = [...svg.querySelectorAll('text[font-weight="bold"]')].map(
      (el) => el.textContent
    );
    expect(values).toEqual(['33.33', '50.01', '66.67']);
    expect(screen.getByLabelText(/lower|dolní/i)).toHaveValue('33.333333');
  });

  it.each([
    [/lower|dolní/i, '-1000'],
    [/upper|horní/i, '1234.75'],
  ])('shows the sentence for a value off the scale: %s %s', async (label, typed) => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);

    const input = screen.getByLabelText(label);
    await user.clear(input);
    await user.type(input, typed);

    expect(screen.getByText('Your triangle will appear here')).toBeInTheDocument();
    expect(screen.getByLabelText(/triangle preview/i).querySelector('polygon')).toBeNull();
    expect(screen.getByText(/0 ≤ Lower ≤ Peak ≤ Upper ≤ 100/)).toBeInTheDocument();
  });

  it.each([
    [/lower|dolní/i, '0'],
    [/upper|horní/i, '100'],
  ])('draws the triangle for a value at the end of the scale: %s %s', async (label, typed) => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);

    const input = screen.getByLabelText(label);
    await user.clear(input);
    await user.type(input, typed);

    expect(screen.getByLabelText(/triangle preview/i).querySelector('polygon')).not.toBeNull();
  });

  it('updates upper input value on change', async () => {
    const user = userEvent.setup();
    render(<StepEnterOpinion />);

    const upperInput = screen.getByLabelText(/upper|horní/i);
    await user.clear(upperInput);
    await user.type(upperInput, '90');

    expect(upperInput).toHaveValue('90');
  });
});

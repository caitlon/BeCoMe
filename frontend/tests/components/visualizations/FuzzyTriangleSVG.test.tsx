import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { screen, act } from '@testing-library/react';
import { render, framerMotionMock } from '@tests/utils';
import { FuzzyTriangleSVG } from '@/components/visualizations/FuzzyTriangleSVG';

const reduced = vi.hoisted(() => ({ current: false }));
const loaded = vi.hoisted(() => ({ current: true }));

vi.mock('framer-motion', () => ({ ...framerMotionMock, useReducedMotion: () => reduced.current }));

vi.mock('@/components/Motion', () => ({ useMotionLoaded: () => loaded.current }));

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  reduced.current = false;
  loaded.current = true;
});

describe('FuzzyTriangleSVG', () => {
  it('SVG has aria-labelledby for accessibility', () => {
    render(<FuzzyTriangleSVG />);

    expect(screen.getByRole('img', { name: /fuzzy triangular/i })).toBeInTheDocument();
  });

  it('has <title> and <desc> elements with correct IDs', () => {
    const { container } = render(<FuzzyTriangleSVG />);

    const title = container.querySelector('#fuzzy-triangle-title');
    const desc = container.querySelector('#fuzzy-triangle-desc');
    expect(title).toBeInTheDocument();
    expect(title?.tagName.toLowerCase()).toBe('title');
    expect(desc).toBeInTheDocument();
    expect(desc?.tagName.toLowerCase()).toBe('desc');
  });

  it('renders axis labels', () => {
    render(<FuzzyTriangleSVG />);

    // Use exact text from i18n (en: Lowest, Best guess, Highest)
    expect(screen.getByText('Lowest')).toBeInTheDocument();
    expect(screen.getByText('Best guess')).toBeInTheDocument();
    expect(screen.getByText('Highest')).toBeInTheDocument();
  });

  it('renders three dashed triangle outlines', () => {
    const { container } = render(<FuzzyTriangleSVG />);

    // 3 static dashed polygons + 1 animated motion.polygon = expect at least 3 with strokeDasharray
    const dashedPolygons = container.querySelectorAll('polygon[stroke-dasharray]');
    expect(dashedPolygons.length).toBe(3);
  });

  it('skips animation interval when prefers-reduced-motion is reduce', () => {
    reduced.current = true;
    const { container } = render(<FuzzyTriangleSVG />);

    const animatedPolygon = container.querySelector('polygon:not([stroke-dasharray])');
    const initialPoints = animatedPolygon?.getAttribute('points');

    // Five seconds is two ticks of the 2s interval, deliberately not a whole
    // number of trips round the three forms: a wrap would land back on the
    // starting points and the assertion below could not fail.
    act(() => { vi.advanceTimersByTime(5000); });

    const updatedPoints = animatedPolygon?.getAttribute('points');
    expect(updatedPoints).toBe(initialPoints);
  });

  it('cycles through forms when motion is allowed', () => {
    const { container } = render(<FuzzyTriangleSVG />);

    // The animated polygon starts with first form's points
    const animatedPolygon = container.querySelector('polygon:not([stroke-dasharray])');
    const initialPoints = animatedPolygon?.getAttribute('points');

    // Advance past the interval (2 seconds) wrapped in act for state update
    act(() => { vi.advanceTimersByTime(2100); });

    // Points should have changed to second form
    const updatedPoints = animatedPolygon?.getAttribute('points');
    expect(updatedPoints).not.toBe(initialPoints);
  });

  it('keeps the first form while nothing can move the triangle to the next', () => {
    loaded.current = false;
    const { container } = render(<FuzzyTriangleSVG />);
    const points = () => container.querySelector('polygon:not([stroke-dasharray])')?.getAttribute('points');
    const initialPoints = points();

    act(() => { vi.advanceTimersByTime(2100); });

    expect(points()).toBe(initialPoints);
  });

  it('renders no pause button', () => {
    render(<FuzzyTriangleSVG />);

    expect(screen.queryByRole('button')).toBeNull();
  });
});

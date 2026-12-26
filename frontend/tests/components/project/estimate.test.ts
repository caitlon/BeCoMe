import { describe, it, expect } from 'vitest';
import { judgeEstimate } from '@/components/project/estimate';

const judge = (lower: number, peak: number, upper: number) =>
  judgeEstimate({ lower, peak, upper }, 0, 100);

describe('judgeEstimate', () => {
  it.each([
    [30, 50, 70],
    [0, 0, 0],
    [100, 100, 100],
    [0, 50, 100],
  ])('finds nothing in %s, %s, %s', (lower, peak, upper) => {
    expect(judge(lower, peak, upper)).toEqual({});
  });

  it('tells a bound that passes the peak at that bound', () => {
    expect(judge(80, 50, 70)).toEqual({ lower: 'abovePeak' });
    expect(judge(30, 50, 40)).toEqual({ upper: 'belowPeak' });
    expect(judge(80, 50, 40)).toEqual({ lower: 'abovePeak', upper: 'belowPeak' });
  });

  it('tells a number off the scale at its field', () => {
    expect(judge(-1, 50, 101)).toEqual({ lower: 'offScale', upper: 'offScale' });
  });

  it('shows the order before the scale', () => {
    expect(judge(101, 50, -1)).toEqual({ lower: 'abovePeak', upper: 'belowPeak' });
  });

  it('says nothing of the order against a peak off the scale', () => {
    expect(judge(80, 101, 70)).toEqual({ peak: 'offScale' });
    expect(judge(30, -1, 70)).toEqual({ peak: 'offScale' });
  });

  it('takes a field with no number as neither off the scale nor out of order', () => {
    expect(judge(Number.NaN, 50, 70)).toEqual({});
    expect(judge(80, Number.NaN, 70)).toEqual({});
    expect(judge(80, 50, Number.NaN)).toEqual({ lower: 'abovePeak' });
  });
});

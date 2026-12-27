import { describe, it, expect } from 'vitest';
import { ESTIMATE_FIELDS, judgeEstimate } from '@/components/project/estimate';

const judge = (lower: number, peak: number, upper: number) =>
  judgeEstimate({ lower, peak, upper }, 0, 100);

describe('judgeEstimate', () => {
  it('asks for the lowest and the highest value before the best guess', () => {
    expect(ESTIMATE_FIELDS).toEqual(['lower', 'upper', 'peak']);
  });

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
    expect(judge(80, 101, 90)).toEqual({ peak: 'offScale' });
    expect(judge(30, -1, 70)).toEqual({ peak: 'offScale' });
  });

  it('tells a highest value below the lowest at the highest while there is no best guess', () => {
    expect(judge(60, Number.NaN, 40)).toEqual({ upper: 'belowLower' });
  });

  it('tells a highest value below the lowest beside a best guess off the scale', () => {
    expect(judge(60, 101, 40)).toEqual({ peak: 'offScale', upper: 'belowLower' });
    expect(judge(60, -1, 40)).toEqual({ peak: 'offScale', upper: 'belowLower' });
  });

  it('leaves it unsaid where a comparison with the best guess already speaks', () => {
    expect(judge(60, 50, 40)).toEqual({ lower: 'abovePeak', upper: 'belowPeak' });
    expect(judge(60, 80, 40)).toEqual({ upper: 'belowPeak' });
    expect(judge(60, 20, 40)).toEqual({ lower: 'abovePeak' });
  });

  it('leaves it unsaid where a bound is off the scale', () => {
    expect(judge(150, Number.NaN, 40)).toEqual({ lower: 'offScale' });
    expect(judge(60, Number.NaN, -5)).toEqual({ upper: 'offScale' });
  });

  it('takes equal bounds with no best guess for no fault', () => {
    expect(judge(40, Number.NaN, 40)).toEqual({});
  });

  it('takes a field with no number as neither off the scale nor out of order', () => {
    expect(judge(Number.NaN, 50, 70)).toEqual({});
    expect(judge(30, Number.NaN, 70)).toEqual({});
    expect(judge(Number.NaN, Number.NaN, 40)).toEqual({});
    expect(judge(60, Number.NaN, Number.NaN)).toEqual({});
    expect(judge(80, 50, Number.NaN)).toEqual({ lower: 'abovePeak' });
  });
});

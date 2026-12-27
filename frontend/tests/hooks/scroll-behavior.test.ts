import { describe, it, expect, vi, afterEach } from 'vitest';
import { scrollBehavior } from '@/hooks/scroll-behavior';

describe('scrollBehavior', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it.each([
    [true, 'auto'],
    [false, 'smooth'],
  ])('answers for a match of %s with %s', (matches, behavior) => {
    const matchMedia = vi
      .spyOn(globalThis, 'matchMedia')
      .mockReturnValue({ matches } as MediaQueryList);

    expect(scrollBehavior()).toBe(behavior);
    expect(matchMedia).toHaveBeenCalledWith('(prefers-reduced-motion: reduce)');
  });

  it('is smooth where there is no matchMedia', () => {
    vi.stubGlobal('matchMedia', undefined);

    expect(scrollBehavior()).toBe('smooth');
  });
});

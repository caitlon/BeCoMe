import { describe, it, expect } from 'vitest';
import { fadeInUp } from '@/lib/motion';

describe('fadeInUp', () => {
  it('starts transparent and 20 px below its place', () => {
    expect(fadeInUp.initial).toEqual({ opacity: 0, y: 20 });
  });

  it('carries its transition inside the target, where a variant is read from', () => {
    expect(fadeInUp.animate).toEqual({ opacity: 1, y: 0, transition: { duration: 0.5 } });
    expect(fadeInUp).not.toHaveProperty('transition');
  });
});

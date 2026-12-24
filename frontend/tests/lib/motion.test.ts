import { describe, it, expect } from 'vitest';
import { fadeInUp, fadeInUpAfter, revealInView, stagger } from '@/lib/motion';

describe('fadeInUp', () => {
  it('starts transparent and 20 px below its place', () => {
    expect(fadeInUp.initial).toEqual({ opacity: 0, y: 20 });
  });

  it('carries its transition inside the target, where a variant is read from', () => {
    expect(fadeInUp.animate).toEqual({ opacity: 1, y: 0, transition: { duration: 0.5 } });
    expect(fadeInUp).not.toHaveProperty('transition');
  });
});

describe('fadeInUpAfter', () => {
  it('is the same fade, started later', () => {
    expect(fadeInUpAfter(0.2)).toEqual({
      initial: fadeInUp.initial,
      animate: { ...fadeInUp.animate, transition: { delay: 0.2, duration: 0.5 } },
    });
  });
});

describe('revealInView', () => {
  it.each([
    { given: undefined, delay: 0 },
    { given: 0.3, delay: 0.3 },
  ])('plays the fade once in view after $delay s', ({ given, delay }) => {
    expect(revealInView(given)).toEqual({
      initial: fadeInUp.initial,
      whileInView: { opacity: 1, y: 0 },
      viewport: { once: true },
      transition: { delay, duration: 0.5 },
    });
  });
});

describe('stagger', () => {
  it('spaces the children of a parent', () => {
    expect(stagger(0.1)).toEqual({ animate: { transition: { staggerChildren: 0.1 } } });
  });
});

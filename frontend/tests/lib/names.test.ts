import { describe, it, expect } from 'vitest';
import { fullName, initials } from '@/lib/names';

describe('fullName', () => {
  it.each([
    { first: 'Anna', last: 'Lee', name: 'Anna Lee' },
    { first: 'Anna', last: '', name: 'Anna' },
    { first: 'Anna', last: null, name: 'Anna' },
    { first: 'Anna', last: undefined, name: 'Anna' },
  ])('joins $first and $last', ({ first, last, name }) => {
    expect(fullName(first, last)).toBe(name);
  });
});

describe('initials', () => {
  it.each([
    { first: 'anna', last: 'lee', letters: 'AL' },
    { first: 'Šárka', last: 'Čapková', letters: 'ŠČ' },
    { first: 'Anna', last: '', letters: 'A' },
    { first: 'Anna', last: null, letters: 'A' },
  ])('takes $letters from $first and $last', ({ first, last, letters }) => {
    expect(initials(first, last)).toBe(letters);
  });
});

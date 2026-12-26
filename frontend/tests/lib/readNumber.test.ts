import { describe, it, expect } from 'vitest';
import { readNumber } from '@/lib/readNumber';

const LANGUAGES = ['en', 'cs'] as const;

describe.each(LANGUAGES)('readNumber on a page in %s', (language) => {
  it.each([
    ['0', 0],
    ['12', 12],
    ['1234', 1234],
    ['2.5', 2.5],
    ['2,5', 2.5],
    ['4,25', 4.25],
    ['0,125', 0.125],
    ['0.125', 0.125],
    ['1234,567', 1234.567],
    ['1.234', 1.234],
    [',5', 0.5],
    ['.5', 0.5],
    ['2,', 2],
    ['2.', 2],
    ['007', 7],
    ['  2,5  ', 2.5],
    ['1 000', 1000],
    ['1\u00a0000', 1000],
    ['1\u202f000', 1000],
    ['12 345 678,5', 12345678.5],
    ['1e-7', 1e-7],
    ['1.5e-7', 1.5e-7],
  ])('reads "%s" as %s', (text, value) => {
    expect(readNumber(text, language)).toEqual({ value });
  });

  it.each([
    ['-5', -5],
    ['+5', 5],
    ['\u22125', -5],
    ['-2,5', -2.5],
    ['\u22122.5', -2.5],
    ['-,5', -0.5],
    ['+1 000', 1000],
    ['-1e-7', -1e-7],
  ])('reads the sign of "%s"', (text, value) => {
    expect(readNumber(text, language)).toEqual({ value });
  });

  it.each(['', '   ', '\u00a0'])('finds "%s" empty', (text) => {
    expect(readNumber(text, language)).toEqual({ value: NaN, fault: 'empty' });
  });

  it.each([
    '-',
    '+',
    '\u2212',
    '.',
    ',',
    '- 5',
    '--5',
    '+-5',
    '5-',
    '1e',
    '1e3',
    '1E-7',
    '12e-7',
    '1,5e-7',
    '0x10',
    '1,2,3',
    '1.2.3',
    '1.234,5',
    '10 00',
    '1 00',
    '1000 000',
    '1  000',
    'abc',
    '12abc',
    'Infinity',
    'NaN',
    '9'.repeat(400),
  ])('finds no number in "%s"', (text) => {
    expect(readNumber(text, language)).toEqual({ value: NaN, fault: 'notANumber' });
  });

  it.each(['1,234.5', '1,234.', '1,234,567', '-1,234.5', '12,345,678'])(
    'asks about the commas of "%s"',
    (text) => {
      expect(readNumber(text, language)).toEqual({ value: NaN, fault: 'maybeThousands' });
    }
  );
});

describe('readNumber and one comma before three digits', () => {
  it.each(['1,234', '12,000', '999,999', '-1,234', '\u22121,234', '+1,234'])(
    'asks about "%s" on an English page',
    (text) => {
      expect(readNumber(text, 'en')).toEqual({ value: NaN, fault: 'maybeThousands' });
    }
  );

  it.each([
    ['1,234', 1.234],
    ['12,000', 12],
    ['999,999', 999.999],
    ['-1,234', -1.234],
    ['+1,234', 1.234],
  ])('reads "%s" as %s on a Czech page', (text, value) => {
    expect(readNumber(text, 'cs')).toEqual({ value });
  });
});

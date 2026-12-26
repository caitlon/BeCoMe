import { describe, expect, it } from 'vitest';
import { describeFailure, knownText, REDACTED } from '@/lib/error-text';
import { NetworkError, StreamIncompleteError, TurnstileUnfinishedError } from '@/lib/errors';

const SOURCES = import.meta.glob<string>('../../src/**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true });
// These run before the tracker is there, or on the machine that builds the site.
const UNREPORTED = /\/(main|entry-server)\.tsx$/;
const FIXED_TEXT = /(?:new (?:Error|NetworkError|StreamIncompleteError)|\bfail)\(\s*(["'])(.+?)\1/g;

const ownTexts = Object.entries(SOURCES)
  .filter(([path]) => !UNREPORTED.test(path))
  .flatMap(([, source]) => [...source.matchAll(FIXED_TEXT)].map((match) => match[2]));

describe('knownText', () => {
  it('finds the fixed texts of this app in its source', () => {
    expect(ownTexts.length).toBeGreaterThanOrEqual(8);
  });

  it.each(ownTexts)('keeps a text of this app whole: %s', (text) => {
    expect(knownText(text)).toBe(text);
  });

  it.each([new NetworkError(), new StreamIncompleteError(), new TurnstileUnfinishedError('late'), new TurnstileUnfinishedError('failed')])(
    'keeps the text of an own class: %s',
    (error) => {
      expect(describeFailure(error, error.message)).toBe(error.message);
    },
  );

  it('keeps the longer of two texts that overlap', () => {
    expect(knownText('Failed to fetch dynamically imported module: /a.js')).toBe('Failed to fetch dynamically imported module');
  });

  it('keeps the known texts in the order of the message', () => {
    expect(knownText('a is undefined, b is not a function')).toBe('is undefined [...] is not a function');
  });

  it.each(['', 'Jana Novak'])('masks a message without a known text: "%s"', (message) => {
    expect(knownText(message)).toBe(REDACTED);
  });
});

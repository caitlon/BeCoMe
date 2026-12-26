import { describe, expect, it } from 'vitest';
import { knownText, REDACTED, reportText } from '@/lib/error-text';
import { NetworkError, StreamIncompleteError, TurnstileUnfinishedError } from '@/lib/errors';

const SOURCES = import.meta.glob<string>('../../src/**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true });
// Runs only on the machine that builds the site.
const UNREPORTED = '../../src/entry-server.tsx';
// Up to the first value, when the text is a template.
const FIXED_TEXT = /(?:new (?:Error|NetworkError|StreamIncompleteError|DOMException)|\bfail)\(\s*(?:(["'])(.+?)\1|`([^`$]+))/g;

const ownTexts = Object.entries(SOURCES)
  .filter(([path]) => path !== UNREPORTED)
  .flatMap(([path, source]) =>
    [...source.matchAll(FIXED_TEXT)].map(([, , text, template]) => [path.slice('../../'.length), (text ?? template).trim()]),
  );

describe('knownText', () => {
  it('finds the fixed texts of this app in its source', () => {
    expect(ownTexts.length).toBeGreaterThanOrEqual(12);
  });

  it.each(ownTexts)('keeps the text that %s writes: %s', (_path, text) => {
    expect(knownText(text)).toBe(text);
  });

  it.each([new NetworkError(), new StreamIncompleteError(), new TurnstileUnfinishedError('late'), new TurnstileUnfinishedError('failed')])(
    'keeps the text of an own class: %s',
    (error) => {
      expect(reportText(error.message, error)).toBe(error.message);
    },
  );

  it('keeps the longer of two texts that overlap', () => {
    expect(knownText('Failed to fetch dynamically imported module: /a.js')).toBe('Failed to fetch dynamically imported module');
  });

  it('keeps the known texts in the order of the message', () => {
    expect(knownText('a is not a function, b is undefined')).toBe('is not a function [...] is undefined');
  });

  // Chromium, Firefox and WebKit, when a page's chunk or an answer does not arrive.
  it.each([
    ['error loading dynamically imported module: https://a.example/a.js', 'error loading dynamically imported module'],
    ['Importing a module script failed.', 'Importing a module script failed'],
    ["'text/html' is not a valid JavaScript MIME type.", 'is not a valid JavaScript MIME type'],
    ['Unable to preload CSS for /assets/a.css', 'Unable to preload CSS'],
    ['Failed to fetch', 'Failed to fetch'],
    ['NetworkError when attempting to fetch resource.', 'NetworkError when attempting to fetch resource'],
    ['Load failed', 'Load failed'],
    ['signal is aborted without reason', 'signal is aborted without reason'],
    ['The operation was aborted.', 'The operation was aborted'],
  ])('keeps what says that a download failed: %s', (message, text) => {
    expect(knownText(message)).toBe(text);
  });

  it.each(['', 'Jana Novak'])('masks a message without a known text: "%s"', (message) => {
    expect(knownText(message)).toBe(REDACTED);
  });
});

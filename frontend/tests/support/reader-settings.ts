import { expect, onTestFinished } from 'vitest';
import i18n from '@/i18n';

/** Run the rest of the test in an IANA time zone, and fail if the runtime ignores it. */
export function setTimeZone(zone: string): void {
  const previous = process.env.TZ;
  onTestFinished(() => {
    if (previous === undefined) delete process.env.TZ;
    else process.env.TZ = previous;
  });
  process.env.TZ = zone;
  expect(new Intl.DateTimeFormat().resolvedOptions().timeZone).toBe(zone);
}

/** Show the interface in a language for the rest of the test. */
export async function setLanguage(language: 'en' | 'cs'): Promise<void> {
  const previous = i18n.language;
  onTestFinished(async () => {
    await i18n.changeLanguage(previous);
  });
  await i18n.changeLanguage(language);
}

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import cs from '@/i18n/cs';
import assistant from '@/i18n/locales/cs/assistant.json';

const reporting = vi.hoisted(() => ({ reportError: vi.fn(), startErrorReporting: vi.fn() }));
vi.mock('@/lib/error-reporting', () => reporting);

const chunk = { asked: 0, gone: false };

interface Visitor {
  readonly language?: string;
  readonly stored?: string;
  /** The language the server wrote the page in, when it is one of its pages. */
  readonly page?: 'en' | 'cs';
}

/** Starts the app's texts afresh for a browser that reports `language`, or has stored `stored`. */
async function start({ language = 'en-US', stored, page }: Visitor) {
  vi.stubGlobal('navigator', { language, languages: [language] });
  if (page) {
    document.documentElement.lang = page;
    document.documentElement.dataset.pageLanguage = page;
  }
  if (stored) localStorage.setItem('become-language', stored);
  // i18next itself survives vi.resetModules(), with the language of the test before.
  const { default: singleton } = await import('i18next');
  Object.assign(singleton, { language: undefined, resolvedLanguage: undefined });
  const module = await import('@/i18n');
  return { ...module, i18n: module.default };
}

describe('what the server is told at the start', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.resetModules();
  });

  afterEach(async () => {
    document.cookie = 'become_language=; Path=/; Max-Age=-1';
    vi.unstubAllGlobals();
    localStorage.clear();
    delete document.documentElement.dataset.pageLanguage;
    const { default: i18n } = await import('@/i18n');
    await i18n.changeLanguage('en');
  });

  it.each([
    ['an earlier choice that the page does not have', { stored: 'cs', page: 'en' }, 'become_language=cs'],
    ['an earlier choice of English on a Czech page', { stored: 'en', page: 'cs' }, 'become_language=en'],
    ['nothing when the page is in the chosen language', { stored: 'cs', page: 'cs' }, ''],
    ['nothing without a choice', { language: 'cs-CZ', page: 'cs' }, ''],
    ['nothing without a choice, whatever the browser asks for', { language: 'cs-CZ', page: 'en' }, ''],
    ['nothing on a page that is for everybody', { stored: 'cs' }, ''],
  ] as const)('is %s', async (_what, visitor, cookie) => {
    const { i18nReady } = await start(visitor);
    await i18nReady;

    expect(document.cookie).toBe(cookie);
  });
});

describe('the Czech texts', () => {
  beforeEach(() => {
    chunk.asked = 0;
    chunk.gone = false;
    reporting.reportError.mockReset();
    localStorage.clear();
    vi.resetModules();
    vi.doMock('@/i18n/cs', () => {
      chunk.asked += 1;
      if (chunk.gone) throw new Error('the chunk is gone');
      return { default: cs, assistantTexts: assistant };
    });
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(async () => {
    vi.doUnmock('@/i18n/cs');
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    localStorage.clear();
    delete document.documentElement.dataset.pageLanguage;
    const { default: i18n } = await import('@/i18n');
    await i18n.changeLanguage('en');
  });

  it('are not asked for by an English visitor, whose texts are there at once', async () => {
    const { i18n, i18nReady } = await start({ language: 'en-US' });

    expect(i18n.t('nav.signIn')).toBe('Sign In');
    await i18nReady;
    expect(chunk.asked).toBe(0);
  });

  it.each([
    ['a Czech browser', { language: 'cs-CZ' }],
    ['a stored choice of Czech', { stored: 'cs' }],
    ['a stored choice of Czech on an English page', { stored: 'cs', page: 'en' }],
    ['a Czech page', { page: 'cs' }],
  ] as const)('are there once the start is ready, for %s', async (_name, visitor) => {
    const { i18n, i18nReady } = await start(visitor);
    await i18nReady;

    expect(i18n.resolvedLanguage).toBe('cs');
    expect(i18n.t('nav.signIn')).toBe('Přihlásit se');
    expect(i18n.t('landing:hero.subtitle')).toBe(cs.landing.hero.subtitle);
    expect(i18n.t('assistant:trigger.header')).toBe('Asistent');
    expect(document.documentElement.lang).toMatch(/^cs/);
    expect(chunk.asked).toBe(1);
  });

  it.each([
    ['an English page in a Czech browser', { language: 'cs-CZ', page: 'en' }],
    ['a stored choice of English on a Czech page', { language: 'cs-CZ', stored: 'en', page: 'cs' }],
  ] as const)('are not asked for on %s', async (_name, visitor) => {
    const { i18n, i18nReady } = await start(visitor);
    await i18nReady;

    expect(i18n.language).toBe('en');
    expect(document.documentElement.lang).toBe('en');
    expect(chunk.asked).toBe(0);
  });

  it('are asked for by a switch, and the page stays English until they arrive', async () => {
    const { i18n } = await start({ language: 'en-US' });

    const switched = i18n.changeLanguage('cs');
    expect(i18n.t('nav.signIn')).toBe('Sign In');
    expect(document.documentElement.lang).toMatch(/^en/);

    await switched;
    expect(i18n.t('nav.signIn')).toBe('Přihlásit se');
    expect(document.documentElement.lang).toBe('cs');
  });

  it('that did not load leave the page in one language, the assistant included', async () => {
    chunk.gone = true;
    const { i18n, i18nReady } = await start({ stored: 'cs' });
    await i18nReady;
    await import('@/components/assistant/i18n');
    await i18n.changeLanguage('cs');

    expect(i18n.resolvedLanguage).toBe('en');
    expect(i18n.t('assistant:trigger.header')).toBe('Assistant');
  });

  it('that did not load leave the page English, keep the choice and are reported once', async () => {
    chunk.gone = true;
    const { i18n, i18nReady, retryLanguage } = await start({ stored: 'cs' });
    await i18nReady;

    expect(i18n.t('nav.signIn')).toBe('Sign In');
    expect(i18n.resolvedLanguage).toBe('en');
    expect(i18n.language).toBe('en');
    expect(document.documentElement.lang).toBe('en');
    expect(localStorage.getItem('become-language')).toBe('cs');
    expect(chunk.asked).toBe(1);

    await retryLanguage();
    expect(i18n.t('nav.signIn')).toBe('Sign In');
    expect(reporting.reportError).toHaveBeenCalledTimes(1);
  });

  it('that did not load come with the next try', async () => {
    chunk.gone = true;
    const { i18n, i18nReady, retryLanguage } = await start({ stored: 'cs' });
    await i18nReady;

    chunk.gone = false;
    await retryLanguage();

    expect(i18n.t('nav.signIn')).toBe('Přihlásit se');
    expect(document.documentElement.lang).toBe('cs');
  });

  it('that did not load are not mixed into the page ahead of the next try', async () => {
    chunk.gone = true;
    const { i18n, i18nReady, prepareLanguage, retryLanguage } = await start({ stored: 'cs' });
    await i18nReady;

    chunk.gone = false;
    prepareLanguage('cs');
    await vi.waitFor(() => expect(chunk.asked).toBe(2));
    await vi.dynamicImportSettled();
    expect(i18n.t('nav.signIn')).toBe('Sign In');

    await retryLanguage();
    expect(i18n.t('nav.signIn')).toBe('Přihlásit se');
  });

  it('can be downloaded ahead of a switch, which leaves the page English', async () => {
    const { i18n, prepareLanguage } = await start({ language: 'en-US' });

    prepareLanguage('cs');
    await vi.waitFor(() => expect(chunk.asked).toBe(1));
    await vi.dynamicImportSettled();
    expect(i18n.t('nav.signIn')).toBe('Sign In');
    expect(document.documentElement.lang).toMatch(/^en/);

    await i18n.changeLanguage('cs');
    expect(chunk.asked).toBe(1);
  });

  it('are not fetched ahead of a switch to English', async () => {
    const { prepareLanguage } = await start({ language: 'en-US' });

    prepareLanguage('en');

    await vi.dynamicImportSettled();
    expect(chunk.asked).toBe(0);
  });

  it('that fail to download ahead are left to the switch to report', async () => {
    chunk.gone = true;
    const { i18n, prepareLanguage } = await start({ language: 'en-US' });

    prepareLanguage('cs');

    await vi.waitFor(() => expect(chunk.asked).toBe(1));
    await vi.dynamicImportSettled();
    expect(reporting.reportError).not.toHaveBeenCalled();

    await i18n.changeLanguage('cs');
    expect(reporting.reportError).toHaveBeenCalledTimes(1);
  });

  it('that take too long leave the page English instead of keeping it waiting', async () => {
    vi.useFakeTimers();
    try {
      vi.doMock('@/i18n/cs', () => new Promise(() => {}));
      const { i18n, i18nReady } = await start({ stored: 'cs' });
      const ready = vi.fn();
      void i18nReady.then(ready);

      await vi.advanceTimersByTimeAsync(4_900);
      expect(ready).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(200);

      expect(ready).toHaveBeenCalled();
      expect(i18n.t('nav.signIn')).toBe('Sign In');
      expect(i18n.language).toBe('en');
    } finally {
      vi.useRealTimers();
    }
  });

  it('may take their time on a Czech page, which stays as it is meanwhile', async () => {
    vi.useFakeTimers();
    try {
      let arrive = () => {};
      vi.doMock('@/i18n/cs', () => new Promise((resolve) => {
        arrive = () => resolve({ default: cs, assistantTexts: assistant });
      }));
      const { i18n, i18nReady } = await start({ page: 'cs' });
      const ready = vi.fn();
      void i18nReady.then(ready);

      await vi.advanceTimersByTimeAsync(60_000);
      expect(ready).not.toHaveBeenCalled();
      expect(document.documentElement.lang).toBe('cs');

      arrive();
      await vi.advanceTimersByTimeAsync(0);
      await i18nReady;
      expect(i18n.t('nav.signIn')).toBe('Přihlásit se');
    } finally {
      vi.useRealTimers();
    }
  });

  it('that take too long for a switch on a page that came in Czech are given up like on any other', async () => {
    vi.useFakeTimers();
    try {
      vi.doMock('@/i18n/cs', () => new Promise(() => {}));
      const { i18n, i18nReady } = await start({ stored: 'en', page: 'cs' });
      await i18nReady;
      const switched = vi.fn();
      void i18n.changeLanguage('cs').then(switched);

      await vi.advanceTimersByTimeAsync(5_100);

      expect(switched).toHaveBeenCalled();
      expect(i18n.resolvedLanguage).toBe('en');
    } finally {
      vi.useRealTimers();
    }
  });

  it('that did not load leave a Czech page to the English app, and come with the next try', async () => {
    chunk.gone = true;
    const { i18n, i18nReady, retryLanguage } = await start({ page: 'cs' });
    await i18nReady;
    expect(i18n.language).toBe('en');
    expect(document.documentElement.lang).toBe('en');

    chunk.gone = false;
    await retryLanguage();
    expect(i18n.t('nav.signIn')).toBe('Přihlásit se');
  });

  it('are not asked for again when they are on the page', async () => {
    const { i18n, i18nReady, retryLanguage } = await start({ language: 'cs-CZ' });
    await i18nReady;
    const changed = vi.fn();
    i18n.on('languageChanged', changed);

    await retryLanguage();

    expect(changed).not.toHaveBeenCalled();
    i18n.off('languageChanged', changed);
  });
});

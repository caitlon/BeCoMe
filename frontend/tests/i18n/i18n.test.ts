import { describe, it, expect, vi, afterEach } from 'vitest';
import i18n, { chooseLanguage, defaultNS, resources as shipped } from '@/i18n';
import cs from '@/i18n/cs';
import { english } from '@tests/support/english-texts';

const resources = { en: english, cs };

const expectedNamespaces: (keyof typeof resources.en)[] = [
  'common', 'landing', 'auth', 'about', 'projects',
  'profile', 'caseStudies', 'docs', 'onboarding', 'faq',
  'privacy', 'terms',
];

describe('i18n configuration', () => {
  it('exports defaultNS as "common"', () => {
    expect(defaultNS).toBe('common');
  });

  it('ships no Czech with the app', () => {
    expect(Object.keys(shipped)).toEqual(['en']);
  });

  it('asks for every namespace of the Czech texts', () => {
    expect(i18n.options.ns).toEqual(Object.keys(cs));
  });

  it('each language has 12 namespaces', () => {
    expect(Object.keys(resources.en)).toHaveLength(12);
    expect(Object.keys(resources.cs)).toHaveLength(12);
  });

  it('all namespaces are non-empty objects', () => {
    for (const ns of expectedNamespaces) {
      expect(resources.en[ns]).toBeDefined();
      expect(Object.keys(resources.en[ns]).length).toBeGreaterThan(0);
      expect(resources.cs[ns]).toBeDefined();
      expect(Object.keys(resources.cs[ns]).length).toBeGreaterThan(0);
    }
  });

  it('fallbackLng includes "en"', () => {
    const fallback = i18n.options.fallbackLng;
    if (Array.isArray(fallback)) {
      expect(fallback).toContain('en');
    } else if (typeof fallback === 'object' && fallback !== null) {
      const values = Object.values(fallback).flat();
      expect(values).toContain('en');
    } else {
      expect(fallback).toBe('en');
    }
  });

  it('updates document.documentElement.lang on language change', async () => {
    const originalLang = i18n.language;
    try {
      await i18n.changeLanguage('cs');
      expect(document.documentElement.lang).toBe('cs');

      await i18n.changeLanguage('en');
      expect(document.documentElement.lang).toBe('en');
    } finally {
      await i18n.changeLanguage(originalLang);
    }
  });

  it('uses "become-language" as localStorage key for detection', () => {
    const detection = i18n.options.detection as Record<string, unknown> | undefined;
    expect(detection?.lookupLocalStorage).toBe('become-language');
  });

  it('detection order starts with localStorage', () => {
    const detection = i18n.options.detection as Record<string, unknown> | undefined;
    const order = detection?.order as string[] | undefined;
    expect(order?.[0]).toBe('localStorage');
  });

  it('stores the language that a person chooses, and not one that it only shows', async () => {
    localStorage.removeItem('become-language');
    try {
      await i18n.changeLanguage('cs');
      expect(localStorage.getItem('become-language')).toBeNull();

      expect(document.cookie).not.toContain('become_language');

      await chooseLanguage('en');
      expect(i18n.language).toBe('en');
      expect(localStorage.getItem('become-language')).toBe('en');
      expect(document.cookie).toContain('become_language=en');
    } finally {
      localStorage.removeItem('become-language');
      document.cookie = 'become_language=; Path=/; Max-Age=-1';
    }
  });

  it.each([
    ['https:', '; Secure'],
    ['http:', ''],
  ])('tells the server of a choice for this session, on this host alone, over %s', async (protocol, secure) => {
    const written = vi.spyOn(document, 'cookie', 'set').mockImplementation(() => {});
    vi.stubGlobal('location', { protocol });
    try {
      await chooseLanguage('en');
      expect(written.mock.calls).toEqual([
        [`become_language=en; Path=/; SameSite=Lax${secure}`],
      ]);
    } finally {
      vi.unstubAllGlobals();
      written.mockRestore();
      localStorage.removeItem('become-language');
    }
  });

  it('changes the language when the choice cannot be stored', async () => {
    // On the object itself: happy-dom binds its methods to it at the first use.
    const blocked = vi.spyOn(localStorage, 'setItem').mockImplementation(() => {
      throw new DOMException('denied', 'SecurityError');
    });
    try {
      await chooseLanguage('cs');
      expect(blocked).toHaveBeenCalled();
      expect(i18n.language).toBe('cs');
      expect(document.cookie).toContain('become_language=cs');
    } finally {
      blocked.mockRestore();
      document.cookie = 'become_language=; Path=/; Max-Age=-1';
      await i18n.changeLanguage('en');
    }
  });

  it('sets document.documentElement.lang on initial load', () => {
    expect(document.documentElement.lang).toBe(i18n.language);
  });

  it('has escapeValue disabled in interpolation config', () => {
    expect(i18n.options.interpolation?.escapeValue).toBe(false);
  });
});

describe('skip link text', () => {
  const SKIP_LINK_ID = 'test-skip-link';

  function addSkipLink() {
    const link = document.createElement('a');
    link.className = 'skip-to-content';
    link.id = SKIP_LINK_ID;
    link.textContent = 'Skip to main content';
    document.body.appendChild(link);
    return link;
  }

  afterEach(() => {
    document.getElementById(SKIP_LINK_ID)?.remove();
    localStorage.removeItem('become-language');
  });

  it('follows the interface language on language change', async () => {
    const link = addSkipLink();
    try {
      await i18n.changeLanguage('cs');
      expect(link.textContent).toBe('Přejít k hlavnímu obsahu');

      await i18n.changeLanguage('en');
      expect(link.textContent).toBe('Skip to main content');
    } finally {
      await i18n.changeLanguage('en');
    }
  });

  it('is translated at start-up, before any language change', async () => {
    const link = addSkipLink();
    localStorage.setItem('become-language', 'cs');
    // vi.resetModules() does not reset i18next itself (it lives in node_modules), so the
    // re-import initialises the same singleton and the first import's listener would
    // update the link too. Drop the listeners so only the fresh module's own can translate it.
    i18n.off('languageChanged');
    vi.resetModules();

    const { i18nReady } = await import('@/i18n');
    await i18nReady;

    expect(link.textContent).toBe('Přejít k hlavnímu obsahu');
  });
});

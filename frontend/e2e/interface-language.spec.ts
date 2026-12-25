import { globSync } from 'node:fs';
import path from 'node:path';
import { test, expect, type Page } from '@playwright/test';
import { startBuiltApp, type BuiltApp } from './built-app';
import { hydrated, isHydrated } from './heading-watch';

// One worker for the file, so that each browser builds the app once.
test.describe.configure({ mode: 'default' });

let app: BuiltApp;

// eslint-disable-next-line no-empty-pattern -- Playwright reads the fixtures from this pattern
test.beforeAll(async ({}, testInfo) => {
  testInfo.setTimeout(180_000);
  app = await startBuiltApp({ prerendered: true });
});

test.afterAll(async () => {
  await app?.close();
});

declare global {
  interface Window {
    shownTexts: string[];
  }
}

const CZECH_TEXTS = /\/assets\/cs-[^/]+\.js$/;

/** Every text the app has shown since the page opened, one entry per change, looked at in each frame. */
async function recordShownTexts(page: Page) {
  await page.addInitScript(() => {
    window.shownTexts = [];
    const look = () => {
      const root = document.getElementById('root');
      const text = root && getComputedStyle(root).visibility === 'visible' ? root.innerText.trim() : '';
      if (text !== '' && window.shownTexts[window.shownTexts.length - 1] !== text) window.shownTexts.push(text);
      requestAnimationFrame(look);
    };
    requestAnimationFrame(look);
  });
}

/** What the page has shown so far, once there is something: a busy machine can take seconds over the first frame. */
async function shownTexts(page: Page) {
  await expect.poll(() => page.evaluate(() => window.shownTexts.length), { timeout: 15_000 }).toBeGreaterThan(0);
  return page.evaluate(() => window.shownTexts);
}

/** Opens a page as a signed-out visitor, who chose a language on an earlier visit when `chosen` is given. */
async function visit(page: Page, address: string, chosen?: 'en' | 'cs') {
  await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
  if (chosen) {
    await page.addInitScript((stored) => {
      if (localStorage.getItem('become-language') === null) localStorage.setItem('become-language', stored);
    }, chosen);
  }
  await recordShownTexts(page);
  await page.goto(`${app.origin}${address}`, { waitUntil: 'commit' });
}

/** What the console says when React does not accept a page, and any other error but the refused session. */
function watchErrors(page: Page) {
  const errors: string[] = [];
  page.on('console', (message) => {
    if (message.type() === 'error' && !message.text().includes('401')) errors.push(message.text());
  });
  return errors;
}

const languageCookie = (value: 'en' | 'cs') => ({
  name: 'become_language',
  value,
  domain: 'localhost',
  path: '/',
  expires: -1,
  httpOnly: false,
  secure: false,
  sameSite: 'Lax' as const,
});

const heading = (page: Page, name: string | RegExp) => page.getByRole('heading', { level: 1, name });
const switcher = (page: Page) => page.getByRole('navigation').getByRole('button', { name: /^(EN|CS), / });

/** A name the texts are filed under, such as "nav.signIn", which shows when its text is missing. */
const KEY = /\b(nav|hero|form|login|meta|footer|a11y|howItWorks|pageTitle)\.[a-z]\w+/;

for (const { address, english, czech } of [
  { address: '/', english: 'Many expert opinions,', czech: 'Mnoho názorů expertů,' },
  { address: '/about', english: 'About BeCoMe', czech: 'O metodě BeCoMe' },
  { address: '/login', english: 'Welcome Back', czech: 'Vítejte zpět' },
]) {
  test(`${address} shows a Czech visitor Czech from the first text on`, async ({ page }) => {
    // Later than the app, so that an app that does not wait for the texts is seen in English.
    await page.route(CZECH_TEXTS, async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 500));
      await route.continue();
    });
    await visit(page, address, 'cs');
    await expect(heading(page, new RegExp(czech))).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute('lang', 'cs');

    const shown = await shownTexts(page);
    for (const text of shown) {
      expect(text).not.toContain(english);
      expect(text).not.toContain('Get Started');
      expect(text).not.toMatch(KEY);
    }
  });

  test(`${address} shows an English visitor English and asks for no Czech`, async ({ page }) => {
    const asked: string[] = [];
    page.on('request', (request) => {
      if (CZECH_TEXTS.test(request.url())) asked.push(request.url());
    });
    const errors = watchErrors(page);

    await visit(page, address, 'en');
    await expect(heading(page, new RegExp(english))).toBeVisible();
    // React reports a page that differs from its HTML while it takes the page over, which has
    // happened once it holds the heading.
    await hydrated(page);

    const shown = await shownTexts(page);
    for (const text of shown) {
      expect(text).not.toContain(czech);
      expect(text).not.toMatch(KEY);
    }
    expect(asked).toEqual([]);
    expect(errors).toEqual([]);
  });
}

test.describe('A browser that asks for Czech', () => {
  test.use({ locale: 'cs-CZ' });

  test('reads every public page in Czech before the app is there, which then keeps the page', async ({ page }) => {
    test.slow();
    const errors = watchErrors(page);
    const pages = globSync('**/index.cs.html', { cwd: app.dist }).map((file) => `/${path.posix.dirname(file)}`.replace('/.', '/'));
    expect(pages.length).toBeGreaterThanOrEqual(10);
    // The first page is read without them. A browser may take them from its cache for the others.
    let textsArrive = () => {};
    const held = new Promise<void>((resolve) => {
      textsArrive = resolve;
    });
    await page.route(CZECH_TEXTS, async (route) => {
      await held;
      await route.continue();
    });
    await page.route('**/api/v1/**', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }));
    await recordShownTexts(page);

    for (const address of pages) {
      await page.goto(`${app.origin}${address}`, { waitUntil: 'commit' });
      // Leaving the page before can have cut off one of its downloads, which it reports.
      errors.length = 0;
      await expect(page.locator('h1'), address).toBeVisible();
      await expect(page.locator('html'), address).toHaveAttribute('lang', 'cs');
      const fromTheServer = await page.locator('h1').elementHandle();
      if (address === pages[0]) expect(await isHydrated(page)).toBe(false);

      textsArrive();
      await hydrated(page);
      expect(await fromTheServer?.evaluate((h1) => h1.isConnected), address).toBe(true);
      await expect(page.getByText('Přejít k hlavnímu obsahu')).toBeAttached();
      const shown = await shownTexts(page);
      for (const text of shown) {
        expect(text, address).toContain('Přihlásit se');
        expect(text, address).not.toContain('Sign In');
        expect(text, address).not.toMatch(KEY);
      }
      expect(errors, address).toEqual([]);
    }
    expect(await page.evaluate(() => localStorage.getItem('become-language'))).toBeNull();
  });

  test('shows a reader who chose English earlier no Czech', async ({ page }) => {
    const errors = watchErrors(page);
    await visit(page, '/about', 'en');
    await expect(heading(page, 'About BeCoMe')).toBeVisible();
    await hydrated(page);

    await expect(page.locator('html')).toHaveAttribute('lang', 'en');
    await expect(page.getByText('Skip to main content')).toBeAttached();
    for (const text of await shownTexts(page)) expect(text).not.toContain('O metodě BeCoMe');
    expect(errors).toEqual([]);
  });

  test('gets the English page when the Czech texts do not load, and Czech on the next one', async ({ page }) => {
    let fail = () => {};
    const held = new Promise<void>((resolve) => {
      fail = resolve;
    });
    await page.route(CZECH_TEXTS, async (route) => {
      await held;
      await route.fulfill({ status: 404, contentType: 'text/html', body: 'Not found' });
    });
    await visit(page, '/about');
    // The Czech page has been on the screen before the app gives up on its texts.
    expect((await shownTexts(page))[0]).toContain('O metodě BeCoMe');
    fail();
    await expect(heading(page, 'About BeCoMe')).toBeVisible();
    await expect(page.locator('html')).toHaveAttribute('lang', 'en');
    await expect.poll(async () => (await shownTexts(page)).pop()).toContain('About BeCoMe');
    const shown = await shownTexts(page);
    const inCzech = shown.map((text) => text.includes('O metodě BeCoMe'));
    // One change from Czech to English, with nothing in between.
    expect(inCzech).toEqual([...inCzech].sort().reverse());
    expect(inCzech[0]).toBe(true);
    for (const text of shown) expect(text).toMatch(/O metodě BeCoMe|About BeCoMe/);

    await page.unroute(CZECH_TEXTS);
    await page.getByRole('navigation').getByRole('link', { name: 'FAQ' }).click();
    await expect(heading(page, 'Časté dotazy')).toBeVisible();
  });
});

// The server decides by the cookie, then by the browser's list, and the app follows it.
for (const { who, locale, headers, cookie, language } of [
  { who: 'with the cookie cs', locale: 'en-US', cookie: 'cs', language: 'cs' },
  { who: 'with the cookie en and a Czech browser', locale: 'cs-CZ', cookie: 'en', language: 'en' },
  { who: 'with a Czech browser and no cookie', locale: 'cs-CZ', language: 'cs' },
  { who: 'that says nothing', locale: 'en-US', headers: { 'Accept-Language': '' }, language: 'en' },
  {
    who: 'whose list has English before Czech',
    locale: 'en-GB',
    headers: { 'Accept-Language': 'en-GB,en;q=0.9,cs;q=0.8' },
    language: 'en',
  },
] as const) {
  test(`A visitor ${who} reads one language from the first frame on (${language})`, async ({ browser }) => {
    const context = await browser.newContext({
      locale,
      extraHTTPHeaders: headers,
      storageState: {
        cookies: cookie ? [languageCookie(cookie)] : [],
        origins: [],
      },
    });
    const page = await context.newPage();
    const errors = watchErrors(page);
    // Late, so that a page that waits for the texts, or changes with them, is seen doing so.
    await page.route(CZECH_TEXTS, async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 500));
      await route.continue();
    });

    await visit(page, '/about');
    const fromTheServer = await page.locator('h1').elementHandle();
    await hydrated(page);

    const [own, other] = language === 'cs' ? ['O metodě BeCoMe', 'About BeCoMe'] : ['About BeCoMe', 'O metodě BeCoMe'];
    const shown = await page.evaluate(() => window.shownTexts);
    expect(shown.length).toBeGreaterThan(0);
    for (const text of shown) {
      expect(text).toContain(own);
      expect(text).not.toContain(other);
    }
    expect(await fromTheServer?.evaluate((h1) => h1.isConnected)).toBe(true);
    await expect(page.locator('html')).toHaveAttribute('lang', language);
    expect(errors).toEqual([]);
    // Nobody gets the cookie for looking at a page.
    expect((await context.cookies()).map(({ name, value }) => `${name}=${value}`)).toEqual(
      cookie ? [`become_language=${cookie}`] : [],
    );
    await context.close();
  });
}

test('A choice reaches the server: the next page comes in it, and so does one of an earlier choice', async ({ page, context }) => {
  await visit(page, '/about');
  await hydrated(page);
  await switcher(page).click();
  await expect(heading(page, 'O metodě BeCoMe')).toBeVisible();
  expect(await context.cookies()).toMatchObject([{ name: 'become_language', value: 'cs', expires: -1 }]);

  const again = await page.goto(`${app.origin}/faq`);
  expect(await again?.text()).toContain('data-page-language="cs"');
  await hydrated(page);

  // The next session has the choice and no cookie: its first page is drawn anew, and the next one comes right.
  await context.clearCookies();
  const forgotten = await page.goto(`${app.origin}/faq`);
  expect(await forgotten?.text()).toContain('data-page-language="en"');
  await expect(heading(page, 'Časté dotazy')).toBeVisible();
  const next = await page.goto(`${app.origin}/about`);
  expect(await next?.text()).toContain('data-page-language="cs"');
});

test('a switch goes from complete English to complete Czech and back, also when it comes before the app', async ({ page }) => {
  let pageCodeArrives = () => {};
  const pageCodeHeld = new Promise<void>((resolve) => {
    pageCodeArrives = resolve;
  });
  await page.route(/\/assets\/About-[^/]+\.js$/, async (route) => {
    await pageCodeHeld;
    await route.continue();
  });
  // Held back, so that the page has to live with the wait.
  let arrive = () => {};
  const held = new Promise<void>((resolve) => {
    arrive = resolve;
  });
  await page.route(CZECH_TEXTS, async (route) => {
    await held;
    await route.continue();
  });
  await visit(page, '/about', 'en');
  await expect(heading(page, 'About BeCoMe')).toBeVisible();

  const asked = page.waitForRequest(CZECH_TEXTS);
  expect(await isHydrated(page)).toBe(false);
  await switcher(page).click();
  pageCodeArrives();
  await asked;
  await expect(heading(page, 'About BeCoMe')).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');

  arrive();
  await expect(heading(page, 'O metodě BeCoMe')).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'cs');
  await expect(page.getByText('Přejít k hlavnímu obsahu')).toBeAttached();
  await expect(page).toHaveTitle('O metodě - BeCoMe');

  await switcher(page).click();
  await expect(heading(page, 'About BeCoMe')).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');

  const shown = await shownTexts(page);
  for (const text of shown) {
    expect(text).not.toMatch(KEY);
    expect(text.includes('About BeCoMe') && text.includes('O metodě BeCoMe')).toBe(false);
  }
});

test('Czech texts that did not load come on the next page, which is English until then', async ({ page }) => {
  // Twice: the page's own request ahead of the app, and the app's.
  await page.route(CZECH_TEXTS, (route) => route.fulfill({ status: 404, contentType: 'text/html', body: 'Not found' }), {
    times: 2,
  });
  await visit(page, '/about', 'cs');

  await expect(heading(page, 'About BeCoMe')).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'en');

  await page.getByRole('navigation').getByRole('link', { name: 'FAQ' }).click();

  await expect(heading(page, 'Časté dotazy')).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('lang', 'cs');
});
